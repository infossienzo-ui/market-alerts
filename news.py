"""News filtrées : flux RSS + recherches Google News sur tes sujets, notées par l'IA."""
from __future__ import annotations

import calendar
import html
import json
import os
import re
import time
from urllib.parse import quote_plus

import feedparser
import requests

import telegram
from utils import esc, http_get, jaccard, key_of, norm_title

GNEWS = "https://news.google.com/rss/search?q={q}+when:1d&hl=en-US&gl=US&ceid=US:en"
OFFICIAL = {"Fed", "BCE", "SEC"}
SEC_HEADERS = {"User-Agent": "market-alerts personal tool contact@example.com"}


# ---------------------------------------------------------------- collecte
def collect(cfg: dict, always: list[str] | None = None) -> tuple[list[dict], int, int]:
    # (nom, url, sujet choisi ?, suivi "toujours envoyer" ?)
    sources = [(f["name"], f["url"], False, None) for f in cfg.get("feeds", [])]
    sources += [(f"Sujet : {t}", GNEWS.format(q=quote_plus(t)), True, None) for t in cfg.get("my_topics", [])]
    sources += [(f"Suivi : {t}", GNEWS.format(q=quote_plus(t)), True, t) for t in (always or [])]
    items, ok, ko = [], 0, 0
    max_age = cfg.get("max_age_hours", 3) * 3600
    for name, url, is_topic, always_q in sources:
        try:
            raw = http_get(url, timeout=15, retries=1,
                           headers=SEC_HEADERS if "sec.gov" in url else None).content
            feed = feedparser.parse(raw)
            ok += 1
        except Exception as exc:  # noqa: BLE001
            print(f"News: source {name} injoignable ({exc})")
            ko += 1
            continue
        for e in feed.entries[:40]:
            title = (e.get("title") or "").strip()
            if not title:
                continue
            ts_struct = e.get("published_parsed") or e.get("updated_parsed")
            ts = calendar.timegm(ts_struct) if ts_struct else time.time()
            if time.time() - ts > max_age:
                continue
            items.append({
                "title": title,
                "link": e.get("link", ""),
                "source": name,
                "topic": is_topic,
                "official": name in OFFICIAL,
                "ts": ts,
                "always": always_q,
                # clé séparée pour les suivis : une news déjà jugée "pas importante"
                # ailleurs est quand même envoyée si elle touche un de tes suivis
                "key": key_of("always", always_q.lower(), norm_title(title)) if always_q
                       else key_of(norm_title(title)),
            })
    return items, ok, ko


# ---------------------------------------------------------------- notation
def _keyword_score(it: dict, cfg: dict) -> int:
    """Notation de secours, sans IA."""
    t = it["title"].lower()
    score = 5
    if it["topic"]:
        score += 2
    if it["official"]:
        score += 2
    strong = ["fomc", "rate decision", "interest rate", "cuts rates", "raises rates", "holds rates",
              "approves", "rejects", "lawsuit", "sanction", "tariff", "inflation", "cpi", "pce",
              "payrolls", "liquidat", "etf", "attack", "missile", "ceasefire", "hormuz", "default",
              "record outflow", "record inflow", "all-time high", "plunge", "surge", "crash"]
    score += min(3, sum(1 for w in strong if w in t))
    return min(score, 9)


def _ai_score(items: list[dict], cfg_ai: dict, recent_sent: list[str]) -> dict[str, dict] | None:
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key or not items:
        return None
    listing = "\n".join(f'{i}. [{it["source"]}] {it["title"]}' for i, it in enumerate(items))
    already = "\n".join(f"- {t}" for t in recent_sent[-25:]) or "(rien)"
    prompt = f"""Tu filtres l'actualité pour un trader. Profil : {cfg_ai.get('trader_profile', '')}

Note chaque titre de 1 à 10 selon son importance POUR CE TRADER dans les prochaines heures/jours :
10 = événement majeur qui fait bouger fortement BTC ou tout le marché (décision Fed surprise, guerre, hack d'un grand exchange, faillite systémique)
8-9 = information importante à connaître immédiatement (chiffre macro clé publié, décision réglementaire majeure, flux exceptionnels, escalade géopolitique)
5-7 = intéressant mais pas urgent
1-4 = bruit, opinion, prédiction de prix, contenu promotionnel, analyse sans fait nouveau
Mets 0 à un titre qui répète un fait déjà présent plus haut dans la liste ou dans les news déjà envoyées.
"critical": true seulement si la note est 10 ET que ça peut provoquer un mouvement violent dans l'heure.

News déjà envoyées récemment :
{already}

Titres à noter :
{listing}

Réponds UNIQUEMENT avec un tableau JSON, un objet par titre :
[{{"id": 0, "score": 7, "critical": false, "resume": "résumé factuel en français, 1 phrase", "impact": "pourquoi ça compte pour BTC/le marché, 1 phrase courte"}}]"""
    try:
        r = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": cfg_ai.get("model", "claude-haiku-5-5"), "max_tokens": 4000,
                  "messages": [{"role": "user", "content": prompt}]},
            timeout=90,
        )
        r.raise_for_status()
        text = "".join(b.get("text", "") for b in r.json().get("content", []))
        m = re.search(r"\[.*\]", text, re.S)
        data = json.loads(m.group(0)) if m else []
        return {items[int(d["id"])]["key"]: d for d in data if 0 <= int(d.get("id", -1)) < len(items)}
    except Exception as exc:  # noqa: BLE001
        print(f"News: notation IA indisponible ({exc}), passage en mode mots-clés")
        return None


