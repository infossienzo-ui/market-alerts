"""Flux nets quotidiens des ETF spot BTC / ETH (source : Farside, en M$)."""
from __future__ import annotations

import re
import statistics
from datetime import datetime, timedelta

import lxml.html

import telegram
from utils import esc, fmt_musd, http_get, now_local

URLS = {
    "BTC": "https://farside.co.uk/bitcoin-etf-flow-all-data/",
    "ETH": "https://farside.co.uk/ethereum-etf-flow-all-data/",
}
DATE_RE = re.compile(r"^\d{1,2} [A-Za-z]{3} \d{4}$")


def _num(cell: str) -> float | None:
    c = cell.strip().replace(",", "")
    if c in ("", "-", "–", "—"):
        return None
    neg = c.startswith("(") and c.endswith(")")
    c = c.strip("()")
    try:
        v = float(c)
    except ValueError:
        return None
    return -v if neg else v


def parse(html_text: str) -> list[dict]:
    """Renvoie [{date, total, pending, by_ticker}] du plus ancien au plus récent."""
    doc = lxml.html.fromstring(html_text)
    rows_out: list[dict] = []
    for table in doc.xpath("//table"):
        header: list[str] | None = None
        for tr in table.xpath(".//tr"):
            cells = [" ".join(td.text_content().split()) for td in tr.xpath("./th|./td")]
            if not cells:
                continue
            if cells[-1].lower() == "total" and header is None:
                header = cells
                continue
            if header and DATE_RE.match(cells[0]) and len(cells) == len(header):
                vals = [_num(c) for c in cells[1:-1]]
                total = _num(cells[-1])
                rows_out.append({
                    "date": datetime.strptime(cells[0], "%d %b %Y").date().isoformat(),
                    "total": total,
                    "pending": any(v is None for v in vals),
                    "by_ticker": {h: v for h, v in zip(header[1:-1], vals) if v is not None},
                })
        if rows_out:
            break
    if not rows_out:
        raise ValueError("Tableau Farside introuvable (mise en page changée ou page bloquée)")
    rows_out.sort(key=lambda r: r["date"])
    return rows_out


def analyse(rows: list[dict], idx: int) -> dict:
    """Contexte statistique du jour idx : moyenne/écart-type 30 séances, z-score, série, cumul 5 j."""
    today = rows[idx]
    hist = [r["total"] for r in rows[max(0, idx - 30):idx] if r["total"] is not None]
    mean = statistics.fmean(hist) if hist else 0.0
    sd = statistics.pstdev(hist) if len(hist) > 1 else 0.0
    z = (today["total"] - mean) / sd if sd else 0.0
    sign = 1 if today["total"] > 0 else -1 if today["total"] < 0 else 0
    streak = 0
    for r in reversed(rows[: idx + 1]):
        if r["total"] is None:
            break
        s = 1 if r["total"] > 0 else -1 if r["total"] < 0 else 0
        if s != sign or s == 0:
            break
        streak += 1
    last5 = [r["total"] for r in rows[max(0, idx - 4): idx + 1] if r["total"] is not None]
    # repères lisibles : taille d'un jour "normal" et dernier jour aussi fort dans le même sens
    typical = statistics.median([abs(x) for x in hist]) if hist else 0.0
    mult = abs(today["total"]) / typical if typical else 0.0
    since, back = None, 0
    for r in reversed(rows[:idx]):
        if r["total"] is None:
            continue
        back += 1
        if sign and r["total"] * sign >= abs(today["total"]):
            since = r["date"]
            break
    return {"mean30": mean, "sd30": sd, "z": z, "streak": streak, "sign": sign, "sum5": sum(last5),
            "typical": typical, "mult": mult, "since": since, "back": back}


def _x(m: float) -> str:
    return f"×{m:.1f}".replace(".", ",")


