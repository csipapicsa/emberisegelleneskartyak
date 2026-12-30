# News

The "Hírek" section of the front page. `GET /api/news` returns the items, newest first:

```json
[{"id": 31, "date": "2026-12-02-19", "message": "Új kiadás: Szarlista. 80 csak fekete kártya."}]
```

`date` is year-month-day-hour in Hungarian time. `message` is plain text of up to 1000 characters; line breaks
are kept.

## Editing

At `/admin/news`, on the environment the news belongs to. The login is the one of `/admin/stats`. Changes are live
at once, without a release or a restart. A deleted item is gone from the site; the daily backups keep it for 30
days.

| Request | What it does |
|---|---|
| `POST /admin/api/news` | adds an item (`date`, `message`) |
| `PUT /admin/api/news/{id}` | replaces an item's date and text |
| `DELETE /admin/api/news/{id}` | deletes an item |

## Storage

Table `news` in `messages.db`. When the app starts on a database without the table, it creates it and fills it from
[server/news_seed.json](../../server/news_seed.json). That happens once: editing the file later changes nothing on
a running site.
