# Market Alerts — guide d'installation

Un bot Telegram qui t'envoie sur ton téléphone :

| Type | Quand | Exemple |
|---|---|---|
| **Agenda macro** | La veille à 20 h, puis ~30 min avant la publication | 🚨 Dans 30 min (14:30) — 🔴 CPI m/m, consensus 0,3 %, précédent 0,2 % |
| **Flux ETF BTC/ETH** | Dès que Farside publie la séance | 🟢 ETF BTC : +812 M$ · un jour normal ≈ ±150 M$ → ×5,4 · plus forte entrée depuis le 12/03 |
| **News filtrées** | En continu (toutes les 5 min) | 🚨 CRITIQUE · un exchange suspend les retraits après un hack |
| **Vieux BTC** | Dès qu'un seuil est franchi (lecture de chaque bloc) | 🚨 Réveil de vieux BTC — ère Satoshi : 400 BTC sur 6 h, 8 récompenses de 50 BTC, schéma identique → probablement un seul acteur |
| **Briefing** | Chaque matin à 8 h + dimanche 19 h (semaine à venir) | Agenda du jour + derniers flux ETF |

- 🔴 = **critique** : ça sonne toujours, même la nuit.
- Entre minuit et 7 h, le reste arrive **sans son**.
- Tout se règle dans **`config.yaml`** : tes sujets, tes seuils, tes horaires.

Ça tourne gratuitement sur GitHub, même quand ton ordi est éteint. Compte **~20 minutes** pour l'installation, une seule fois.

---

## Étape 1 — Créer ton bot Telegram (3 min)

1. Dans Telegram, cherche **@BotFather** (badge bleu officiel) et ouvre la conversation.
2. Envoie `/newbot`.
3. Donne-lui un nom (ex. `Alpha Alerts`), puis un identifiant qui finit par `bot` (ex. `enzo_alpha_alerts_bot`).
4. BotFather te répond avec un **token** du type `7412345678:AAH...`. **Copie-le dans une note**, c'est ta clé privée : ne la partage avec personne.
5. Clique sur le lien de ton bot (`t.me/...`) et appuie sur **Démarrer**, puis envoie-lui `salut`.

## Étape 2 — Récupérer ton identifiant de conversation (2 min)

1. Dans ton navigateur, ouvre cette adresse en remplaçant `TON_TOKEN` par ton token :
   `https://api.telegram.org/botTON_TOKEN/getUpdates`
2. Sur la page, cherche `"chat":{"id":` suivi d'un nombre (ex. `"id":512345678`).
3. **Copie ce nombre** : c'est ton `TELEGRAM_CHAT_ID`.

> La page affiche `"result":[]` ? Renvoie un message à ton bot dans Telegram, puis recharge la page.

## Étape 3 — Créer le dépôt GitHub (5 min)

