"""News filtrées : flux RSS + recherches Google News, notées par l'IA,
corrigées par ce que l'outil apprend de la réaction du marché (learning.py),
et limitées par un quota quotidien."""
from __future__ import annotations

import calendar
import html
import json
import os
import re
import time
from collections import Counter
from urllib.parse import quote_plus

import feedparser
import requests

import learning
import telegram
from utils import esc, http_get, jaccard, key_of, norm_title, now_local

GNEWS = "https://news.google.com/rss/search?q={q}+when:1d&hl=en-US&gl=US&ceid=US:en"
OFFICIAL = {"BCE", "SEC"}
SEC_HEADERS = {"User-Agent": "market-alerts personal tool contact@example.com"}

RUBRIC = """BARÈME STRICT (note l'impact probable sur BTC et les actifs risqués dans les 1 à 10 prochains jours) :
10 = choc systémique : décision Fed hors calendrier, guerre ouverte entre grandes puissances, faillite ou hack majeur (> 500 M$) d'un acteur central, effondrement d'un stablecoin majeur. Quelques fois PAR AN.
9 = fait nouveau qui change le scénario de la semaine : chiffre macro très loin du consensus, décision réglementaire US majeure, retournement majeur dans le financement de l'IA (data centers annulés, Nvidia/hyperscalers qui coupent leurs dépenses), flux ou ventes géantes. Environ 1 PAR SEMAINE.
8 = information nouvelle et utile pour un trader BTC aujourd'hui. Quelques-unes PAR JOUR au maximum.
5-7 = intéressant mais pas décisif. 1-4 = bruit : opinion, prédiction de prix, promotion, analyse sans fait nouveau.
0 = répète une info déjà envoyée ou déjà présente plus haut dans la liste.

RÈGLES :
- Une histoire qui dure depuis des jours (ex. tensions Iran / détroit d'Ormuz, guerre commerciale) : les mises à jour, déclarations et menaces valent 5 au plus. 8+ uniquement pour un fait nouveau majeur aux effets directs sur les marchés mondiaux (fermeture effective du détroit, frappe sur des infrastructures pétrolières majeures, entrée en guerre d'une grande puissance).
- Écosystème de l'IA : il pèse sur le Nasdaq et donc sur BTC. Compte : financement des data centers et des « neoclouds », dépenses d'investissement des hyperscalers, résultats ou prévisions de Nvidia, levées de fonds ou difficultés d'OpenAI / Anthropic / xAI, restrictions sur les puces. Ne compte PAS : lancements de produits, nouveaux modèles, annonces marketing.
- Ces fréquences sont des ordres de grandeur pour te calibrer, PAS des quotas : note chaque titre sur son seul contenu. Une semaine calme peut n'avoir aucun 9 ni aucun 8.
- Sois avare : en cas de doute entre deux notes, prends la plus basse."""


# ---------------------------------------------------------------- collecte
def collect(cfg: dict, always: list[dict] | None = None, topics: list[str] | None = None) -> tuple[list[dict], int, int]:
    sources = [(f["name"], f["url"], False, None) for f in cfg.get("feeds", [])]
    topics = cfg.get("my_topics", []) if topics is None else topics
    sources += [(f"Sujet : {t}", GNEWS.format(q=quote_plus(t)), True, None) for t in topics]
    sources += [(w["nom"], GNEWS.format(q=quote_plus(w["recherche"])), True, w) for w in (always or [])]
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
                "title": title, "link": e.get("link", ""), "source": name,
                "topic": is_topic, "official": name in OFFICIAL, "ts": ts, "always": always_q,
                "key": key_of("always", always_q["recherche"].lower(), norm_title(title)) if always_q
                       else key_of(norm_title(title)),
            })
    return items, ok, ko


