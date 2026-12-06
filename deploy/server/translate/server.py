#!/usr/bin/env python3
"""PyReader / ImageViewer translation proxy (POST /translate/v1/tr).

Stdlib ThreadingHTTPServer on 127.0.0.1:8092. Receives one sentence (or short passage) plus a provider
choice ("qwen" | "deepseek"), forwards it to that LLM's OpenAI-compatible chat/completions endpoint with a
FIXED server-side prompt, and returns the translation. Same auth style as the TTS / OCR proxies
(Bearer token -> sha256 -> user table).

The client can only pick a provider from a whitelist (never sends a free prompt / model / url), so a token
cannot be used as a general-purpose LLM proxy. Secrets come from the environment only (systemd
EnvironmentFile). Logs metadata only: never translated text, tokens or API keys.
"""
import hashlib
import json
import logging
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

log = logging.getLogger("translate")

PROMPT_VER = 1

# Client may only pick a provider key from this table; base URLs / models / keys are server-side only.
PROVIDERS = {
    "qwen": {
        "url": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        "key_env": "DASHSCOPE_API_KEY",
        "model_env": "TR_QWEN_MODEL",
        "model": "qwen-plus",
    },
    "deepseek": {
        "url": "https://api.deepseek.com/chat/completions",
        "key_env": "DEEPSEEK_API_KEY",
        "model_env": "TR_DEEPSEEK_MODEL",
        "model": "deepseek-chat",
    },
}
TARGETS = ("auto", "zh", "en")

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
# 只匹配"模型在拒答"的套话，不匹配普通译文：译文 "I can't wait." / "无法打开文件" / "Sorry." 都是正常翻译。
# 真正的拒答主要靠上游 finish_reason=content_filter / 错误码识别（见 call_upstream），这里只是兜底。
REFUSAL_RE = re.compile(
    r"^\s*(as an ai\b|i'?m sorry,? (but )?i (can(?:'|no)t|am unable|won'?t)|i am sorry,? (but )?i (can(?:'|no)t|am unable)|"
    r"i (can(?:'|no)t|am unable to) (assist|help|comply|fulfill|translate)|"
    r"(很)?抱歉[，,、 ]*我(无法|不能)|对不起[，,、 ]*我(无法|不能)|我(无法|不能)(为您|帮您|协助|提供|翻译))",
    re.IGNORECASE)


def _f(name, default):
    return float(os.environ.get(name, default))


class Config:
    """All tunables; built from env in production, passed explicitly in tests."""

    def __init__(self, **kw):
        e = os.environ.get
        self.host = e("TR_HOST", "127.0.0.1")
        self.port = int(e("TR_PORT", "8092"))
        self.data_dir = e("TR_DATA_DIR", "/var/lib/pyreader-translate")
        self.tokens_file = e("TR_TOKENS_FILE", "/etc/pyreader-translate/tokens.json")
        self.allowed_users = {u.strip() for u in e("TR_ALLOWED_USERS", "gary,qian").split(",") if u.strip()}
        self.upstream_timeout = _f("TR_UPSTREAM_TIMEOUT", "25")
        self.retry_delay = _f("TR_RETRY_DELAY", "0.5")
        self.limit_day = int(e("TR_LIMIT_DAY", "1000"))          # sentences / user / day
        self.limit_month = int(e("TR_LIMIT_MONTH", "20000"))     # sentences / user / month
        self.rate_per_sec = _f("TR_RATE_PER_SEC", "1")            # 1 request / s
        self.rate_burst = _f("TR_RATE_BURST", "4")
        self.max_user_concurrency = int(e("TR_USER_CONCURRENCY", "2"))
        self.max_global_concurrency = int(e("TR_GLOBAL_CONCURRENCY", "4"))
        self.max_body = int(e("TR_MAX_BODY", str(64 * 1024)))
        self.max_text_chars = int(e("TR_MAX_TEXT_CHARS", "2000"))
        self.cache_max_entries = int(e("TR_CACHE_MAX_ENTRIES", "8192"))
        for k, v in kw.items():
            if not hasattr(self, k):
                raise AttributeError(k)
            setattr(self, k, v)

    def provider_model(self, provider):
        p = PROVIDERS[provider]
        return os.environ.get(p["model_env"], p["model"])

    def provider_key(self, provider):
        return os.environ.get(PROVIDERS[provider]["key_env"], "")

    def provider_url(self, provider):
        return os.environ.get("TR_%s_URL" % provider.upper(), PROVIDERS[provider]["url"])