# ---------------------------------------------------------------- passage
def _send_always(items: list[dict], st: dict, seen: dict, cap: int) -> None:
    """Suivis "toujours envoyer" : pas de note, pas de filtre, seulement l'anti-doublon."""
    known: list = st.setdefault("always_known", [])
    by_q: dict[str, list[dict]] = {}
    for it in sorted(items, key=lambda x: -x["ts"]):
        if it["key"] in seen:
            continue
        seen[it["key"]] = time.time()
        q = it["always"]
        if any(jaccard(it["title"], o["title"]) >= 0.5 for o in by_q.get(q, [])):
            continue  # même info reprise par un autre média
        by_q.setdefault(q, []).append(it)
    for q, lst in by_q.items():
        if q.lower() not in known:
            # sujet tout juste ajouté : on montre seulement la plus récente
            known.append(q.lower())
            lst = lst[:1]
        for it in lst[:cap]:
            lines = [f"📌 <b>Suivi : {esc(q)}</b>", f"<b>{esc(it['title'])}</b>"]
            if it["link"]:
                lines.append(f'<a href="{html.escape(it["link"], quote=True)}">Lire</a>')
            telegram.send("\n".join(lines))


def run(state: dict, cfg: dict, cfg_ai: dict, always: list[str] | None = None) -> None:
    st = state.setdefault("news", {})
    seen: dict = st.setdefault("seen", {})
    recent: list = st.setdefault("recent_sent", [])  # [[ts, titre]]
    items, ok, ko = collect(cfg, always)
    if ok == 0 and ko > 0:
        raise RuntimeError("aucune source de news joignable")

    _send_always([i for i in items if i["always"]], st, seen, cfg.get("always_max_per_topic", 3))
    items = [i for i in items if not i["always"]]

    mute = [m.lower() for m in cfg.get("mute_keywords", [])]
    crit_kw = [c.lower() for c in cfg.get("critical_keywords", [])]

    fresh, batch_keys = [], set()
    for it in sorted(items, key=lambda x: -x["ts"]):
        if it["key"] in seen or it["key"] in batch_keys:
            continue
        batch_keys.add(it["key"])
        if any(m in it["title"].lower() for m in mute):
            seen[it["key"]] = time.time()
            continue
        fresh.append(it)

    first_run = not st.get("initialized")
    for it in fresh:
        seen[it["key"]] = time.time()
    if first_run:
        # 1er passage : on mémorise l'existant sans rien envoyer (évite une avalanche)
        st["initialized"] = True
        print(f"News: initialisation, {len(fresh)} titres mémorisés")
        return

    recent[:] = [r for r in recent if time.time() - r[0] < 24 * 3600]
    recent_titles = [r[1] for r in recent]

    # dédoublonnage approximatif (même info reprise par plusieurs médias)
    deduped = []
    for it in fresh:
        if any(jaccard(it["title"], t) >= 0.5 for t in recent_titles + [d["title"] for d in deduped]):
            continue
        deduped.append(it)
    fresh = deduped[:60]

    ai = _ai_score(fresh, cfg_ai, recent_titles)
    scored = []
    for it in fresh:
        is_crit_kw = any(c in it["title"].lower() for c in crit_kw)
        if ai is not None:
            d = ai.get(it["key"], {})
            score = int(d.get("score", 0))
            crit = bool(d.get("critical")) or (is_crit_kw and score >= 6)
            resume, impact = d.get("resume", ""), d.get("impact", "")
        else:
            score = _keyword_score(it, cfg)
            crit, resume, impact = is_crit_kw, "", ""
        if crit:
            score = max(score, 10)
        scored.append({**it, "score": score, "critical": crit, "resume": resume, "impact": impact})

    selected = [s for s in scored if s["score"] >= cfg.get("min_score", 8) or s["critical"]]
    selected.sort(key=lambda s: (s["critical"], s["score"], s["ts"]), reverse=True)
    for s in selected[: cfg.get("max_per_run", 4)]:
        head = "🚨 <b>CRITIQUE</b>" if s["critical"] else f"📰 <b>{s['score']}/10</b>"
        lines = [f"{head} · {esc(s['source'])}"]
        lines.append(f"<b>{esc(s['resume'] or s['title'])}</b>")
        if s["impact"]:
            lines.append(f"→ {esc(s['impact'])}")
        if s["resume"]:
            lines.append(f"<i>{esc(s['title'])}</i>")
        if s["link"]:
            lines.append(f'<a href="{html.escape(s["link"], quote=True)}">Lire</a>')
        telegram.send("\n".join(lines), critical=s["critical"])
        recent.append([time.time(), s["title"]])

    # ménage : mémoire des titres vus sur 3 jours
    for k in [k for k, t in seen.items() if time.time() - t > 3 * 24 * 3600]:
        del seen[k]
