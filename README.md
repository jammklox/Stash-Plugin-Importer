# Erome & NudoStar Importer for Stash

Browse **erome.com** albums and **nudostar.tv** models inside [Stash](https://stashapp.cc/), pick the images/videos you want, review the metadata and import everything into your library – with gallery, performers, studio and tags. A **watchlist** fetches new content automatically, and an importer takes over an old NudoStar scraper database and Firefox bookmarks.

Tested with Stash v0.32.0. Needs only Python 3 (standard library, no `pip install`).

## Installation

1. Stash → **Settings → Plugins → Available Plugins → Add Source**
   - Name: `Erome & NudoStar`
   - Source URL: `https://jammklox.github.io/Stash-Plugin-Importer/main/index.yml`
2. Reload, install **Erome & NudoStar Importer**.
3. Settings → Plugins → *Erome & NudoStar Importer*:
   - **Download folder (images)** – absolute path inside a Stash library that scans images, e.g. `/mnt/medien/Bilder/Importer`
   - **Download folder (videos)** – absolute path inside a library that scans videos (empty = image folder)
4. Open **Erome / NudoStar** in the top navigation (or go to `/erome-nudostar`).

If Stash cannot run the plugin, set *Settings → System → Python executable path* to `/usr/bin/python3`.

## What gets imported

| Source | Stash |
|---|---|
| erome album title | gallery / scene title |
| erome hashtags | tags (review: use existing, create, map to another tag, ignore – decisions can be remembered) |
| erome uploader | studio (default), performer or nothing – setting + per album in the review |
| erome upload date | date |
| erome images | images in a gallery `erome/<user>/<album id> <title>/` |
| erome videos | scenes in `<video folder>/erome/<user>/…`, linked to the album gallery |
| NudoStar model name / aliases | performer incl. aliases |
| NudoStar images | gallery `nudostar/<model>/`, files `slug_0001.jpg` (same naming as the classic scraper) |
| every import | marker tag `Erome/NudoStar Import` (configurable) and the source URL on gallery, images and scenes |

NudoStar has no tags or categories, so only performer data is available there.

Missing performers, studios and tags are never created silently in the manual flow – you confirm them in the review.

## Workflow

1. **Browse & import** – paste an erome album / user / search URL, a NudoStar model URL or just a model name. Select files (already imported ones are marked), click *Review metadata*, adjust, *Import*.
2. The import runs as Stash task: **Process import queue** (download) → Stash scan → **Finalize imports** (metadata). Progress: Stash job list and the *Queue* tab.
3. **Watchlist** – NudoStar models (new images since the last stored number) and erome users (new albums). Run *Update watchlist* from the tab or schedule the plugin task *Update watchlist* in Stash. Each run checks the least recently checked entries first (setting *Watchlist entries per run*, default 500).

## Migration (old scraper / bookmarks)

Tab *Migration & settings* accepts:

- `accounts_v2.db` / `accounts.db` of the classic NudoStar scraper (`accounts(acc, folder, num, newnum)`): every account goes to the watchlist, keeping the folder name.
  By default (*download everything from #1*) all images are fetched again from the first one; the stored `num` and bookmark numbers are ignored. Turn the option off to continue after the stored `num` instead.
- Firefox bookmarks: *Bookmarks → Manage bookmarks → Import and Backup → Export bookmarks to HTML* (or *Backup* as JSON), or `places.sqlite` copied while Firefox is closed. NudoStar model links → watchlist, erome user links → watchlist, erome album links → import queue.

Option *only future content* sets the starting point on the first watchlist run instead of downloading everything.

Tip: copy existing NudoStar folders to `<image folder>/nudostar/<folder>/` before the first run – existing files are not downloaded again.

## Settings

| Setting | Default | |
|---|---|---|
| Download folder (images) | – | required |
| Download folder (videos) | image folder | must be in a library that scans videos |
| Skip erome videos | off | |
| erome uploader becomes | `studio` | `studio`, `performer`, `none` |
| Import marker tag | `Erome/NudoStar Import` | `none` disables it |
| Auto-create unknown tags | off | only for watchlist / bulk imports without review |
| Delay between requests (ms) | 300 | |
| Watchlist entries per run | 500 | `-1` = all |
| Data folder | `<stash config>/plugin_data/erome-nudostar-importer` | watchlist, queue, history, mappings (SQLite) |

## Development

```
plugins/erome-nudostar-importer/
  main.py          entry point (raw interface, mode dispatch)
  importer.py      review, queue, download, scan, finalize
  watchlist.py     watchlist runs
  migrate.py       accounts DB / bookmarks import
  store.py         SQLite store
  stash_api.py     GraphQL client
  sites/           erome.py, nudostar.py, base.py (HTTP)
  ui/              importer.js, importer.css
```

Quick parser test: `python3 -c "from sites import base, erome; print(erome.fetch_album(base.HttpClient(), 'ALBUMID'))"` inside the plugin folder.

`build_site.sh` builds the plugin source (`index.yml` + zip); the GitHub Action publishes it to GitHub Pages on every push to `main`.

Site markup can change at any time – parsers live in `sites/` and are easy to adjust.
