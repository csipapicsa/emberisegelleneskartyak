# Database backups

## What is backed up

`scripts/backup_databases.py` backs up every `.db` file in the data folder and in `database/`: the runtime
databases (`analytics.db`, `chat.db`, `messages.db`, `gameplay.db`), the uploaded card database
`database/card_master.db` (saved as `database__card_master--<timestamp>.db`) and the dealt-card counts. It uses
SQLite's online backup API, so the copies are consistent while the site is running.

## Where, and for how long

| Data | Backups | Time |
|---|---|---|
| `/srv/eek/prod` (the game) | `/srv/eek/backups/prod` | 03:05 |
| `/srv/eek/mlflow` (MLflow's databases, not its artifacts) | `/srv/eek/backups/mlflow` | 03:15 |

- File name: `<database>--<UTC timestamp>.db`, readable by the `eek` user only.
- Retention: 30 days. The next daily run deletes older backups.
- A run missed while the server was off is made up at the next boot.

## How it runs

Each backup is a container that starts, copies and exits: `eek-backup-prod` and `eek-backup-mlflow`
([deploy/containers/](../../deploy/containers/)), started by the `eek` user's timers
([deploy/systemd/user/](../../deploy/systemd/user/)). They use the image production runs, which already
contains `scripts/backup_databases.py`: there is no separate backup image to build and update, and the script
always matches the released version. The data is mounted read-only and the containers have no network.

**Never add `:Z` or `:z` to their volumes.** It relabels the data for the backup container and locks the
running one out of its own databases, as on 2026-12-06.

## Install

As root. The new backups run once before the old host timers are switched off:

```bash
cd /opt/emberisegellenes_kartyak
install -m 644 deploy/containers/eek-backup-{prod,mlflow}.container /etc/containers/systemd/users/$(id -u eek)/
install -m 644 deploy/systemd/user/eek-backup-{prod,mlflow}.timer /etc/systemd/user/
systemctl --user -M eek@ daemon-reload
systemctl --user -M eek@ start eek-backup-prod.service eek-backup-mlflow.service \
  && systemctl --user -M eek@ enable --now eek-backup-prod.timer eek-backup-mlflow.timer \
  && systemctl disable --now eek-prod-db-backup.timer eek-mlflow-backup.timer
ls -lt /srv/eek/backups/prod | head -8
```

Check: `systemctl --user -M eek@ list-timers`. A backup by hand:
`systemctl --user -M eek@ start eek-backup-prod.service`.

## Restoring

Stop the service, set the current database aside, and replace only the affected `.db` file with the chosen
backup; then start the service again. Always take a fresh backup of the current state first.

These local backups don't protect against losing the server or the account. If that risk matters, add a
separate, encrypted, off-server copy.
