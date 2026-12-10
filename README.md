# Concours Maroc

Veille automatique des concours de recrutement public au Maroc.

## Fonctionnement

- Le workflow GitHub Actions consulte la liste des concours du portail officiel [emploi-public.ma](https://www.emploi-public.ma/fr/concours-liste).
- Il envoie les nouvelles annonces dont la date limite de dépôt n'est pas dépassée au bot Telegram.
- Il conserve les liens déjà envoyés dans `sent_ids.json` afin d'éviter les doublons.
- Vérification automatique trois fois par jour et lancement manuel possible depuis l'onglet **Actions**.

## Configuration requise

Dans **Settings → Secrets and variables → Actions**, le dépôt doit contenir le secret `TELEGRAM_BOT_TOKEN`.

Le Chat ID Telegram configuré est `9100117606`.

## Limite

La veille repose sur les annonces publiées sur le portail officiel Emploi Public. Elle ne garantit pas la détection d'annonces publiées uniquement sur des sites qui ne figurent pas sur ce portail.