1. Crée un compte sur [github.com](https://github.com) si tu n'en as pas.
2. En haut à droite : **+** → **New repository**.
3. Nom : `market-alerts`. Choisis **Public** (voir l'encadré ci-dessous), puis **Create repository**.
4. Sur la page du dépôt, clique sur **uploading an existing file**.
5. Décompresse le zip, ouvre le dossier `market-alerts`, sélectionne tout (**Cmd + A**) **sauf `workflow-a-copier.txt`** et glisse dans la page. Clique sur **Commit changes**.
6. Onglet **Actions** → **set up a workflow yourself**. Remplace le nom proposé par `alerts.yml`, efface le texte d'exemple, colle tout le contenu de `workflow-a-copier.txt`, puis **Commit changes**.

> **Pourquoi Public ?** Un dépôt public a des minutes GitHub illimitées. En privé, tu as 2 000 min/mois gratuites, alors qu'un passage toutes les 5 min en consomme environ 4 300. Rien de sensible n'est visible : ton token et ta clé sont stockés dans des **secrets chiffrés** (étape 4). Seuls le code et ta config (tes sujets suivis) sont visibles.

## Étape 4 — Ranger tes clés dans les secrets (3 min)

Dans ton dépôt : **Settings** → **Secrets and variables** → **Actions** → **New repository secret**. Crée :

| Nom (exactement) | Valeur |
|---|---|
| `TELEGRAM_BOT_TOKEN` | le token de l'étape 1 |
| `TELEGRAM_CHAT_ID` | le nombre de l'étape 2 |
| `ANTHROPIC_API_KEY` | *(optionnel mais conseillé, voir plus bas)* |

## Étape 5 — Tester (2 min)

1. Onglet **Actions** de ton dépôt. Si GitHub demande d'activer les workflows, accepte.
2. À gauche, clique sur **Market Alerts** → **Run workflow** → choisis `test` → **Run workflow**.
3. Dans la minute, tu reçois **« ✅ Market Alerts est bien branché »** avec l'agenda du jour.

C'est fini : l'outil tourne maintenant tout seul toutes les 5 minutes.

> Au tout premier passage normal, l'outil **mémorise** les news déjà parues sans te les envoyer (sinon tu recevrais une avalanche). Les alertes de news commencent au passage suivant.

---

## Le tri des news par IA (fortement conseillé)

Sans clé, les news sont triées par **mots-clés**, ce qui laisse passer du bruit. Avec une clé API Anthropic, chaque titre est noté de 1 à 10 **selon ton profil de trader** (décrit dans `config.yaml`), résumé en français, avec une ligne « pourquoi ça compte ». Les doublons (la même info reprise par 5 médias) sont écartés.

1. Va sur [console.anthropic.com](https://console.anthropic.com), crée un compte et ajoute quelques euros de crédit.
2. **Settings → Limits** : fixe une limite de dépense mensuelle (ex. 10 €) pour être tranquille.
3. **API Keys → Create Key**, copie la clé et ajoute-la en secret `ANTHROPIC_API_KEY` (étape 4).

Le modèle utilisé est le plus économique (Haiku). Le coût dépend du volume de news ; surveille-le la première semaine dans la console.

---

## Comment les news sont triées

1. **L'IA note chaque titre de 1 à 10** avec un barème strict : 10 = choc systémique (quelques fois par an), 9 = fait qui change le scénario de la semaine (~1 par semaine), 8 = utile aujourd'hui. Une histoire qui dure (ex. Ormuz) ne dépasse pas 5, sauf fait nouveau majeur.
2. **L'outil apprend de la réaction du marché.** Chaque news envoyée reçoit un thème. L'outil compare le mouvement du BTC dans les 4 h qui suivent à son mouvement habituel sur 4 h. Un thème qui revient sans faire bouger le marché perd 1 à 2 points ; un thème souvent suivi de forts mouvements en gagne 1. Un thème répété 3 fois en 3 jours perd aussi des points (lassitude).
3. **Quotas** : 8 news par jour au maximum, et 2 par thème. Les news **critiques** passent toujours.
4. Si l'IA ne répond plus (crédit épuisé, par exemple), tu reçois un ⚠️ et seules les news critiques passent en attendant.

Commande Telegram **/themes** : ce que l'outil a appris (pour chaque thème, le mouvement du BTC après les news par rapport à la normale).

---

## Réveil de vieux BTC

À chaque passage, l'outil lit les nouveaux blocs Bitcoin et repère les coins qui dormaient depuis :
- **l'ère Satoshi (2009-2011)** : alerte 🚨 **avec son** au-delà de **200 BTC en 6 h** ;
- **l'ère OG (2012-2016)** : alerte 🟠 au-delà de **1 000 BTC en 6 h**.

L'alerte indique s'il s'agit probablement d'**un seul acteur** (récompenses de minage de 50 BTC, transactions de forme identique). Une nouvelle alerte n'est envoyée que 6 h plus tard, ou plus tôt si le volume double. Le briefing du matin donne aussi le total des 24 dernières heures.

- **Testé sur la vague du 3-5 décembre 2026** : le seuil Satoshi aurait sonné le 3/12 à 06:50 (heure de Paris), environ 2 jours avant le krach du 5/12.
- **Seuils provisoires** : à recalibrer après quelques semaines (section `oldcoins` de `config.yaml`).
- **Limites** : des coins qui bougent ne sont pas forcément vendus (migration de sécurité, réorganisation interne). Le suivi des destinations (exchange, desk OTC) n'est pas encore fait. Le volet OG est un minimum : une partie des coins 2013-2016 n'est pas repérable par ce filtre rapide.
- **Sources** : mempool.space, avec Blockstream en secours, sans clé ni coût.

---

## Suivre un sujet sans filtre, depuis ton téléphone

Pour certains sujets, tu veux **toutes** les news, même mineures. Envoie à ton bot :

| Commande | Effet |
|---|---|
| `/suivre Hyperliquid` | toutes les nouvelles news sur Hyperliquid t'arrivent, sans note ni filtre (📌) |
| `/suivre Tether OR USDT` | `OR` pour plusieurs mots ; `"Michael Saylor"` entre guillemets pour l'expression exacte |
| `/liste` | tes suivis numérotés |
| `/retirer 2` ou `/retirer Hyperliquid` | arrête le suivi |
| `/aide` | rappel des commandes |

- Le bot répond au passage suivant, donc **sous 5 à 10 min environ**.
- Quand tu ajoutes un suivi, il t'envoie la news la plus récente, puis chaque nouvelle dès qu'elle sort.
- Les doublons (même info dans plusieurs médias) sont écartés, avec 3 news max par suivi et par passage.
- Il n'obéit qu'à **ton** compte Telegram.
- Tes suivis sont enregistrés dans `watchlist.yaml` sur GitHub ; tu peux aussi les modifier là.

---

## Personnaliser (fichier `config.yaml`)

Pour modifier : ouvre `config.yaml` sur GitHub → icône crayon ✏️ → modifie → **Commit changes**. C'est pris en compte au passage suivant.

- **Suivre un nouveau sujet** : ajoute une ligne dans `my_topics` (ex. `- "Solana ETF"`).
- **Plus d'events macro** : `impacts: [High, Medium]` ou `countries: [USD, EUR]`.
- **Moins de news** : monte `min_score` à 9. **Plus de news** : descends à 7.
- **Seuils ETF** : `alert_threshold_musd`, `alert_zscore`, `alert_streak_days`.
- **Couper un module** : `enabled: false`.

---

## Limites à connaître

- **Horaires approximatifs.** GitHub lance les tâches toutes les 5 min, mais avec parfois 5 à 15 min de retard aux heures chargées. Le rappel « 30 min avant » peut donc arriver entre ~15 et ~45 min avant. Pour de la précision à la seconde (alertes de prix, liquidations), il faudra un petit serveur : c'est prévu pour la V2.
- **Résultats publiés** : après chaque chiffre suivi (CPI, PCE, NFP, chômage, PIB, Fed…), l'outil cherche la valeur publiée dans les dépêches (Google News) pendant 2 h, et te l'envoie comparée au consensus et au chiffre précédent, avec une lecture pour BTC. Une valeur aberrante est rejetée. Délai habituel : 5 à 20 min après la publication.
- **Farside** peut parfois bloquer les accès automatiques. Si une source ne répond plus pendant 3 h, tu reçois un message ⚠️ (une fois par jour max), puis ✅ quand elle revient.
- Si tu ne touches pas au dépôt pendant longtemps, l'outil fait lui-même un petit commit tous les 30 jours pour que GitHub ne le mette pas en pause.

## En cas de souci

- **Rien ne marche** : onglet **Actions** → clique sur le dernier passage (croix rouge ❌) → lis l'étape en rouge. Copie-colle l'erreur à Claude.
- **Le test n'arrive pas** : vérifie les noms exacts des secrets et que tu as bien envoyé un message à ton bot.
- **Trop de messages** : monte `min_score`, retire des sujets dans `my_topics`.
