"""Résultats publiés des chiffres macro (CPI, Core PCE, NFP, chômage, PIB, Fed…).

Le calendrier gratuit (ForexFactory) donne le consensus et le chiffre précédent,
mais PAS la valeur publiée. Après chaque publication suivie, l'outil cherche
donc les dépêches des minutes qui suivent (Google News : Reuters, Bloomberg,
CNBC…), et l'IA en extrait la valeur publiée. Le message compare ensuite :
publié vs consensus vs précédent, avec une lecture pour BTC.

Fenêtre de recherche : de 3 min à 2 h après la publication, à chaque passage.
"""
from __future__ import annotations

import calendar
import json
import os
import re
import time
from datetime import timedelta
from urllib.parse import quote_plus

import feedparser
import requests

import macro
import telegram
from utils import esc, http_get, now_local

GNEWS = "https://news.google.com/rss/search?q={q}+when:1d&hl=en-US&gl=US&ceid=US:en"

# requêtes de presse par type d'événement (les titres ForexFactory sont peu « googlables »)
QUERIES = [
    ("Federal Funds Rate", "Fed interest rate decision"),
    ("FOMC", "Fed interest rate decision"),
    ("Core PCE", "US core PCE inflation"),
    ("PCE", "US PCE inflation"),
    ("Core CPI", "US core CPI inflation"),
    ("CPI", "US CPI inflation"),
    ("PPI", "US producer prices PPI"),
    ("Non-Farm", "US nonfarm payrolls jobs report"),
    ("Unemployment Rate", "US unemployment rate"),
    ("Unemployment Claims", "US jobless claims"),
    ("GDP", "US GDP growth"),
    ("Retail Sales", "US retail sales"),
    ("ISM", "ISM index"),
    ("JOLTS", "JOLTS job openings"),
]


def _query(events: list[dict]) -> str:
    for key, q in QUERIES:
        if any(key.lower() in e["title"].lower() for e in events):
            return q
    t = re.sub(r"\b(m/m|y/y|q/q|prelim|final|advance|flash)\b", "", events[0]["title"], flags=re.I)
    return f"US {t.strip()}"


def _num(s: str | None) -> float | None:
    if not s:
        return None
    m = re.search(r"-?\d+(?:[.,]\d+)?", s.replace(",", "."))
    return float(m.group(0)) if m else None


def _headlines(q: str, since_ts: float) -> list[str]:
    feed = feedparser.parse(http_get(GNEWS.format(q=quote_plus(q)), timeout=15, retries=1).content)
    out = []
    for e in feed.entries[:30]:
        ts_struct = e.get("published_parsed") or e.get("updated_parsed")
        ts = calendar.timegm(ts_struct) if ts_struct else 0
        if ts >= since_ts - 120 and e.get("title"):
            out.append(e["title"].strip())
    return out[:15]


def _extract(events: list[dict], heads: list[str], cfg_ai: dict) -> dict | None:
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key or not heads:
        return None
    evs = "\n".join(f'{i}. {e["title"]} (consensus : {e.get("forecast") or "?"} ; précédent : {e.get("previous") or "?"})'
                    for i, e in enumerate(events))
    hs = "\n".join(f"{i}. {h}" for i, h in enumerate(heads))
    prompt = f"""Chiffres macro américains publiés il y a quelques minutes :
{evs}

Titres de presse parus depuis la publication :
{hs}

Pour chaque chiffre, donne la valeur PUBLIÉE seulement si un titre l'énonce clairement pour CE chiffre et CETTE période
(attention : m/m = sur un mois, y/y = sur un an, « core » = hors énergie et alimentation). Sinon mets null. N'invente rien.
Écris la valeur au même format que le consensus (ex. « 0.3% », « 185K », « 4.2% »).
Puis une lecture en 1 phrase pour un trader BTC : ce que ces chiffres changent pour la Fed et les actifs risqués.

Réponds UNIQUEMENT en JSON : {{"actuals": {{"0": "0.3%", "1": null}}, "source": 0, "lecture": "…"}}"""
    try:
        r = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": cfg_ai.get("model", "claude-haiku-5-5"), "max_tokens": 800,
                  "messages": [{"role": "user", "content": prompt}]},
            timeout=60,
        )
        r.raise_for_status()
        text = "".join(b.get("text", "") for b in r.json().get("content", []))
        return json.loads(re.search(r"\{.*\}", text, re.S).group(0))
    except Exception as exc:  # noqa: BLE001
        print(f"Résultats macro : extraction IA impossible ({exc})")
        return None


def _vs(actual: str, forecast: str | None) -> str:
    a, f = _num(actual), _num(forecast)
    if a is None or f is None:
        return ""
    if abs(a - f) < 1e-9:
        return " = conforme"
    return " ▲ au-dessus" if a > f else " ▼ en dessous"


def _plausible(actual: str, e: dict) -> bool:
    """Rejette une valeur aberrante (ex. un chiffre mensuel pris pour un annuel)."""
    a = _num(actual)
    refs = [x for x in (_num(e.get("forecast")), _num(e.get("previous"))) if x is not None]
    if a is None:
        return False
    if not refs or "%" not in (e.get("forecast") or e.get("previous") or ""):
        return True  # pas de référence comparable (ex. milliers d'emplois) : on fait confiance
    tol = max(2.0, 0.75 * max(abs(r) for r in refs))
    return min(abs(a - r) for r in refs) <= tol


def run(state: dict, cfg: dict, cfg_ai: dict) -> None:
    st = state.setdefault("macro", {})
    done: dict = st.setdefault("results", {})
    now = now_local()
    groups: dict = {}
    for e in macro.selected_events(state, cfg):
        mins = (now - e["dt"]).total_seconds() / 60
        if 3 <= mins <= cfg.get("result_window_min", 120) and e["key"] not in done:
            groups.setdefault(e["dt"], []).append(e)
    for dt, evs in sorted(groups.items()):
        heads = _headlines(_query(evs), dt.timestamp())
        res = _extract(evs, heads, cfg_ai)
        if not res:
            continue
        actuals = res.get("actuals") or {}
        found = []
        for i, e in enumerate(evs):
            a = actuals.get(str(i))
            if a and not _plausible(a, e):
                print(f"Résultats macro : valeur rejetée pour {e['title']} ({a}, consensus {e.get('forecast')})")
                a = None
            found.append((e, a))
        if not any(a for _, a in found):
            continue
        crit = any(e["critical"] for e in evs)
        lines = [f"📊 <b>Publié à {dt:%H:%M}</b> — résultats"]
        for e, a in found:
            if not a:
                continue
            flag = macro.FLAGS.get(e["country"], e["country"])
            lines.append(f"{'🔴' if e['critical'] else '🟠'} {flag} {esc(e['title'])} : <b>{esc(a)}</b>{_vs(a, e.get('forecast'))}"
                         f" (consensus {esc(e.get('forecast') or '?')}, précédent {esc(e.get('previous') or '?')})")
        if res.get("lecture"):
            lines.append(f"→ {esc(res['lecture'])}")
        src = res.get("source")
        if isinstance(src, int) and 0 <= src < len(heads):
            lines.append(f"<i>Source : {esc(heads[src])}</i>")
        telegram.send("\n".join(lines), critical=crit)
        for e, a in found:
            if a:  # les chiffres pas encore trouvés restent cherchés jusqu'à la fin de la fenêtre
                done[e["key"]] = a
    # ménage
    cutoff = (now - timedelta(days=8)).isoformat()[:10]
    for k in [k for k in done if k.split("|")[0] < cutoff]:
        del done[k]