def now_utc():
    return datetime.now(timezone.utc)


def secs_to_next_day():
    n = now_utc()
    return int((n.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1) - n).total_seconds()) + 1


def secs_to_next_month():
    n = now_utc()
    first = (n.replace(day=1, hour=0, minute=0, second=0, microsecond=0) + timedelta(days=32)).replace(day=1)
    return int((first - n).total_seconds()) + 1


class Quota:
    """Per-user daily + monthly request counters in one JSON file (atomic replace)."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.users = {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                self.users = json.load(f).get("users", {})
        except (OSError, ValueError, AttributeError):
            pass

    def _u(self, user):
        n = now_utc()
        d, m = n.strftime("%Y-%m-%d"), n.strftime("%Y-%m")
        u = self.users.setdefault(user, {"day": d, "day_used": 0, "month": m, "month_used": 0})
        if u.get("day") != d:
            u["day"], u["day_used"] = d, 0
        if u.get("month") != m:
            u["month"], u["month_used"] = m, 0
        return u

    def snapshot(self, user):
        with self.lock:
            u = self._u(user)
            return u["day_used"], u["month_used"]

    def commit(self, user):
        with self.lock:
            u = self._u(user)
            u["day_used"] += 1
            u["month_used"] += 1
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"users": self.users}, f)
            os.replace(tmp, self.path)


class Limiter:
    def __init__(self, per_sec, burst):
        self.per_sec, self.burst = per_sec, burst
        self.lock = threading.Lock()
        self.b = {}

    def allow(self, user):
        with self.lock:
            t = time.monotonic()
            tokens, last = self.b.get(user, (self.burst, t))
            tokens = min(self.burst, tokens + (t - last) * self.per_sec)
            if tokens < 1:
                self.b[user] = (tokens, t)
                return False
            self.b[user] = (tokens - 1, t)
            return True


class TextCache:
    """In-memory LRU of translations keyed by sha256(provider|model|target|text); bounded by entries."""

    def __init__(self, max_entries):
        self.max = max(16, int(max_entries))
        self.d = OrderedDict()
        self.lock = threading.Lock()

    @staticmethod
    def key(provider, model, target, text):
        h = hashlib.sha256()
        h.update(("%s|%s|%s|%d|%s" % (provider, model, target, PROMPT_VER, text)).encode("utf-8"))
        return h.hexdigest()

    def get(self, k):
        with self.lock:
            if k in self.d:
                self.d.move_to_end(k)
                return self.d[k]
            return None

    def put(self, k, v):
        with self.lock:
            self.d[k] = v
            self.d.move_to_end(k)
            while len(self.d) > self.max:
                self.d.popitem(last=False)


class UpstreamError(Exception):
    def __init__(self, status, code, http_status=None):
        super().__init__(code)
        self.status, self.code, self.http_status = status, code, http_status


def resolve_target(text, target):
    """'auto' -> zh when the text is mostly CJK, en otherwise; 'zh'/'en' pass through."""
    if target in ("zh", "en"):
        return target
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return "zh"
    cjk = len(CJK_RE.findall(text))
    return "en" if cjk / len(letters) > 0.3 else "zh"


def system_prompt(target):
    lang = "简体中文" if target == "zh" else "English"
    return ("你是翻译引擎。把用户给出的文本翻译成" + lang + "。只输出译文本身：不要解释、不要原文对照、"
            "不要引号或 markdown 代码块。人名、地名、专有名词按通行译法。文本可能来自 OCR，若有明显错字，"
            "按上下文合理纠正后再翻译。保持原文的语体（口语 / 书面）和标点风格。")


def call_upstream(cfg, provider, text, target):
    """One OpenAI-compatible chat/completions call (with one retry on 5xx / timeout / connection error).
    Returns (translation, usage_dict)."""
    p = PROVIDERS[provider]
    body_obj = {
        "model": cfg.provider_model(provider),
        "messages": [{"role": "system", "content": system_prompt(target)},
                     {"role": "user", "content": text}],
        "temperature": 0,
    }
    if provider == "qwen":
        body_obj["enable_thinking"] = False        # DashScope extension; DeepSeek rejects unknown fields
    body = json.dumps(body_obj, ensure_ascii=False).encode("utf-8")
    last = None
    for attempt in range(2):
        if attempt:
            time.sleep(cfg.retry_delay)
        req = urllib.request.Request(cfg.provider_url(provider), data=body, method="POST", headers={
            "Authorization": "Bearer " + cfg.provider_key(provider), "Content-Type": "application/json",
            "User-Agent": "pyreader-translate-proxy"})
        try:
            with urllib.request.urlopen(req, timeout=cfg.upstream_timeout) as r:
                payload = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                eb = e.read(4096).decode("utf-8", "replace")
            except Exception:
                eb = ""
            if "data_inspection_failed" in eb or "content_filter" in eb:
                raise UpstreamError(422, "refused", e.code)
            last = UpstreamError(502, "upstream_error", e.code)
            if e.code >= 500:
                continue
            raise last
        except (socket.timeout, TimeoutError):
            last = UpstreamError(504, "upstream_timeout")
            continue
        except urllib.error.URLError as e:
            if isinstance(getattr(e, "reason", None), (socket.timeout, TimeoutError)):
                last = UpstreamError(504, "upstream_timeout")
            else:
                last = UpstreamError(502, "upstream_error")
            continue
        except (ValueError, OSError):
            last = UpstreamError(502, "upstream_error")
            continue
        try:
            ch = payload["choices"][0]
            content = ch["message"]["content"]
            finish = ch.get("finish_reason")
        except (KeyError, IndexError, TypeError):
            raise UpstreamError(502, "upstream_error")
        if finish == "content_filter":
            raise UpstreamError(422, "refused")
        if content is None:
            content = ""
        if not isinstance(content, str):
            raise UpstreamError(502, "upstream_error")
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        return content, usage
    raise last


def clean_text(t):
    t = t.strip()
    m = re.match(r"^```[a-zA-Z]*\n(.*?)\n?```$", t, re.DOTALL)
    if m:
        t = m.group(1).strip()
    return t


SRC_REFUSAL_RE = re.compile(r"^\s*(sorry|i'?m sorry|i am sorry|i can(?:'|no)t|i cannot|as an ai|抱歉|很抱歉|对不起|无法|我无法|我不能)", re.IGNORECASE)


def looks_like_refusal(t, source=""):
    """兜底：输出像拒答套话，而且原文本身不是这类句子（原文是 "Sorry, I can't…" 时译文当然也以它开头）。"""
    return len(t) <= 80 and bool(REFUSAL_RE.match(t)) and not SRC_REFUSAL_RE.match(source or "")


class TranslateServer:
    def __init__(self, cfg, tokens):
        self.cfg = cfg
        self.tokens = tokens  # {sha256hex: user}
        os.makedirs(cfg.data_dir, exist_ok=True)
        self.quota = Quota(os.path.join(cfg.data_dir, "usage.json"))
        self.limiter = Limiter(cfg.rate_per_sec, cfg.rate_burst)
        self.cache = TextCache(cfg.cache_max_entries)
        self.global_sem = threading.BoundedSemaphore(cfg.max_global_concurrency)
        self.user_active = {}
        self.user_lock = threading.Lock()
        self.httpd = None

    def acquire_user(self, user):
        with self.user_lock:
            if self.user_active.get(user, 0) >= self.cfg.max_user_concurrency:
                return False
            self.user_active[user] = self.user_active.get(user, 0) + 1
            return True

    def release_user(self, user):
        with self.user_lock:
            self.user_active[user] -= 1

    def make_httpd(self):
        srv = self
        cfg = self.cfg

        class H(BaseHTTPRequestHandler):
            server_version = "pyreader-translate"
            protocol_version = "HTTP/1.1"
            timeout = 30

            def log_message(self, *a):
                pass

            def _send(self, code, body=b"", extra=None):
                if isinstance(body, (dict, list)):
                    body = json.dumps(body, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cache-Control", "no-store")
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def _err(self, status, code, msg, retry_after=None):
                b = {"error": msg, "code": code}
                extra = None
                if retry_after is not None:
                    b["retryAfter"] = retry_after
                    extra = {"Retry-After": str(retry_after)}
                return self._send(status, b, extra)

            def _route(self):
                p = self.path.split("?", 1)[0]
                if p.startswith("/translate/"):
                    p = p[len("/translate"):]
                return p

            def _auth(self):
                h = self.headers.get("Authorization", "")
                if not h.startswith("Bearer "):
                    return None
                return srv.tokens.get(hashlib.sha256(h[7:].strip().encode("utf-8")).hexdigest())

            def do_GET(self):
                if self._route() != "/v1/usage":
                    return self._err(404, "not_found", "not found")
                user = self._auth()
                if not user:
                    return self._err(401, "unauthorized", "unauthorized")
                if user not in cfg.allowed_users:
                    return self._err(403, "not_enabled", "translation is not enabled for this token")
                d, m = srv.quota.snapshot(user)
                return self._send(200, {"sentencesToday": d, "sentencesLimit": cfg.limit_day,
                                        "sentencesMonth": m, "monthLimit": cfg.limit_month,
                                        "providers": {k: cfg.provider_model(k) for k in PROVIDERS}})

            def do_POST(self):
                t0 = time.monotonic()
                if self._route() != "/v1/tr":
                    return self._err(404, "not_found", "not found")
                user = self._auth()
                if not user:
                    self.close_connection = True
                    return self._err(401, "unauthorized", "unauthorized")
                if user not in cfg.allowed_users:
                    self.close_connection = True
                    return self._err(403, "not_enabled", "translation is not enabled for this token")
                if not srv.limiter.allow(user):
                    self.close_connection = True
                    return self._err(429, "rate_limited", "rate limited", 2)
                try:
                    n = int(self.headers.get("Content-Length", "-1"))
                except ValueError:
                    n = -1
                if n < 0 or n > cfg.max_body:
                    self.close_connection = True
                    return self._err(413, "too_large", "body too large")
                raw = self.rfile.read(n)
                try:
                    req = json.loads(raw.decode("utf-8"))
                    text, provider, target = req["text"], req.get("provider", "qwen"), req.get("target", "auto")
                    if not isinstance(text, str) or not isinstance(provider, str) or not isinstance(target, str):
                        raise ValueError
                except (ValueError, KeyError, UnicodeDecodeError, TypeError, AttributeError):
                    return self._err(400, "bad_request", "bad request")
                if provider not in PROVIDERS:
                    return self._err(400, "bad_provider", "unknown provider")
                if target not in TARGETS:
                    return self._err(400, "bad_target", "unknown target")
                text = text.strip()
                if not text:
                    return self._err(400, "bad_request", "empty text")
                if len(text) > cfg.max_text_chars:
                    return self._err(413, "too_long", "text too long")

                day_used, month_used = srv.quota.snapshot(user)
                tgt = resolve_target(text, target)
                model = cfg.provider_model(provider)
                ck = srv.cache.key(provider, model, tgt, text)
                hit = srv.cache.get(ck)
                if hit is not None:
                    log.info("tr user=%s provider=%s chars=%d status=200 cached=1 ms=%d",
                             user, provider, len(text), (time.monotonic() - t0) * 1000)
                    return self._send(200, self._ok(hit["text"], provider, tgt, 0, 0, day_used, month_used, True))
                if day_used >= cfg.limit_day:
                    ra = secs_to_next_day()
                    return self._err(429, "daily_cap", "daily request quota exceeded", ra)
                if month_used >= cfg.limit_month:
                    ra = secs_to_next_month()
                    return self._err(429, "monthly_cap", "monthly request quota exceeded", ra)
                if not cfg.provider_key(provider):
                    log.error("%s API key not configured", PROVIDERS[provider]["key_env"])
                    return self._err(502, "upstream_error", "upstream not configured")
                if not srv.acquire_user(user):
                    return self._err(429, "busy", "too many concurrent requests", 2)
                if not srv.global_sem.acquire(blocking=False):
                    srv.release_user(user)
                    return self._err(429, "busy", "server busy", 3)
                try:
                    try:
                        out, usage = call_upstream(cfg, provider, text, tgt)
                    except UpstreamError as e:
                        log.warning("tr user=%s provider=%s chars=%d status=%d code=%s up=%s ms=%d", user, provider,
                                    len(text), e.status, e.code, e.http_status, (time.monotonic() - t0) * 1000)
                        if e.status == 422:
                            return self._err(422, "refused", "the model refused or content was filtered")
                        if e.status == 504:
                            return self._err(504, "upstream_timeout", "upstream timeout")
                        return self._err(502, "upstream_error", "upstream error")
                finally:
                    srv.global_sem.release()
                    srv.release_user(user)
                out = clean_text(out)
                if looks_like_refusal(out, text):
                    log.warning("tr user=%s provider=%s chars=%d status=422 code=refused(text)", user, provider, len(text))
                    return self._err(422, "refused", "the model refused or content was filtered")
                srv.cache.put(ck, {"text": out})
                srv.quota.commit(user)
                pt, ct = int(usage.get("prompt_tokens", 0) or 0), int(usage.get("completion_tokens", 0) or 0)
                log.info("tr user=%s provider=%s chars=%d ptok=%d ctok=%d status=200 cached=0 ms=%d",
                         user, provider, len(text), pt, ct, (time.monotonic() - t0) * 1000)
                self._send(200, self._ok(out, provider, tgt, pt, ct, day_used + 1, month_used + 1, False))

            def _ok(self, text, provider, target, pt, ct, day, month, cached):
                return {"text": text, "provider": provider, "target": target,
                        "model": cfg.provider_model(provider), "promptVer": PROMPT_VER, "cached": cached,
                        "usage": {"promptTokens": pt, "completionTokens": ct, "sentencesToday": day,
                                  "sentencesLimit": cfg.limit_day, "sentencesMonth": month,
                                  "monthLimit": cfg.limit_month}}

        httpd = ThreadingHTTPServer((cfg.host, cfg.port), H)
        httpd.daemon_threads = True
        self.httpd = httpd
        return httpd


def load_tokens(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)  # {sha256hex: user}


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = Config()
    s = TranslateServer(cfg, load_tokens(cfg.tokens_file))
    httpd = s.make_httpd()
    log.info("listening %s:%d providers=%s allowed=%s day=%d month=%d", cfg.host, cfg.port,
             ",".join(sorted(PROVIDERS)), ",".join(sorted(cfg.allowed_users)), cfg.limit_day, cfg.limit_month)
    httpd.serve_forever()


if __name__ == "__main__":
    main()