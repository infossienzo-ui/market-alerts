"""Réveil de vieux BTC : ère Satoshi (2009-2011) et OG (2012-2016).

À chaque passage, l'outil lit les nouveaux blocs Bitcoin (environ 1 toutes les
10 min) et repère les dépenses de coins dont le format trahit l'âge :
  - P2PK : signature seule, format des récompenses de minage 2009-2011 ;
  - P2PKH à clé publique non compressée (65 octets, 0x04…), courant avant ~2014.
Pour ces seules entrées, il vérifie la date de création et le montant.
Il additionne ensuite les BTC réveillés sur une fenêtre glissante et alerte
au-delà d'un seuil, avec des indices de regroupement (même acteur ?).

Limite connue : les vieux coins P2PKH à clé compressée (2013-2016) ne sont pas
repérés par ce filtre ; le volet OG est donc un minimum, pas un total.
"""
from __future__ import annotations

import io
import struct
import time
from collections import Counter
from datetime import datetime, timezone

import telegram
from utils import http_get, now_local, to_local

BASES = ["https://mempool.space/api", "https://blockstream.info/api"]
ERA_LABEL = {"satoshi": "ère Satoshi (2009-2011)", "og": "OG (2012-2016)"}


# ------------------------------------------------------------------ accès API
def _api(state: dict, path: str, kind: str = "json"):
    """Essaie la source qui a marché en dernier, puis l'autre."""
    pref = state.get("api_base", BASES[0])
    order = [pref] + [b for b in BASES if b != pref]
    last = None
    for base in order:
        try:
            r = http_get(base + path, timeout=30, retries=1)
            state["api_base"] = base
            return r.json() if kind == "json" else (r.text if kind == "text" else r.content)
        except Exception as exc:  # noqa: BLE001
            last = exc
    raise RuntimeError(f"API blockchain injoignable ({path}) : {last}")


# ------------------------------------------------------------------ lecture d'un bloc brut
def _varint(s: io.BytesIO) -> int:
    b = s.read(1)[0]
    if b < 0xFD:
        return b
    fmt, n = {0xFD: ("<H", 2), 0xFE: ("<I", 4), 0xFF: ("<Q", 8)}[b]
    return struct.unpack(fmt, s.read(n))[0]


def parse_block(raw: bytes) -> list[dict]:
    s = io.BytesIO(raw)
    s.read(80)
    txs = []
    for _ in range(_varint(s)):
        s.read(4)
        segwit = s.read(2) == b"\x00\x01"
        if not segwit:
            s.seek(-2, 1)
        vin = []
        for _ in range(_varint(s)):
            prev = s.read(32)[::-1].hex()
            idx = struct.unpack("<I", s.read(4))[0]
            script = s.read(_varint(s))
            s.read(4)
            vin.append({"prev": prev, "idx": idx, "script": script, "wit": 0})
        vout = []
        for _ in range(_varint(s)):
            vout.append(struct.unpack("<q", s.read(8))[0] / 1e8)
            s.read(_varint(s))
        if segwit:
            for v in vin:
                n = _varint(s)
                v["wit"] = n
                for _ in range(n):
                    s.read(_varint(s))
        s.read(4)
        txs.append({"vin": vin, "vout": vout})
    if s.tell() != len(raw):
        raise ValueError("bloc mal lu")
    return txs


def _pushes(script: bytes) -> list[bytes] | None:
    out, i = [], 0
    while i < len(script):
        op = script[i]
        i += 1
        if 1 <= op <= 75:
            n = op
        elif op == 76:
            n = script[i]; i += 1
        elif op == 77:
            n = struct.unpack("<H", script[i:i + 2])[0]; i += 2
        else:
            return None
        if i + n > len(script):
            return None
        out.append(script[i:i + n])
        i += n
    return out


def _is_sig(b: bytes) -> bool:
    return 60 <= len(b) <= 74 and b[0] == 0x30


def classify(inp: dict) -> str | None:
    if inp["wit"] or inp["prev"] == "0" * 64:
        return None
    p = _pushes(inp["script"])
    if not p:
        return None
    if len(p) == 1 and _is_sig(p[0]):
        return "p2pk"
    if len(p) == 2 and _is_sig(p[0]) and len(p[1]) == 65 and p[1][0] == 0x04:
        return "p2pkh_u"
    return None


def _era(created_ts: int) -> str | None:
    y = datetime.fromtimestamp(created_ts, timezone.utc).year
    return "satoshi" if y <= 2011 else "og" if y <= 2016 else None


