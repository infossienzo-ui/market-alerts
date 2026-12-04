"""Envoi des messages sur Telegram."""
from __future__ import annotations

import os

import requests

from utils import now_local

_QUIET = (0, 7)
SENT: list[str] = []  # journal des messages de ce passage (utile pour les tests)


def configure(quiet_start: int, quiet_end: int) -> None:
    global _QUIET
    _QUIET = (quiet_start, quiet_end)


def in_quiet_hours() -> bool:
    h = now_local().hour
    s, e = _QUIET
    return (s <= h < e) if s <= e else (h >= s or h < e)


def send(text: str, critical: bool = False) -> bool:
    """Envoie un message. Silencieux pendant les heures calmes, sauf s'il est critique."""
    silent = in_quiet_hours() and not critical
    SENT.append(text)
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if os.environ.get("DRY_RUN") or not token or not chat_id:
        print("\n----- [message" + (" CRITIQUE" if critical else "") + (" silencieux" if silent else "") + "] -----")
        print(text)
        return True
    ok = True
    for chunk in _split(text):
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": chunk,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
                "disable_notification": silent,
            },
            timeout=20,
        )
        if not r.ok:
            print(f"Telegram erreur {r.status_code}: {r.text[:300]}")
            ok = False
    return ok


def _split(text: str, limit: int = 3900) -> list[str]:
    if len(text) <= limit:
        return [text]
    parts, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > limit:
            parts.append(cur)
            cur = ""
        cur += line + "\n"
    if cur:
        parts.append(cur)
    return parts
