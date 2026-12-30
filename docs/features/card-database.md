# Card database

`database/card_master.db` holds the official cards, their translations and the packs. It's built and edited offline;
the app only reads it. A new version is uploaded whole at `/admin/cards` (login: [admin.md](admin.md)). Upload the
same file to staging first, then to production; the page shows a short fingerprint, so it's easy to see that both
have the same one.

## Publishing a version

1. **Upload.** The page sends the file in 512 KB pieces, because nginx refuses bodies over 1 MB.
2. **Check.** The file is refused, and deleted, if the game couldn't use it: not SQLite, damaged, in WAL mode
   (changes could be missing), without the tables and views the game reads, without a complete pack, or with a card
   that has no text or a wrong `pick`.
3. **Compare.** The page lists what changes for players: packs that appear, change or disappear, and new, changed
   and removed cards.
4. **Publish.** One atomic rename. New games use the new cards; running games keep theirs. No restart.

The last five replaced versions stay in `database/versions/`. "Visszaállítás" takes the same path: the old version
is checked and compared first, and goes live only with "Közzététel".

| Request | What it does |
|---|---|
| `GET /admin/api/cards` | the live version and the replaced ones |
| `PUT /admin/api/cards/upload?offset=N` | adds a piece; offset 0 starts a new upload |
| `POST /admin/api/cards/check` | checks the upload and returns what changes |
| `POST /admin/api/cards/versions/{name}/check` | the same for a replaced version |
| `POST /admin/api/cards/publish` | publishes the checked file; `sha256` ties it to the summary that was shown |

## Copying the file by hand

Only if the page can't be used. The app runs as `eek` in a container, and a file owned by anyone else took production
down on 2026-12-06. As root:

```bash
install -o eek -g eek -m 644 card_master.db /srv/eek/prod/database/card_master.db.new
mv /srv/eek/prod/database/card_master.db.new /srv/eek/prod/database/card_master.db
```
