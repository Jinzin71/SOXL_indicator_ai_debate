"""Telegram Bot API: sendPhoto / sendMessage. The token sits in the URL path, so URLs and raw
errors never leave this module unmasked.

TELEGRAM_CHAT_ID holds one chat id or several separated by commas; every send goes to each."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

CAPTION_MAX = 1024  # Telegram limit for a photo caption
API = "https://api.telegram.org/bot{token}/{method}"


def _creds(env=None) -> tuple[str, list[str]]:
    e = env if env is not None else os.environ
    token = e.get("TELEGRAM_BOT_TOKEN", "")
    ids = (c.strip() for c in e.get("TELEGRAM_CHAT_ID", "").split(","))
    chats = list(dict.fromkeys(c for c in ids if c))
    if not token or not chats:
        raise RuntimeError("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set")
    return token, chats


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


def _each_chat(send, env=None) -> dict:
    """Run ``send(chat_id)`` for every recipient. One failing recipient does not stop the others
    and, while at least one got the message, is only warned about: raising would make the caller
    send again to those who already have it. Recipients are named by position, never by id."""
    _, chats = _creds(env)
    result, errors = None, []
    for n, chat in enumerate(chats, 1):
        try:
            result = send(chat)
        except RuntimeError as e:
            errors.append((n, e))
    if result is None:
        raise errors[0][1]
    for n, e in errors:
        print(f"WARNING: recipient {n} of {len(chats)} did not get it: {e}", file=sys.stderr)
    return result


def send_photo(path, caption: str = "", env=None) -> dict:
    def send(chat):
        body, ctype = _multipart({"chat_id": chat, "caption": caption[:1000]}, {"photo": path})
        return _post("sendPhoto", body, ctype, env)

    return _each_chat(send, env)


def send_album(paths, caption: str = "", env=None) -> dict:
    """2-10 images as one grouped message; the caption belongs to the first image."""
    media = [{"type": "photo", "media": f"attach://p{i}"} for i in range(len(paths))]
    media[0]["caption"] = caption[:CAPTION_MAX]
    media_json = json.dumps(media, ensure_ascii=False)

    def send(chat):
        fields = {"chat_id": chat, "media": media_json}
        body, ctype = _multipart(fields, {f"p{i}": p for i, p in enumerate(paths)})
        return _post("sendMediaGroup", body, ctype, env)

    return _each_chat(send, env)


def send_message(text: str, env=None) -> dict:
    def send(chat):
        body = json.dumps({"chat_id": chat, "text": text[:4000]}).encode()
        return _post("sendMessage", body, "application/json", env)

    return _each_chat(send, env)