# ------------------------------------------------------------------ traitement d'un bloc
def scan_block(st: dict, height: int) -> list[dict]:
    bh = _api(st, f"/block-height/{height}", "text").strip()
    btime = _api(st, f"/block/{bh}")["timestamp"]
    txs = parse_block(_api(st, f"/block/{bh}/raw", "bytes"))
    cache: dict[str, dict] = {}
    found = []
    for t in txs:
        olds = []
        for v in t["vin"]:
            kind = classify(v)
            if not kind:
                continue
            if v["prev"] not in cache:
                p = _api(st, f"/tx/{v['prev']}")
                cache[v["prev"]] = {"time": p["status"].get("block_time"),
                                    "vout": [o["value"] / 1e8 for o in p["vout"]]}
            p = cache[v["prev"]]
            if not p["time"] or v["idx"] >= len(p["vout"]):
                continue
            era = _era(p["time"])
            if era:
                olds.append({"era": era, "btc": p["vout"][v["idx"]],
                             "year": datetime.fromtimestamp(p["time"], timezone.utc).year})
        for era in ("satoshi", "og"):
            sel = [o for o in olds if o["era"] == era]
            if sel:
                found.append({
                    "t": btime, "h": height, "era": era,
                    "btc": round(sum(o["btc"] for o in sel), 8),
                    "n_old": len(sel),
                    "rewards50": sum(1 for o in sel if abs(o["btc"] - 50) < 1e-8),
                    "years": [min(o["year"] for o in sel), max(o["year"] for o in sel)],
                    "shape": f"{len(t['vin'])}in-{len(t['vout'])}out",
                    "out_max": round(max(t["vout"]), 8) if t["vout"] else 0,
                })
    return found


# ------------------------------------------------------------------ passage
def _fmt_btc(x: float) -> str:
    return f"{x:,.0f}".replace(",", " ") if x >= 10 else f"{x:.2f}".replace(".", ",")


def _alert_msg(era: str, evs: list[dict], total: float, hours: int) -> str:
    shapes = Counter(e["shape"] for e in evs)
    shape, n_shape = shapes.most_common(1)[0]
    rewards = sum(e["rewards50"] for e in evs)
    years = (min(e["years"][0] for e in evs), max(e["years"][1] for e in evs))
    first = to_local(datetime.fromtimestamp(min(e["t"] for e in evs), timezone.utc))
    head = "🚨" if era == "satoshi" else "🟠"
    lines = [f"{head} <b>Réveil de vieux BTC — {ERA_LABEL[era]}</b>",
             f"<b>{_fmt_btc(total)} BTC</b> dépensés sur {hours} h · {len(evs)} transactions · coins de {years[0]}"
             + (f"-{years[1]}" if years[1] != years[0] else ""),
             f"Depuis {first:%d/%m %H:%M}"]
    if rewards:
        lines.append(f"{rewards} récompenses de minage de 50 BTC")
    if len(evs) >= 3 and n_shape / len(evs) >= 0.7:
        lines.append(f"Schéma identique sur {n_shape}/{len(evs)} transactions ({shape}) → probablement <b>un seul acteur</b>")
    lines.append("<i>Bouger ≠ vendre : surveille si ces coins arrivent ensuite sur un exchange ou un desk OTC.</i>")
    return "\n".join(lines)


def run(state: dict, cfg: dict) -> None:
    st = state.setdefault("oldcoins", {})
    events: list = st.setdefault("events", [])
    alerts: dict = st.setdefault("alerts", {})
    tip = int(_api(st, "/blocks/tip/height", "text").strip())

    last = st.get("last_height")
    if last is None:  # 1er passage : on démarre maintenant, sans relire le passé
        st["last_height"] = tip
        print(f"Vieux BTC : démarrage au bloc {tip}")
        return
    backlog = cfg.get("max_backlog_blocks", 36)
    if tip - last > backlog:  # longue panne : on ne rattrape que les dernières heures
        last = tip - backlog
    for h in range(last + 1, min(tip, last + cfg.get("max_blocks_per_run", 3)) + 1):
        events.extend(scan_block(st, h))
        st["last_height"] = h

    now = time.time()
    keep = max(48, cfg.get("window_hours", 6)) * 3600
    events[:] = [e for e in events if now - e["t"] < keep]

    hours = cfg.get("window_hours", 6)
    cooldown = cfg.get("cooldown_hours", 6) * 3600
    for era, thr in cfg.get("threshold_btc", {"satoshi": 200, "og": 1000}).items():
        win = [e for e in events if e["era"] == era and now - e["t"] < hours * 3600]
        total = sum(e["btc"] for e in win)
        a = alerts.get(era, {})
        if total < thr:
            continue
        # nouvelle alerte si : pas d'alerte récente, ou le volume a doublé depuis la dernière
        if now - a.get("ts", 0) > cooldown or total >= 2 * a.get("level", total + 1):
            telegram.send(_alert_msg(era, win, total, hours), critical=(era == "satoshi"))
            alerts[era] = {"ts": now, "level": total}


def briefing_line(state: dict) -> str | None:
    events = state.get("oldcoins", {}).get("events", [])
    now = time.time()
    day = [e for e in events if now - e["t"] < 24 * 3600]
    if not state.get("oldcoins", {}).get("last_height"):
        return None
    s = sum(e["btc"] for e in day if e["era"] == "satoshi")
    o = sum(e["btc"] for e in day if e["era"] == "og")
    return f"Vieux BTC réveillés (24 h) : Satoshi {_fmt_btc(s)} BTC · OG {_fmt_btc(o)} BTC"