# ---------------------------------------------------------------- notation
def _ai_score(items: list[dict], cfg_ai: dict, recent_sent: list[str], themes: str) -> dict[str, dict] | None:
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        print("News: pas de clé ANTHROPIC_API_KEY, tri de secours")
        return None
    if not items:
        return {}
    listing = "\n".join(f'{i}. [{it["source"]}] {it["title"]}' for i, it in enumerate(items))
    already = "\n".join(f"- {t}" for t in recent_sent[-30:]) or "(rien)"
    prompt = f"""Tu filtres l'actualité pour un trader. Profil : {cfg_ai.get('trader_profile', '')}

{RUBRIC}

THÈMES déjà utilisés (réutilise exactement le même libellé si la news en relève ; sinon crée un libellé court, 2 à 4 mots en français) :
{themes}

News déjà envoyées ces dernières 24 h :
{already}

Titres à noter :
{listing}

Réponds UNIQUEMENT avec un tableau JSON compact, un objet par titre, dans l'ordre :
[{{"id":0,"score":5,"critical":false,"theme":"…","resume":"…","impact":"…"}}]
"critical" : true seulement pour une note 10 pouvant provoquer un mouvement violent dans l'heure.
"resume" (1 phrase factuelle en français) et "impact" (pourquoi ça compte pour BTC, 1 phrase courte) : remplis-les SEULEMENT si la note est 8 ou plus, sinon mets "" pour économiser."""
    try:
        r = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": cfg_ai.get("model", "claude-haiku-5-5"), "max_tokens": 8000,
                  "messages": [{"role": "user", "content": prompt}]},
            timeout=120,
        )
        r.raise_for_status()
        text = "".join(b.get("text", "") for b in r.json().get("content", []))
        m = re.search(r"\[.*\]", text, re.S)
        data = json.loads(m.group(0)) if m else None
        if data is None:
            raise ValueError("réponse IA illisible")
        out = {items[int(d["id"])]["key"]: d for d in data if 0 <= int(d.get("id", -1)) < len(items)}
        if len(out) < len(items) * 0.8:
            raise ValueError(f"réponse IA incomplète ({len(out)}/{len(items)})")
        return out
    except Exception as exc:  # noqa: BLE001
        print(f"News: notation IA indisponible ({exc}), tri de secours")
        return None


def _fallback_score(it: dict, crit_kw: list[str]) -> int:
    """Tri de secours SANS IA : volontairement très strict (seul le critique passe)."""
    t = it["title"].lower()
    return 10 if any(c in t for c in crit_kw) else 0


