import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# 用 importlib 按路径加载，避免和 test_ocr_server 的 `import server` 在同一进程里撞名
_srv_path = os.path.join(os.path.dirname(__file__), "..", "translate", "server.py")
_spec = importlib.util.spec_from_file_location("translate_server", _srv_path)
tr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tr)

TOKEN = {"gary": "tok-gary", "qian": "tok-qian", "family": "tok-family"}


class FakeUpstream:
    """OpenAI-compatible /chat/completions stand-in; records request bodies."""

    def __init__(self):
        self.calls = []
        self.script = []  # list of callables(handler); default = success
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers["Content-Length"])
                body = json.loads(self.rfile.read(n))
                outer.calls.append({"auth": self.headers.get("Authorization"), "body": body})
                step = outer.script.pop(0) if outer.script else outer.ok()
                step(self)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True
        self.qwen_url = "http://127.0.0.1:%d/v1/chat/completions" % self.httpd.server_address[1]
        self.deepseek_url = self.qwen_url
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def ok(self, text="Hello, world.", finish="stop"):
        def f(h):
            self.reply(h, 200, {"choices": [{"message": {"content": text}, "finish_reason": finish}],
                                "usage": {"prompt_tokens": 40, "completion_tokens": 8}})
        return f

    def status(self, code, body=None):
        return lambda h: self.reply(h, code, body or {"error": {"message": "x"}})

    @staticmethod
    def reply(h, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode()
        h.send_response(code)
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(b)))
        h.end_headers()
        h.wfile.write(b)

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class Base(unittest.TestCase):
    cfg_kw = {}
    env_kw = {}

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.up = FakeUpstream()
        kw = dict(host="127.0.0.1", port=0, data_dir=os.path.join(self.tmp, "d"),
                  retry_delay=0, rate_per_sec=1000, rate_burst=1000, upstream_timeout=2)
        kw.update(self.cfg_kw)
        self.cfg = tr.Config(**kw)
        self._old_env = {}
        for k, v in dict(DASHSCOPE_API_KEY="***", DEEPSEEK_API_KEY="***",
                         TR_QWEN_URL=self.up.qwen_url, TR_DEEPSEEK_URL=self.up.deepseek_url,
                         **self.env_kw).items():
            self._old_env[k] = os.environ.get(k)
            os.environ[k] = v
        tokens = {hashlib.sha256(t.encode()).hexdigest(): u for u, t in TOKEN.items()}
        self.srv = tr.TranslateServer(self.cfg, tokens)
        self.httpd = self.srv.make_httpd()
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.up.close()
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def req(self, path="/translate/v1/tr", body=None, user="gary", token=None, raw=None, method=None):
        headers = {"Content-Type": "application/json"}
        t = token if token is not None else TOKEN.get(user)
        if t:
            headers["Authorization"] = "Bearer " + t
        data = raw if raw is not None else (json.dumps(body, ensure_ascii=False).encode() if body is not None else None)
        r = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, json.loads(resp.read()), resp.headers
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}"), e.headers

    def tr_req(self, text="Hello, world.", provider="qwen", target="auto", **kw):
        return self.req(body={"text": text, "provider": provider, "target": target}, **kw)


class AuthAndValidation(Base):
    def test_no_token_401(self):
        self.assertEqual(self.tr_req(token="")[0], 401)

    def test_bad_token_401(self):
        self.assertEqual(self.tr_req(token="nope")[0], 401)

    def test_family_not_allowed_403(self):
        self.assertEqual(self.tr_req(user="family")[0], 403)

    def test_qian_allowed(self):
        self.assertEqual(self.tr_req(user="qian")[0], 200)

    def test_oversize_body_413(self):
        self.assertEqual(self.req(raw=b"x" * (self.cfg.max_body + 1))[0], 413)

    def test_text_too_long_413(self):
        self.assertEqual(self.tr_req(text="字" * (self.cfg.max_text_chars + 1))[0], 413)

    def test_empty_text_400(self):
        self.assertEqual(self.tr_req(text="   ")[0], 400)

    def test_bad_json_400(self):
        self.assertEqual(self.req(raw=b"{oops")[0], 400)

    def test_unknown_provider_400(self):
        self.assertEqual(self.tr_req(provider="gpt4")[0], 400)

    def test_unknown_target_400(self):
        self.assertEqual(self.tr_req(target="fr")[0], 400)

    def test_unknown_route_404(self):
        self.assertEqual(self.req(path="/translate/v1/evil", body={"text": "x"})[0], 404)


