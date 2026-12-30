# Admin pages

`/admin/` has a button for every admin page: [card ideas](card-ideas.md#moderation), the [card
database](card-database.md), [news](news.md) and [statistics](analytics.md). Each environment has its own; staging's pages say "TESZT OLDAL" at the top.

## Login

The password is `EEK_ADMIN_STATS_KEY` from the environment's env file (`/etc/eek/prod.env`,
`/etc/eek/staging.env`). The browser stays logged in for 30 days, and from then on its front page shows an
"Admin" button. Other visitors don't get the button; the pages check the login either way.

How it works ([admin_auth.py](../../server/admin_auth.py)):

- The cookie holds an expiry time signed with the key. The server stores no sessions. Changing the key logs
  every browser out; "Kilépés" only logs out the browser it's pressed in.
- The cookie is `HttpOnly`, `Secure` behind HTTPS, limited to `/admin` and to its own host, so production's login
  is never sent to staging.
- Ten wrong passwords from an IP address lock it out for 15 minutes (counted in memory only).
- A change is refused when another website sent it.
- The pages show text that players wrote. They never insert it as HTML, and their Content-Security-Policy lets
  only their own script run (none at all on the statistics page).

## Adding a page

A router with `prefix="/admin"` and `dependencies=[Depends(require_admin)]`, a file in `server/pages/` rendered by
`admin_pages.render()`, an entry in `admin_pages._MENU` and a button in `admin_home.html`. Everything the page calls
goes under `/admin/api/`: on staging the rest of the site has a second password. `tests/test_admin_login.py` fails
until the new routes are in its lists.
