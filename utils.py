"""Outils communs : heure locale, requêtes HTTP, petites aides de texte."""
from __future__ import annotations

import hashlib
import html
import re
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import requests

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

_TZ = ZoneInfo("Europe/Paris")


def set_tz(name: str) -> None:
    global _TZ
    _TZ = ZoneInfo(name)


def tz() -> ZoneInfo:
    return _TZ


def now_local() -> datetime:
    return datetime.now(timezone.utc).astimezone(_TZ)


def to_local(dt: datetime) -> datetime:
    return dt.astimezone(_TZ)


def http_get(url: str, timeout: int = 20, retries: int = 2, headers: dict | None = None) -> requests.Response:
    """GET avec en-têtes de navigateur et quelques tentatives."""
    h = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9,fr;q=0.8",
    }
    if headers:
        h.update(headers)
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            r = requests.get(url, headers=h, timeout=timeout)
            r.raise_for_status()
            return r
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"GET {url} a échoué : {last_exc}")


def esc(text: str) -> str:
    """Échappe le texte pour le mode HTML de Telegram."""
    return html.escape(text or "", quote=False)


def norm_title(title: str) -> str:
    t = title.lower()
    t = re.sub(r"\s+-\s+[^-]{2,40}$", "", t)  # retire " - Reuters" (Google News)
    t = re.sub(r"[^a-z0-9à-ÿ ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def key_of(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


STOP = set("the a an of to in on for and or is are at by with as from after over its it be".split())


def jaccard(a: str, b: str) -> float:
    wa = {w for w in norm_title(a).split() if w not in STOP and len(w) > 2}
    wb = {w for w in norm_title(b).split() if w not in STOP and len(w) > 2}
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


def fmt_musd(x: float) -> str:
    s = f"{x:+,.1f}".replace(",", " ").replace(".", ",")
    return f"{s} M$"


JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]


def fmt_day(dt: datetime) -> str:
    return f"{JOURS[dt.weekday()]} {dt.day:02d}/{dt.month:02d}"