class Translation(Base):
    def test_success_qwen(self):
        self.up.script = [self.up.ok(text="你好，世界。")]
        code, body, _ = self.tr_req(text="Hello, world.", provider="qwen")
        self.assertEqual(code, 200)
        self.assertEqual(body["text"], "你好，世界。")
        self.assertEqual(body["provider"], "qwen")
        self.assertEqual(body["target"], "zh")          # auto: English text -> zh
        self.assertFalse(body["cached"])
        up = self.up.calls[0]
        self.assertEqual(up["auth"], "Bearer ***")
        self.assertEqual(up["body"]["model"], self.cfg.provider_model("qwen"))
        self.assertFalse(up["body"]["enable_thinking"])  # qwen only
        self.assertEqual(up["body"]["temperature"], 0)
        self.assertIn("简体中文", up["body"]["messages"][0]["content"])

    def test_success_deepseek(self):
        self.up.script = [self.up.ok(text="子曰：学而时习之。")]
        code, body, _ = self.tr_req(text="The Master said: practice what you learn.", provider="deepseek")
        self.assertEqual(code, 200)
        self.assertEqual(body["provider"], "deepseek")
        up = self.up.calls[0]
        self.assertEqual(up["auth"], "Bearer ***")
        self.assertNotIn("enable_thinking", up["body"])   # DeepSeek rejects unknown fields

    def test_auto_target_cjk_to_en(self):
        self.tr_req(text="天地玄黄，宇宙洪荒。")
        self.assertIn("English", self.up.calls[0]["body"]["messages"][0]["content"])

    def test_explicit_target_wins(self):
        self.tr_req(text="Hello", provider="qwen", target="zh")
        self.assertIn("简体中文", self.up.calls[0]["body"]["messages"][0]["content"])
        self.tr_req(text="你好", provider="qwen", target="en")
        self.assertIn("English", self.up.calls[1]["body"]["messages"][0]["content"])

    def test_cache_hit_no_upstream_no_quota(self):
        self.tr_req(text="same sentence")
        n = len(self.up.calls)
        code, body, _ = self.tr_req(text="same sentence")
        self.assertEqual(code, 200)
        self.assertTrue(body["cached"])
        self.assertEqual(len(self.up.calls), n)            # no second upstream call

    def test_cache_key_includes_provider_and_target(self):
        self.tr_req(text="x", provider="qwen", target="zh")
        self.tr_req(text="x", provider="deepseek", target="zh")
        self.tr_req(text="x", provider="qwen", target="en")
        self.assertEqual(len(self.up.calls), 3)

    def test_code_fence_stripped(self):
        self.up.script = [self.up.ok(text="```\n你好\n```")]
        code, body, _ = self.tr_req(text="Hello")
        self.assertEqual(body["text"], "你好")

    def test_missing_provider_key_502(self):
        os.environ["DASHSCOPE_API_KEY"] = ""
        self.assertEqual(self.tr_req(provider="qwen")[0], 502)

    def test_upstream_5xx_twice_502(self):
        self.up.script = [self.up.status(500), self.up.status(500)]
        self.assertEqual(self.tr_req()[0], 502)

    def test_upstream_5xx_once_then_ok(self):
        self.up.script = [self.up.status(500), self.up.ok(text="重试成功")]
        code, body, _ = self.tr_req()
        self.assertEqual(code, 200)
        self.assertEqual(body["text"], "重试成功")

    def test_refusal_422(self):
        self.up.script = [self.up.ok(text="抱歉，我无法翻译。")]
        self.assertEqual(self.tr_req()[0], 422)

    def test_refusal_boilerplate_variants_422(self):
        for t in ("I'm sorry, but I can't help with that.", "As an AI language model, I cannot translate this.",
                  "对不起，我无法提供翻译。", "我无法为您翻译这段内容。"):
            self.up.script = [self.up.ok(text=t)]
            self.assertEqual(self.tr_req(text="unique " + t)[0], 422, t)

    def test_valid_translations_starting_with_refusal_words_ok(self):
        # 回归：这些是正常译文，不能被当作拒答（422），而且要进缓存
        for src, out in (("我等不及了", "I can't wait."), ("Unable to open file", "无法打开文件"),
                         ("对不起。", "Sorry."), ("我不能去", "I cannot go."), ("I can't stand it", "我受不了")):
            self.up.script = [self.up.ok(text=out)]
            code, body, _ = self.tr_req(text=src)
            self.assertEqual(code, 200, (src, out))
            self.assertEqual(body["text"], out)
            n = len(self.up.calls)
            self.assertEqual(self.tr_req(text=src)[0], 200)
            self.assertEqual(len(self.up.calls), n, "second call must hit the cache")

    def test_refusal_text_not_flagged_when_source_is_refusal(self):
        self.up.script = [self.up.ok(text="抱歉，我无法参加。")]
        code, body, _ = self.tr_req(text="Sorry, I can't make it.")
        self.assertEqual(code, 200)
        self.assertEqual(body["text"], "抱歉，我无法参加。")


class Quotas(Base):
    cfg_kw = dict(limit_day=2, limit_month=100)

    def test_daily_cap(self):
        self.assertEqual(self.tr_req(text="a")[0], 200)
        self.assertEqual(self.tr_req(text="b")[0], 200)
        code, body, hdr = self.tr_req(text="c")
        self.assertEqual(code, 429)
        self.assertEqual(body["code"], "daily_cap")
        self.assertIn("retryAfter", body)

    def test_usage_endpoint(self):
        self.tr_req(text="a")
        code, body, _ = self.req(path="/translate/v1/usage")
        self.assertEqual(code, 200)
        self.assertEqual(body["sentencesToday"], 1)
        self.assertIn("qwen", body["providers"])

    def test_usage_requires_token(self):
        self.assertEqual(self.req(path="/translate/v1/usage", token="")[0], 401)


class RateLimit(Base):
    cfg_kw = dict(rate_per_sec=0.001, rate_burst=1)

    def test_rate_limited(self):
        self.assertEqual(self.tr_req(text="a")[0], 200)
        self.assertEqual(self.tr_req(text="b")[0], 429)


class Helpers(unittest.TestCase):
    def test_resolve_target(self):
        self.assertEqual(tr.resolve_target("你好，世界", "auto"), "en")
        self.assertEqual(tr.resolve_target("Hello, world", "auto"), "zh")
        self.assertEqual(tr.resolve_target("你好", "en"), "en")
        self.assertEqual(tr.resolve_target("Hello", "zh"), "zh")
        self.assertEqual(tr.resolve_target("12345 !!!", "auto"), "zh")

    def test_system_prompt_languages(self):
        self.assertIn("简体中文", tr.system_prompt("zh"))
        self.assertIn("English", tr.system_prompt("en"))


if __name__ == "__main__":
    unittest.main()