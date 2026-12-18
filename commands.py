"""Commandes Telegram : gérer tes suivis depuis ton téléphone.

/suivre <sujet>   ajoute un suivi (toutes ses news te sont envoyées, sans filtre)
/retirer <sujet>  retire un suivi (ou /retirer 2 pour le n°2 de la liste)
/liste            affiche tes suivis
/aide             rappelle les commandes
"""
from __future__ import annotations

import os
from pathlib import Path

import requests
import yaml

import learning
import telegram
from utils import esc

AIDE = (
    "🤖 <b>Commandes</b>\n"
    "/suivre <i>sujet</i> : je t'envoie TOUTES les news sur ce sujet, sans filtre\n"
    "/retirer <i>sujet</i> ou /retirer <i>numéro</i>\n"
    "/liste : tes suivis actuels\n"
    "/themes : ce que l'outil a appris (quels thèmes font bouger le marché)\n\n"
    "Exemples :\n/suivre Hyperliquid HYPE\n/suivre \"Michael Saylor\"\n/suivre Tether OR USDT\n\n"
    "<i>Réponse sous 5 à 10 min environ (rythme des passages).</i>"
)


def load_watchlist(path: Path) -> list[str]:
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text()) or {}
    return [str(x) for x in data.get("suivis", []) or []]


def save_watchlist(path: Path, items: list[str]) -> None:
    path.write_text(
        "# Tes suivis \"toujours envoyer\" : toutes les news sur ces sujets t'arrivent, sans filtre.\n"
        "# Modifiable ici OU depuis Telegram (/suivre, /retirer, /liste).\n"
        + yaml.safe_dump({"suivis": items}, allow_unicode=True, sort_keys=False)
    )


def _liste(items: list[str]) -> str:
    if not items:
        return "📌 Aucun suivi pour l'instant. Ajoute-en un avec /suivre <i>sujet</i>."
    return "📌 <b>Tes suivis</b>\n" + "\n".join(f"{i}. {esc(t)}" for i, t in enumerate(items, 1))


def process(state: dict, path: Path) -> bool:
    """Lit les nouveaux messages envoyés au bot. Renvoie True si la liste a changé."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return False
    r = requests.get(f"https://api.telegram.org/bot{token}/getUpdates",
                     params={"offset": state.get("tg_offset", 0), "timeout": 0}, timeout=20)
    r.raise_for_status()
    updates = r.json().get("result", [])
    items = load_watchlist(path)
    changed = False
    for u in updates:
        state["tg_offset"] = u["update_id"] + 1
        msg = u.get("message") or {}
        if str(msg.get("chat", {}).get("id")) != chat_id:
            continue  # sécurité : on n'obéit qu'à toi
        text = (msg.get("text") or "").strip()
        if not text.startswith("/"):
            continue
        cmd, _, arg = text.partition(" ")
        cmd = cmd.split("@")[0].lower()
        arg = arg.strip()
        if cmd == "/suivre" and arg:
            if arg.lower() in (t.lower() for t in items):
                telegram.send(f"Déjà suivi : {esc(arg)}")
            else:
                items.append(arg)
                changed = True
                telegram.send(f"✅ Suivi ajouté : <b>{esc(arg)}</b>\n"
                              "Je t'envoie la news la plus récente, puis chaque nouvelle dès qu'elle sort.")
        elif cmd == "/retirer" and arg:
            idx = int(arg) - 1 if arg.isdigit() else next(
                (i for i, t in enumerate(items) if t.lower() == arg.lower()), -1)
            if 0 <= idx < len(items):
                removed = items.pop(idx)
                changed = True
                telegram.send(f"🗑 Suivi retiré : {esc(removed)}")
            else:
                telegram.send(f"Introuvable. {_liste(items)}")
        elif cmd == "/liste":
            telegram.send(_liste(items))
        elif cmd == "/themes":
            telegram.send(learning.report(state))
        else:
            telegram.send(AIDE)
    if changed:
        save_watchlist(path, items)
    return changed
