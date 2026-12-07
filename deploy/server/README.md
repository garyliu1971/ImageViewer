# deploy/server : VM-side proxies (TTS + OCR + 翻译)

- `tts/`  : existing TTS proxy (`pyreader-tts`, 127.0.0.1:8090), copied verbatim from the VM source
            (`server.py` and the unit are byte-identical to the previously un-versioned copy). Wheels are not stored here.
- `ocr/`  : new OCR proxy (`pyreader-ocr`, 127.0.0.1:8091), `POST /ocr/v1/page`, `GET /ocr/v1/usage`.
- `translate/` : new 双语翻译 proxy (`pyreader-translate`, 127.0.0.1:8092), `POST /translate/v1/tr`, `GET /translate/v1/usage`.
            Providers: `qwen` (DashScope compatible-mode, default `qwen-plus`) and `deepseek` (`deepseek-chat`),
            chosen per request; server-side fixed prompt, per-user day/month quota, LRU cache.
- `Caddyfile.ocr.snippet` : the `handle_path /ocr/*` block.
- `Caddyfile.tr.snippet` : the `handle_path /translate/*` block (same shape as OCR).
- `tests/` : `python -m unittest discover -s deploy/server/tests -v` (fake upstream on localhost, no network, no key).

The two services deliberately share no code: auth/quota/limiter are small and the OCR copies are adapted
(pages instead of billable chars, allow-list, per-user monthly cap), so the live TTS behaviour is untouched.

Secrets: only `env.example` / `tokens.example.json` are committed. Real `/etc/pyreader-*/env` and `tokens.json` stay on the VM.

## Annotation (双行小注) handling
Prompt asks the model to keep small annotations inline at their natural reading position wrapped as `【注：……】`
so they are read aloud. Client may later strip them with `/【注：[^】]*】/g`.

## Deploy checklist (not automated)
1. Create user `pyreader-ocr`; `mkdir /opt/pyreader-ocr /etc/pyreader-ocr`; copy `ocr/server.py` to `/opt/pyreader-ocr/`.
2. `/etc/pyreader-ocr/env` (0600) with `DASHSCOPE_API_KEY` (owner writes it); `/etc/pyreader-ocr/tokens.json` = hash table
   (copy hashes from the TTS tokens.json; OCR allow-list is `gary,qian` by `OCR_ALLOWED_USERS`).
3. Install `ocr/pyreader-ocr.service` to `/etc/systemd/system/`, `daemon-reload`, `enable --now`; curl 127.0.0.1:8091 directly first.
4. Back up Caddyfile, add `Caddyfile.ocr.snippet`, `caddy validate`, reload.
5. Real 3-page smoke by the owner; set a DashScope budget alert.
Rollback: `systemctl disable --now pyreader-ocr`, restore Caddyfile.

## Translate (双语翻译) deploy checklist
1. Create user `pyreader-translate`; `mkdir /opt/pyreader-translate /etc/pyreader-translate`; copy `translate/server.py` to `/opt/pyreader-translate/`.
2. `/etc/pyreader-translate/env` (0600) with `DASHSCOPE_API_KEY` and/or `DEEPSEEK_API_KEY` (owner writes it);
   `/etc/pyreader-translate/tokens.json` = sha256 hash table (copy hashes from the TTS tokens.json; allow-list `TR_ALLOWED_USERS=gary,qian`).
3. Install `translate/pyreader-translate.service`, `daemon-reload`, `enable --now`; curl 127.0.0.1:8092 directly first.
4. Back up Caddyfile, add `Caddyfile.tr.snippet`, `caddy validate`, reload.
5. Smoke: POST a sentence with each provider from the web page (朗读设置 → 双语翻译).
Rollback: `systemctl disable --now pyreader-translate`, restore Caddyfile.
