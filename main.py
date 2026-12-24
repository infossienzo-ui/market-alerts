"""Market Alerts — lancé toutes les 5 minutes par GitHub Actions.

Usage :
    python main.py           passage normal
    python main.py --test    envoie un message de test + l'agenda du jour
"""
from __future__ import annotations

import json
import sys
import time
import traceback
from pathlib import Path

import yaml

import commands, etf, github_watch, macro, macro_results, news, oldcoins, telegram
from utils import esc, fmt_day, now_local, set_tz

ROOT = Path(__file__).parent
STATE_FILE = ROOT / "state.json"
WATCHLIST = ROOT / "watchlist.yaml"
FAIL_ALERT_AFTER_H = 3  # on te prévient si une source est en panne depuis 3 h


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception:  # noqa: BLE001
            print("state.json illisible, on repart de zéro")
    return {}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1, default=str))


def guarded(name: str, label: str, state: dict, fn) -> None:
    """Exécute un module ; si une source reste en panne, préviens une fois par jour."""
    health = state.setdefault("health", {}).setdefault(name, {})
    try:
        fn()
        if health.get("down_since") and health.get("alerted"):
            telegram.send(f"✅ {label} : la source fonctionne à nouveau.")
        health.clear()
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        health.setdefault("down_since", time.time())
        today = now_local().date().isoformat()
        if time.time() - health["down_since"] > FAIL_ALERT_AFTER_H * 3600 and health.get("alerted") != today:
            telegram.send(f"⚠️ <b>{label}</b> ne répond plus depuis plus de {FAIL_ALERT_AFTER_H} h.\n"
                          f"<i>{esc(str(exc)[:300])}</i>")
            health["alerted"] = today


def briefings(state: dict, cfg: dict) -> None:
    b = cfg.get("briefing", {})
    if not b.get("enabled", True):
        return
    now = now_local()
    st = state.setdefault("briefing", {})
    mcfg = cfg.get("macro", {})

    h = b.get("daily_hour", 8)
    if h <= now.hour < h + 3 and st.get("daily") != now.date().isoformat():
        lines = [f"☀️ <b>Briefing — {fmt_day(now)}</b>", "", "<b>Agenda macro du jour</b>"]
        ev = macro.today_lines(state, mcfg) if mcfg.get("enabled", True) else []
        lines += ev or ["Rien de majeur au programme."]
        if cfg.get("etf", {}).get("enabled", True):
            etf_lines = etf.briefing_lines(state)
            if etf_lines:
                lines += ["", "<b>Derniers flux ETF</b>"] + etf_lines
        oc = oldcoins.briefing_line(state) if cfg.get("oldcoins", {}).get("enabled", True) else None
        if oc:
            lines += ["", oc]
        telegram.send("\n".join(lines))
        st["daily"] = now.date().isoformat()

    days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    wd = days.index(b.get("weekly_day", "sunday").lower())
    wh = b.get("weekly_hour", 19)
    week_id = f"{now.isocalendar().year}-W{now.isocalendar().week}"
    if now.weekday() == wd and wh <= now.hour < wh + 3 and st.get("weekly") != week_id:
        lines = ["📅 <b>La semaine à venir — agenda macro</b>"]
        lines += macro.week_lines(state, mcfg) or ["Aucun événement majeur repéré."]
        lines.append("\n🔴 critique · 🟠 fort impact")
        telegram.send("\n".join(lines))
        st["weekly"] = week_id


def main() -> None:
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    set_tz(cfg.get("timezone", "Europe/Paris"))
    q = cfg.get("quiet_hours", {})
    telegram.configure(q.get("start", 0), q.get("end", 7))
    state = load_state()

    if "--test" in sys.argv:
        try:
            macro.refresh(state)
            ev = macro.today_lines(state, cfg.get("macro", {}))
        except Exception as exc:  # noqa: BLE001
            ev = [f"(agenda indisponible : {esc(str(exc)[:200])})"]
        telegram.send("✅ <b>Market Alerts est bien branché.</b>\n\nAgenda macro du jour :\n"
                      + ("\n".join(ev) if ev else "Rien de majeur au programme."))
        save_state(state)
        return

    if cfg.get("macro", {}).get("enabled", True):
        guarded("macro", "Agenda macro (ForexFactory)", state, lambda: macro.run(state, cfg["macro"]))
        guarded("macro_results", "Résultats macro publiés", state,
                lambda: macro_results.run(state, cfg["macro"], cfg.get("ai", {})))
    if cfg.get("etf", {}).get("enabled", True):
        guarded("etf", "Flux ETF (Farside)", state, lambda: etf.run(state, cfg["etf"]))
    if cfg.get("oldcoins", {}).get("enabled", True):
        guarded("oldcoins", "Vieux BTC (blockchain)", state, lambda: oldcoins.run(state, cfg.get("oldcoins", {})))
    # commandes envoyées au bot depuis ton téléphone (/suivre, /retirer, /liste)
    try:
        commands.process(state, WATCHLIST)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    always = [commands._norm(t) for t in cfg.get("news", {}).get("always_send", []) or []] + commands.load_watchlist(WATCHLIST)

    if cfg.get("news", {}).get("enabled", True):
        guarded("news", "News", state, lambda: news.run(state, cfg["news"], cfg.get("ai", {}), always))
    if cfg.get("github_watch", {}).get("enabled", True):
        guarded("github_watch", "GitHub Anthropic", state,
                lambda: github_watch.run(state, cfg.get("github_watch", {}), cfg.get("ai", {})))
    try:
        briefings(state, cfg)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    save_state(state)


if __name__ == "__main__":
    main()