def _record(a: dict) -> str | None:
    """« Plus forte entrée depuis le … » si c'est rare (au moins 10 séances)."""
    if not a["sign"] or a["back"] < 10:
        return None
    sens = "entrée" if a["sign"] > 0 else "sortie"
    if a["since"] is None:
        return f"Plus forte {sens} de tout l'historique disponible"
    d = datetime.fromisoformat(a["since"])
    return f"Plus forte {sens} depuis le {d:%d/%m/%Y} ({a['back']} séances)"


def format_msg(asset: str, row: dict, a: dict, alert_reasons: list[str], partial: bool) -> str:
    d = datetime.fromisoformat(row["date"])
    icon = "🟢" if row["total"] > 0 else "🔴" if row["total"] < 0 else "⚪️"
    head = "🚨 " if alert_reasons else ""
    lines = [f"{head}{icon} <b>ETF {asset} — {d:%d/%m}</b> : <b>{fmt_musd(row['total'])}</b>"
             + (" <i>(partiel)</i>" if partial else "")]
    lines.append(f"Un jour normal ≈ ±{a['typical']:.0f} M$ → aujourd'hui <b>{_x(a['mult'])}</b> · cumul 5 j {fmt_musd(a['sum5'])}")
    rec = _record(a)
    if rec:
        lines.append(rec)
    if a["streak"] >= 2:
        sens = "d'entrées" if a["sign"] > 0 else "de sorties"
        lines.append(f"{a['streak']} séances {sens} d'affilée")
    movers = sorted(row["by_ticker"].items(), key=lambda kv: abs(kv[1]), reverse=True)
    movers = [(t, v) for t, v in movers if abs(v) >= 0.05][:3]
    if movers:
        lines.append("Principaux : " + ", ".join(f"{esc(t)} {v:+.0f}" for t, v in movers))
    if alert_reasons:
        lines.append("⚠️ " + " ; ".join(alert_reasons))
    return "\n".join(lines)


def run(state: dict, cfg: dict) -> None:
    st = state.setdefault("etf", {})
    sent = st.setdefault("sent_dates", {})
    latest = st.setdefault("latest", {})
    now = now_local()
    errors = []
    for asset in cfg.get("assets", ["BTC", "ETH"]):
        try:
            rows = parse(http_get(URLS[asset]).text)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{asset}: {exc}")
            continue
        # dernière séance avec un total publié
        idx = max((i for i, r in enumerate(rows) if r["total"] is not None), default=None)
        if idx is None:
            continue
        row = rows[idx]
        a = analyse(rows, idx)
        latest[asset] = {"date": row["date"], "total": row["total"], **a}
        if sent.get(asset) == row["date"]:
            continue
        # Si certains ETF ne sont pas encore publiés, on attend jusqu'au lendemain midi.
        partial = row["pending"]
        deadline = datetime.fromisoformat(row["date"]).replace(tzinfo=now.tzinfo) + timedelta(days=1, hours=12)
        if partial and now < deadline:
            continue
        reasons = []
        thr = cfg.get("alert_threshold_musd", {}).get(asset)
        if thr and abs(row["total"]) >= thr:
            reasons.append(f"flux au-delà de ±{thr} M$")
        if a["sd30"] and abs(a["z"]) >= cfg.get("alert_zscore", 2.0):
            reasons.append(f"flux exceptionnel ({_x(a['mult'])} un jour normal)")
        if a["streak"] >= cfg.get("alert_streak_days", 5):
            reasons.append(f"{a['streak']} séances dans le même sens")
        telegram.send(format_msg(asset, row, a, reasons, partial), critical=False)
        sent[asset] = row["date"]
    if errors and len(errors) == len(cfg.get("assets", ["BTC", "ETH"])):
        raise RuntimeError("; ".join(errors))
    for e in errors:
        print("ETF:", e)


def briefing_lines(state: dict) -> list[str]:
    out = []
    for asset, v in state.get("etf", {}).get("latest", {}).items():
        d = datetime.fromisoformat(v["date"])
        out.append(f"ETF {asset} ({d:%d/%m}) : {fmt_musd(v['total'])} · cumul 5 j {fmt_musd(v['sum5'])}")
    return out