# ---------------------------------------------------------------- suivis "toujours envoyer"
def _translate(titles: list[str], cfg_ai: dict) -> list[str]:
    """Traduit des titres en français (IA). En cas d'échec, garde l'original."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key or not titles:
        return titles
    listing = "\n".join(f"{i}. {t}" for i, t in enumerate(titles))
    prompt = ("Traduis ces titres d'actualité en français naturel, fidèlement, sans rien ajouter. "
              "Retire le nom du média en fin de titre (après le dernier « - »). "
              "Réponds UNIQUEMENT par un tableau JSON de chaînes, dans le même ordre.\n\n" + listing)
    try:
        r = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": cfg_ai.get("model", "claude-haiku-5-5"), "max_tokens": 2000,
                  "messages": [{"role": "user", "content": prompt}]},
            timeout=60,
        )
        r.raise_for_status()
        text = "".join(b.get("text", "") for b in r.json().get("content", []))
        out = json.loads(re.search(r"\[.*\]", text, re.S).group(0))
        if len(out) == len(titles) and all(isinstance(x, str) and x.strip() for x in out):
            return out
    except Exception as exc:  # noqa: BLE001
        print(f"News: traduction indisponible ({exc})")
    return titles


def _media(title: str) -> str:
    return title.rsplit(" - ", 1)[1].strip() if " - " in title else ""


def _send_always(items: list[dict], st: dict, seen: dict, cap: int, cfg_ai: dict) -> None:
    """Suivis "toujours envoyer" : pas de note, pas de filtre, seulement l'anti-doublon."""
    known: list = st.setdefault("always_known", [])
    by_q: dict[str, list[dict]] = {}
    names: dict[str, str] = {}
    for it in sorted(items, key=lambda x: -x["ts"]):
        if it["key"] in seen:
            continue
        seen[it["key"]] = time.time()
        q = it["always"]["recherche"]
        names[q] = it["always"]["nom"]
        if any(jaccard(it["title"], o["title"]) >= 0.5 for o in by_q.get(q, [])):
            continue
        by_q.setdefault(q, []).append(it)
    to_send = []
    for q, lst in by_q.items():
        if q.lower() not in known:  # suivi tout juste ajouté : seulement la plus récente
            known.append(q.lower())
            lst = lst[:1]
        to_send += [(q, it) for it in lst[:cap]]
    # suivis avec note_min : notés par l'IA, envoyés seulement s'ils atteignent la note
    gated = [(q, it) for q, it in to_send if it["always"].get("note_min")]
    plain = [(q, it) for q, it in to_send if not it["always"].get("note_min")]
    if gated:
        ai = _ai_score([it for _, it in gated], cfg_ai, [], "(suivi officiel)")
        if ai is None:  # sans IA, prudence : rien
            gated = []
        for q, it in gated:
            d = ai.get(it["key"], {})
            sc = int(d.get("score", 0) or 0)
            print(f"Suivi {names[q]} : {sc}/10 — {it['title'][:80]}")
            if sc < it["always"]["note_min"]:
                continue
            lines = [f"📌 <b>{esc(names[q])}</b> · {sc}/10", f"<b>{esc(d.get('resume') or it['title'])}</b>"]
            if d.get("impact"):
                lines.append(f"→ {esc(d['impact'])}")
            lines.append(f"<i>{esc(it['title'])}</i>")
            if it["link"]:
                lines.append(f'<a href="{html.escape(it["link"], quote=True)}">Lire</a>')
            telegram.send("\n".join(lines), critical=sc >= 10)
    fr = _translate([it["title"] for _, it in plain], cfg_ai)
    for (q, it), titre in zip(plain, fr):
        media = _media(it["title"])
        lines = [f"📌 <b>{esc(names[q])}</b>" + (f" · {esc(media)}" if media else ""),
                 f"<b>{esc(titre)}</b>"]
        if titre != it["title"]:
            lines.append(f"<i>{esc(it['title'])}</i>")
        if it["link"]:
            lines.append(f'<a href="{html.escape(it["link"], quote=True)}">Lire</a>')
        telegram.send("\n".join(lines))


