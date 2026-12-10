# usntracker

A small web app that counts Ubuntu security notices published per month. It
shows the last 24 full months plus the month in progress as a bar chart, with
summary figures and a table.

The counts come from the public list at
[ubuntu.com/security/notices](https://ubuntu.com/security/notices). A notice is
one USN (Ubuntu Security Notice) or LSN (kernel Livepatch Security Notice),
counted by its published date in UTC. Follow-up notices such as `USN-1234-2`
count separately.

## How it stays current

- **Daily.** A full sync runs once a day at `USN_DAILY_AT` (UTC). It re-reads the
  whole 24-month window.
- **On demand.** The "Refresh now" button, or `POST /api/refresh`, reads only the
  newest pages. Refreshes are limited to one every `USN_REFRESH_COOLDOWN`
  seconds for all visitors together, because each one queries ubuntu.com.
- **First start.** With an empty database the app runs a full sync straight
  away. This takes several minutes, and the page says the counts are incomplete
  until it finishes.

ubuntu.com serves the list 20 notices at a time from a cache, and can hand out
a stale page while it refreshes that page in the background. Pages of different
ages disagree about offsets, so a single read through the list can skip
notices. Every sync therefore reads twice: the first read triggers the
refreshes and the second picks up the result. The app also never deletes a
notice it has seen, so later syncs fill any remaining gap. A month's count can
therefore rise slightly on a later sync, and a refresh can lag a new notice by
a few minutes.

## Run it

```sh
docker compose up -d
```

Then open <http://127.0.0.1:8000/>. To build the image locally instead of
pulling it, swap `image:` for `build: .` in `compose.yaml`.

The app serves plain HTTP and has no login. Put it behind a reverse proxy for
TLS. The database lives in the `/data` volume.

Without Docker (Python 3.11 or newer, no dependencies):

```sh
USN_DB=./usntracker.db USN_LISTEN=127.0.0.1:8000 python -m usntracker
```

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `USN_DB` | `/data/usntracker.db` | SQLite database path |
| `USN_LISTEN` | `0.0.0.0:8000` | Address and port to listen on |
| `USN_DAILY_AT` | `06:30` | Time of the daily full sync, `HH:MM` in UTC |
| `USN_REFRESH_COOLDOWN` | `600` | Minimum seconds between manual refreshes |

## HTTP API

| Method and path | Returns |
|---|---|
| `GET /` | The page |
| `GET /api/data` | Monthly counts, summary figures and sync status as JSON |
| `GET /api/status` | Sync status only |
| `POST /api/refresh` | Starts a refresh. Needs the header `X-Requested-With: usntracker`. `202` started, `409` a sync is already running, `429` in cooldown (with `Retry-After`) |
| `GET /healthz` | `200 ok` |

```sh
curl -X POST -H 'X-Requested-With: usntracker' http://127.0.0.1:8000/api/refresh
```

## Tests

```sh
python -m unittest -v
```
