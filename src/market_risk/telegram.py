"""Telegram Bot API: sendPhoto / sendMessage. The token sits in the URL path, so URLs and raw
errors never leave this module unmasked."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
import uuid
from pathlib import Path

CAPTION_MAX = 1024  # Telegram limit for a photo caption
API = "https://api.telegram.org/bot{token}/{method}"


def _creds(env=None) -> tuple[str, str]:
    e = env if env is not None else os.environ
    token, chat = e.get("TELEGRAM_BOT_TOKEN", ""), e.get("TELEGRAM_CHAT_ID", "")
    if not token or not chat:
        raise RuntimeError("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set")
    return token, chat


def _multipart(fields: dict, files: dict) -> tuple[bytes, str]:
    b = uuid.uuid4().hex
    out = []
    for k, v in fields.items():
        out.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    for k, p in files.items():
        p = Path(p)
        out.append(
            f'--{b}\r\nContent-Disposition: form-data; name="{k}"; filename="{p.name}"\r\n'
            "Content-Type: image/png\r\n\r\n".encode()
            + p.read_bytes()
            + b"\r\n"
        )
    out.append(f"--{b}--\r\n".encode())
    return b"".join(out), f"multipart/form-data; boundary={b}"


def _post(method: str, body: bytes, ctype: str, env=None) -> dict:
    token, _ = _creds(env)
    req = urllib.request.Request(
        API.format(token=token, method=method), data=body, headers={"Content-Type": ctype}
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310 (fixed https host)
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            desc = json.loads(e.read() or b"{}").get("description")
        except ValueError:
            desc = None
        raise RuntimeError(f"Telegram {method} HTTP {e.code}: {desc}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"Telegram {method} failed: {type(e.reason).__name__}") from None


def send_photo(path, caption: str = "", env=None) -> dict:
    _, chat = _creds(env)
    body, ctype = _multipart({"chat_id": chat, "caption": caption[:1000]}, {"photo": path})
    return _post("sendPhoto", body, ctype, env)


def send_album(paths, caption: str = "", env=None) -> dict:
    """2-10 images as one grouped message; the caption belongs to the first image."""
    _, chat = _creds(env)
    media = [{"type": "photo", "media": f"attach://p{i}"} for i in range(len(paths))]
    media[0]["caption"] = caption[:CAPTION_MAX]
    fields = {"chat_id": chat, "media": json.dumps(media, ensure_ascii=False)}
    body, ctype = _multipart(fields, {f"p{i}": p for i, p in enumerate(paths)})
    return _post("sendMediaGroup", body, ctype, env)


def send_message(text: str, env=None) -> dict:
    _, chat = _creds(env)
    body = json.dumps({"chat_id": chat, "text": text[:4000]}).encode()
    return _post("sendMessage", body, "application/json", env)
