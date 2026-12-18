"""Apprentissage par la réaction du marché.

Idée : chaque news envoyée reçoit un « thème » (donné par l'IA, ex. « Ormuz / Iran »,
« Financement de l'IA »). L'outil note le prix du BTC à l'envoi, puis 4 h plus tard.
En comparant ce mouvement au mouvement habituel du BTC sur 4 h (n'importe quand),
il apprend quels thèmes font réellement bouger le marché :

  - thème qui revient souvent SANS mouvement supérieur à la normale  → note baissée
  - thème qui revient beaucoup en peu de temps (lassitude)           → note baissée
  - thème suivi de mouvements nettement plus forts que la normale    → note montée

Les news critiques (choc majeur) ne sont jamais baissées.
"""
from __future__ import annotations

import statistics
import time

from utils import http_get

H4 = 4 * 3600
PRICE_EVERY = 15 * 60          # un relevé de prix toutes les 15 min
KEEP_PRICES = 21 * 24 * 3600   # 3 semaines d'historique de prix
KEEP_SENT = 60 * 24 * 3600     # 2 mois d'historique de news


def _st(state: dict) -> dict:
    st = state.setdefault("learning", {})
    st.setdefault("prices", [])
    st.setdefault("sent", [])
    return st


# ------------------------------------------------------------------ prix du BTC
def _fetch_price() -> float | None:
    for url, get in (
        ("https://mempool.space/api/v1/prices", lambda j: j.get("USD")),
        ("https://api.coinbase.com/v2/prices/BTC-USD/spot", lambda j: float(j["data"]["amount"])),
    ):
        try:
            p = get(http_get(url, timeout=15, retries=1).json())
            if p:
                return float(p)
        except Exception:  # noqa: BLE001
            continue
    return None


def record_price(state: dict) -> None:
    st = _st(state)
    now = time.time()
    if st["prices"] and now - st["prices"][-1][0] < PRICE_EVERY:
        return
    p = _fetch_price()
    if p:
        st["prices"].append([now, p])
    st["prices"][:] = [x for x in st["prices"] if now - x[0] < KEEP_PRICES]


def _price_at(st: dict, ts: float, tol: float = 40 * 60) -> float | None:
    best = None
    for t, p in st["prices"]:
        d = abs(t - ts)
        if d <= tol and (best is None or d < best[0]):
            best = (d, p)
    return best[1] if best else None


def baseline_move(st: dict) -> float | None:
    """Mouvement absolu médian du BTC sur 4 h, pris à n'importe quel moment."""
    pr = st["prices"]
    moves = []
    j = 0
    for i, (t, p) in enumerate(pr):
        while j < len(pr) and pr[j][0] < t + H4 - 20 * 60:
            j += 1
        if j < len(pr) and abs(pr[j][0] - (t + H4)) <= 40 * 60:
            moves.append(abs(pr[j][1] / p - 1))
    return statistics.median(moves) if len(moves) >= 48 else None  # ≥ ~12 h d'échantillons


# ------------------------------------------------------------------ suivi des news envoyées
def record_sent(state: dict, theme: str, score: int, title: str) -> None:
    st = _st(state)
    now = time.time()
    st["sent"].append({"ts": now, "theme": theme or "Divers", "score": score,
                       "title": title[:140], "p0": _price_at(st, now, tol=20 * 60), "r4": None})


def update_outcomes(state: dict) -> None:
    st = _st(state)
    now = time.time()
    for s in st["sent"]:
        if s["r4"] is None and now - s["ts"] >= H4 + 10 * 60:
            p0 = s["p0"] or _price_at(st, s["ts"])
            p1 = _price_at(st, s["ts"] + H4)
            s["r4"] = abs(p1 / p0 - 1) if (p0 and p1) else -1  # -1 = impossible à mesurer
    st["sent"][:] = [s for s in st["sent"] if now - s["ts"] < KEEP_SENT]


def theme_stats(state: dict) -> dict[str, dict]:
    st = _st(state)
    now = time.time()
    base = baseline_move(st)
    out: dict[str, dict] = {}
    for s in st["sent"]:
        d = out.setdefault(s["theme"], {"n": 0, "recent72": 0, "moves": []})
        d["n"] += 1
        if now - s["ts"] < 72 * 3600:
            d["recent72"] += 1
        if s["r4"] is not None and s["r4"] >= 0:
            d["moves"].append(s["r4"])
    for d in out.values():
        d["n_eval"] = len(d["moves"])
        d["ratio"] = (statistics.median(d["moves"]) / base) if (base and d["moves"]) else None
    return out


def adjustment(state: dict, theme: str, cfg: dict) -> tuple[int, str]:
    """Correction de note (-3 à +1) et explication courte."""
    d = theme_stats(state).get(theme or "Divers")
    if not d:
        return 0, ""
    delta, why = 0, []
    min_n = cfg.get("min_samples", 4)
    if d["ratio"] is not None and d["n_eval"] >= min_n:
        if d["ratio"] < 0.7:
            delta -= 2
            why.append(f"sur {d['n_eval']} news de ce thème, BTC a moins bougé que d'habitude")
        elif d["ratio"] < 0.9:
            delta -= 1
            why.append(f"thème sans effet marché notable ({d['n_eval']} cas)")
        elif d["ratio"] >= 1.5 and d["recent72"] < cfg.get("fatigue_after", 3):
            delta += 1
            why.append(f"thème souvent suivi de mouvements forts ({d['n_eval']} cas)")
    fa = cfg.get("fatigue_after", 3)
    if d["recent72"] >= fa:
        delta -= 1 + (d["recent72"] - fa) // 2   # la lassitude s'alourdit à chaque répétition
        why.append(f"déjà {d['recent72']} fois en 3 jours")
    return max(-3, min(1, delta)), " ; ".join(why)


def themes_for_prompt(state: dict, limit: int = 30) -> str:
    stats = theme_stats(state)
    if not stats:
        return "(aucun pour l'instant)"
    lines = []
    for th, d in sorted(stats.items(), key=lambda kv: -kv[1]["n"])[:limit]:
        if d["ratio"] is None or d["n_eval"] < 4:
            eff = "effet marché encore inconnu"
        else:
            eff = "effet marché faible" if d["ratio"] < 0.9 else "effet marché fort" if d["ratio"] >= 1.5 else "effet marché normal"
        lines.append(f"- {th} ({d['n']} envois, {eff})")
    return "\n".join(lines)


def report(state: dict) -> str:
    """Résumé lisible pour la commande /themes."""
    stats = theme_stats(state)
    base = baseline_move(_st(state))
    if not stats:
        return "📊 Pas encore assez de news envoyées pour apprendre."
    lines = ["📊 <b>Ce que l'outil a appris</b>",
             f"Mouvement habituel du BTC sur 4 h : {base * 100:.2f} %" if base else "Mouvement habituel du BTC : en cours de mesure"]
    for th, d in sorted(stats.items(), key=lambda kv: -kv[1]["n"])[:15]:
        r = f"×{d['ratio']:.1f}".replace(".", ",") if d["ratio"] is not None else "—"
        lines.append(f"• {th} : {d['n']} news · mouvement après = {r} la normale ({d['n_eval']} mesurées)")
    lines.append("<i>×1 = BTC a bougé comme d'habitude ; ×2 = deux fois plus ; ×0,5 = deux fois moins.</i>")
    return "\n".join(lines)
