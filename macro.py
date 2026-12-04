"""Agenda macro : rappels la veille au soir et juste avant les publications."""
from __future__ import annotations

import time
from datetime import datetime, timedelta

import telegram
from utils import esc, fmt_day, http_get, now_local, to_local

FF_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
REFRESH_MIN = 60  # ForexFactory limite les appels : on recharge 1 fois par heure max

FLAGS = {"USD": "🇺🇸", "EUR": "🇪🇺", "GBP": "🇬🇧", "JPY": "🇯🇵", "CNY": "🇨🇳",
         "CAD": "🇨🇦", "AUD": "🇦🇺", "CHF": "🇨🇭", "NZD": "🇳🇿"}


def refresh(state: dict) -> None:
    st = state.setdefault("macro", {})
    if time.time() - st.get("fetched_at", 0) < REFRESH_MIN * 60 and st.get("events"):
        return
    data = http_get(FF_URL).json()
    st["events"] = data
    st["fetched_at"] = time.time()


def _is_critical(ev: dict, cfg: dict) -> bool:
    title = ev.get("title", "").lower()
    return any(k.lower() in title for k in cfg.get("critical_events", []))


def selected_events(state: dict, cfg: dict) -> list[dict]:
    """Events retenus selon ta config, avec heure locale et drapeau critique."""
    out = []
    for ev in state.get("macro", {}).get("events", []):
        if ev.get("country") not in cfg.get("countries", ["USD"]):
            continue
        crit = _is_critical(ev, cfg)
        if ev.get("impact") not in cfg.get("impacts", ["High"]) and not crit:
            continue
        try:
            dt = to_local(datetime.fromisoformat(ev["date"]))
        except Exception:  # noqa: BLE001
            continue
        out.append({**ev, "dt": dt, "critical": crit,
                    "key": f'{ev["date"]}|{ev["country"]}|{ev["title"]}'})
    return sorted(out, key=lambda e: e["dt"])


def _line(ev: dict, with_time: bool = True) -> str:
    flag = FLAGS.get(ev["country"], ev["country"])
    star = "🔴" if ev["critical"] else ("🟠" if ev.get("impact") == "High" else "🟡")
    parts = [f'{star} {flag} <b>{esc(ev["title"])}</b>']
    if with_time:
        parts.insert(0, f'{ev["dt"]:%H:%M}')
    details = []
    if ev.get("forecast"):
        details.append(f'consensus {esc(ev["forecast"])}')
    if ev.get("previous"):
        details.append(f'précédent {esc(ev["previous"])}')
    line = " ".join(parts)
    if details:
        line += f' — {", ".join(details)}'
    return line


def run(state: dict, cfg: dict) -> None:
    refresh(state)
    st = state["macro"]
    sent = st.setdefault("sent", {})
    now = now_local()
    events = selected_events(state, cfg)

    # 1) Rappel la veille au soir (un seul message pour tous les events de demain)
    if cfg.get("remind_evening_before", True) and now.hour >= cfg.get("evening_hour", 20):
        tomorrow = (now + timedelta(days=1)).date()
        todo = [e for e in events if e["dt"].date() == tomorrow and "evening" not in sent.get(e["key"], [])]
        if todo:
            crit = any(e["critical"] for e in todo)
            msg = [f"🗓 <b>Demain ({fmt_day(todo[0]['dt'])}) — agenda macro</b>"]
            msg += [_line(e) for e in todo]
            if crit:
                msg.append("\n⚠️ Journée à risque de volatilité : pense à ton exposition et à tes stops.")
            telegram.send("\n".join(msg), critical=False)
            for e in todo:
                sent.setdefault(e["key"], []).append("evening")

    # 2) Rappel avant publication (groupé par heure de sortie)
    window = cfg.get("remind_minutes_before", 30)
    groups: dict[datetime, list[dict]] = {}
    for e in events:
        mins = (e["dt"] - now).total_seconds() / 60
        # marge de 15 min : les tâches GitHub peuvent démarrer en retard
        if 0 < mins <= window + 15 and "before" not in sent.get(e["key"], []):
            groups.setdefault(e["dt"], []).append(e)
    for dt, evs in sorted(groups.items()):
        mins = int(round((dt - now).total_seconds() / 60))
        crit = any(e["critical"] for e in evs)
        head = "🚨" if crit else "⏰"
        msg = [f"{head} <b>Dans {mins} min ({dt:%H:%M})</b>"]
        msg += [_line(e, with_time=False) for e in evs]
        telegram.send("\n".join(msg), critical=crit)
        for e in evs:
            sent.setdefault(e["key"], []).append("before")

    # ménage : on oublie les events passés depuis plus de 8 jours
    cutoff = (now - timedelta(days=8)).isoformat()
    for k in list(sent):
        if k.split("|")[0] < cutoff[:10]:
            del sent[k]


def today_lines(state: dict, cfg: dict) -> list[str]:
    today = now_local().date()
    return [_line(e) for e in selected_events(state, cfg) if e["dt"].date() == today]


def week_lines(state: dict, cfg: dict) -> list[str]:
    now = now_local()
    out, cur_day = [], None
    for e in selected_events(state, cfg):
        if e["dt"] < now or e["dt"] > now + timedelta(days=7):
            continue
        if e["dt"].date() != cur_day:
            cur_day = e["dt"].date()
            out.append(f"\n<b>{fmt_day(e['dt']).capitalize()}</b>")
        out.append(_line(e))
    return out