# ---------------------------------------------------------------- passage
def run(state: dict, cfg: dict, cfg_ai: dict, always: list[dict] | None = None) -> None:
    st = state.setdefault("news", {})
    seen: dict = st.setdefault("seen", {})
    recent: list = st.setdefault("recent_sent", [])  # [[ts, titre]]
    lcfg = cfg.get("learning", {})
    learning.record_price(state)
    learning.update_outcomes(state)

    # suivis "lents" (frequence_min) : vérifiés moins souvent, pour ménager Google News
    last_check: dict = st.setdefault("always_last_check", {})
    due = []
    for w in always or []:
        f = w.get("frequence_min")
        if f and time.time() - last_check.get(w["recherche"], 0) < f * 60:
            continue
        last_check[w["recherche"]] = time.time()
        due.append(w)
    # sujets Google News : chacun vérifié toutes les N min (étalé), pour éviter les refus (429)
    every = cfg.get("topics_every_min", 15) * 60
    topic_last: dict = st.setdefault("topic_last_check", {})
    topics = sorted(cfg.get("my_topics", []), key=lambda t: topic_last.get(t, 0))
    topics = [t for t in topics if time.time() - topic_last.get(t, 0) >= every][: cfg.get("topics_per_run", 4)]
    for t in topics:
        topic_last[t] = time.time()
    items, ok, ko = collect(cfg, due, topics)
    if ok == 0 and ko > 0:
        raise RuntimeError("aucune source de news joignable")

    _send_always([i for i in items if i["always"]], st, seen, cfg.get("always_max_per_topic", 3), cfg_ai)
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
        st["initialized"] = True
        print(f"News: initialisation, {len(fresh)} titres mémorisés")
        return

    recent[:] = [r for r in recent if time.time() - r[0] < 24 * 3600]
    recent_titles = [r[1] for r in recent]
    deduped = []
    for it in fresh:
        if any(jaccard(it["title"], t) >= 0.5 for t in recent_titles + [d["title"] for d in deduped]):
            continue
        deduped.append(it)
    fresh = deduped[:50]
    if not fresh:
        return

    ai = _ai_score(fresh, cfg_ai, recent_titles, learning.themes_for_prompt(state))
    _health_ai(st, ai is not None)

    scored = []
    for it in fresh:
        is_crit_kw = any(c in it["title"].lower() for c in crit_kw)
        if ai is not None:
            d = ai.get(it["key"], {})
            score = int(d.get("score", 0) or 0)
            crit = bool(d.get("critical")) and score >= 10
            theme = (d.get("theme") or "Divers").strip()[:40]
            resume, impact = d.get("resume", ""), d.get("impact", "")
        else:
            score = _fallback_score(it, crit_kw)
            crit, theme, resume, impact = score >= 10, "Divers", "", ""
        # l'apprentissage corrige la note (jamais pour une news critique)
        adj, why = (0, "") if crit else learning.adjustment(state, theme, lcfg)
        scored.append({**it, "raw": score, "score": max(0, min(10, score + adj)), "adj": adj, "why": why,
                       "critical": crit, "theme": theme, "resume": resume, "impact": impact,
                       "crit_kw": is_crit_kw})

    dist = Counter(s["raw"] for s in scored)
    print("News: " + ("IA" if ai is not None else "tri de secours") + f" — {len(scored)} titres notés, "
          + "notes " + ", ".join(f"{k}:{v}" for k, v in sorted(dist.items(), reverse=True)))

    # quota quotidien (les critiques passent toujours)
    today = now_local().date().isoformat()
    day = st.setdefault("day", {})
    if day.get("date") != today:
        day.clear()
        day.update({"date": today, "count": 0})
    budget = cfg.get("max_per_day", 8) - day["count"]

    selected = [s for s in scored if s["critical"] or s["score"] >= cfg.get("min_score", 8)]
    selected.sort(key=lambda s: (s["critical"], s["score"], s["ts"]), reverse=True)
    per_theme = day.setdefault("themes", {})
    sent = 0
    for s in selected:
        if sent >= cfg.get("max_per_run", 3):
            break
        if not s["critical"]:
            if budget <= 0:
                break
            if per_theme.get(s["theme"], 0) >= cfg.get("max_per_theme_per_day", 2):
                continue
        head = "🚨 <b>CRITIQUE</b>" if s["critical"] else f"📰 <b>{s['score']}/10</b>"
        lines = [f"{head} · {esc(s['theme'])} · {esc(s['source'])}",
                 f"<b>{esc(s['resume'] or s['title'])}</b>"]
        if s["impact"]:
            lines.append(f"→ {esc(s['impact'])}")
        if s["adj"]:
            lines.append(f"<i>Note {'+' if s['adj'] > 0 else ''}{s['adj']} : {esc(s['why'])}</i>")
        if s["resume"]:
            lines.append(f"<i>{esc(s['title'])}</i>")
        if s["link"]:
            lines.append(f'<a href="{html.escape(s["link"], quote=True)}">Lire</a>')
        telegram.send("\n".join(lines), critical=s["critical"])
        recent.append([time.time(), s["title"]])
        learning.record_sent(state, s["theme"], s["score"], s["title"])
        sent += 1
        if not s["critical"]:
            budget -= 1
            day["count"] += 1
            per_theme[s["theme"]] = per_theme.get(s["theme"], 0) + 1

    for k in [k for k, t in seen.items() if time.time() - t > 3 * 24 * 3600]:
        del seen[k]


def _health_ai(st: dict, ok: bool) -> None:
    """Prévient (1 fois par jour max) si l'IA ne répond plus depuis 1 h."""
    h = st.setdefault("ai_health", {})
    if ok:
        if h.get("alerted"):
            telegram.send("✅ Le tri des news par IA fonctionne à nouveau.")
        h.clear()
        return
    h.setdefault("down_since", time.time())
    today = now_local().date().isoformat()
    if time.time() - h["down_since"] > 3600 and h.get("alerted") != today:
        telegram.send("⚠️ <b>Le tri des news par IA ne répond plus</b> (crédit épuisé ou clé invalide ?).\n"
                      "En attendant, seules les news critiques sont envoyées. Vérifie console.anthropic.com.")
        h["alerted"] = today
