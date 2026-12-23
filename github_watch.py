"""Publications GitHub d'Anthropic liées à la crypto / cryptographie.

Toutes les 30 min, l'outil regarde les organisations GitHub d'Anthropic :
  - tout NOUVEAU dépôt public ;
  - toute nouvelle mise à jour d'un dépôt dont le nom, la description ou les
    sujets parlent de crypto / cryptographie / quantique.
Chaque candidat est ensuite noté par l'IA (même barème que les news) et n'est
envoyé que s'il atteint la note minimale : les petites mises à jour ne passent pas.
"""
from __future__ import annotations

import json
import os
import re
import time

import requests

import telegram
from utils import esc

API = "https://api.github.com"
CRYPTO_RE = re.compile(
    r"crypt|bitcoin|btc\b|blockchain|stablecoin|quantum|post-?quantum|lattice|zcash|ethereum|"
    r"signature|cipher|encrypt|zero[- ]knowledge|zk", re.I)


def _get(path: str, params: dict | None = None):
    h = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
         "User-Agent": "market-alerts"}
    tok = os.environ.get("GITHUB_TOKEN", "").strip()
    if tok:
        h["Authorization"] = f"Bearer {tok}"
    r = requests.get(API + path, headers=h, params=params or {}, timeout=30)
    r.raise_for_status()
    return r.json()


def _repos(owner: str) -> list[dict]:
    """Organisation GitHub, ou compte utilisateur si ce n'en est pas une."""
    try:
        return _get(f"/orgs/{owner}/repos", {"type": "public", "sort": "pushed", "per_page": 100})
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code == 404:
            return _get(f"/users/{owner}/repos", {"type": "owner", "sort": "pushed", "per_page": 100})
        raise


def _is_crypto(repo: dict) -> bool:
    text = " ".join([repo.get("name") or "", repo.get("description") or "", " ".join(repo.get("topics") or [])])
    return bool(CRYPTO_RE.search(text))


def _score(cands: list[dict], cfg_ai: dict) -> list[dict]:
    """Note chaque candidat par l'IA. Sans IA : rien n'est envoyé (prudence)."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key or not cands:
        return []
    from news import RUBRIC  # même barème que les news
    listing = "\n".join(
        f"{i}. [{c['kind']}] dépôt {c['repo']} — description : {c['desc'] or '(aucune)'} — détails : {c['detail']}"
        for i, c in enumerate(cands))
    prompt = f"""Tu filtres pour un trader crypto les publications GitHub d'Anthropic. Profil : {cfg_ai.get('trader_profile', '')}

Ne retiens que ce qui concerne la cryptomonnaie ou la cryptographie (sécurité de Bitcoin/Ethereum, post-quantique, cassage ou renforcement d'algorithmes de chiffrement) ET qui peut faire bouger le marché crypto.
Une simple correction, un changement de documentation, une mise à jour de dépendances ou un outil interne sans portée crypto vaut 1 à 3.

{RUBRIC}

Publications à noter :
{listing}

Réponds UNIQUEMENT avec un tableau JSON, un objet par publication, dans l'ordre :
[{{"id":0,"score":5,"resume":"1 phrase factuelle en français","impact":"pourquoi ça compte pour le marché crypto, 1 phrase"}}]"""
    try:
        r = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": cfg_ai.get("model", "claude-haiku-5-5"), "max_tokens": 3000,
                  "messages": [{"role": "user", "content": prompt}]},
            timeout=90,
        )
        r.raise_for_status()
        text = "".join(b.get("text", "") for b in r.json().get("content", []))
        data = json.loads(re.search(r"\[.*\]", text, re.S).group(0))
        for d in data:
            i = int(d.get("id", -1))
            if 0 <= i < len(cands):
                cands[i].update(score=int(d.get("score", 0) or 0), resume=d.get("resume", ""), impact=d.get("impact", ""))
        return cands
    except Exception as exc:  # noqa: BLE001
        print(f"GitHub Anthropic : notation IA indisponible ({exc}), rien envoyé")
        return []


def run(state: dict, cfg: dict, cfg_ai: dict) -> None:
    st = state.setdefault("github_watch", {})
    if time.time() - st.get("last", 0) < cfg.get("frequence_min", 30) * 60:
        return
    st["last"] = time.time()
    known: dict = st.setdefault("repos", {})          # nom complet -> dernier pushed_at vu
    first = not st.get("initialized")
    cands = []
    for org in cfg.get("orgs", ["anthropics", "anthropiclabs"]):
        for repo in _repos(org):
            name, pushed = repo["full_name"], repo.get("pushed_at")
            before = known.get(name)
            known[name] = pushed
            if first:
                continue
            base = {"repo": name, "desc": repo.get("description") or "", "url": repo["html_url"]}
            if before is None:
                cands.append({**base, "kind": "nouveau dépôt",
                              "detail": f"sujets : {', '.join(repo.get('topics') or []) or '—'}"})
            elif pushed != before and _is_crypto(repo):
                try:
                    commits = _get(f"/repos/{name}/commits", {"since": before, "per_page": 5})
                    msgs = " | ".join(c["commit"]["message"].splitlines()[0][:120] for c in commits) or "mise à jour"
                except Exception:  # noqa: BLE001
                    msgs = "mise à jour"
                cands.append({**base, "kind": "mise à jour", "detail": f"derniers changements : {msgs}",
                              "url": f"{repo['html_url']}/commits"})
    if first:
        st["initialized"] = True
        print(f"GitHub Anthropic : {len(known)} dépôts mémorisés")
        return
    if not cands:
        return
    scored = _score(cands, cfg_ai)
    print("GitHub Anthropic : " + ", ".join(f"{c['repo']}={c.get('score')}" for c in scored))
    for c in scored:
        if c.get("score", 0) < cfg.get("note_min", 8):
            continue
        lines = [f"📌 <b>Anthropic on Crypto · GitHub</b> · {c['score']}/10",
                 f"<b>{esc(c['resume'] or c['repo'])}</b>"]
        if c.get("impact"):
            lines.append(f"→ {esc(c['impact'])}")
        lines.append(f"<i>{esc(c['kind'])} : {esc(c['repo'])}</i>")
        lines.append(f'<a href="{c["url"]}">Voir sur GitHub</a>')
        telegram.send("\n".join(lines), critical=c["score"] >= 10)
