# Technical overview – plugins in this repo

A map for debugging and adding features. The user-facing docs are the `README.md` files. Stash quirks are in [stash-plugin-lessons-learned.md](stash-plugin-lessons-learned.md).

```
build_site.sh               zips plugins/*/ + writes index.yml (GitHub Pages, .github/workflows/deploy.yml)
plugins/erome-nudostar-importer/
plugins/beta-safe/
docs/
```

---

## 1. Erome & NudoStar Importer (`erome-nudostar-importer`)

**What it does:**
- Browse erome albums, users and searches, plus NudoStar models, inside Stash.
- Select files, review the metadata, download, scan, and apply the metadata.
- A watchlist counts new content.

Python stdlib only, `interface: raw`.

### Flow

```
UI (ui/importer.js, route /erome-nudostar)
  └─ runPluginOperation(mode=...)  ──► main.py handle(mode)       (synchronous, no job queue)
        preview / preview_many / review / enqueue / enqueue_many / queue_* / watch_* / migrate_* / mappings_*
  └─ runPluginTask("Process import queue") ──► importer.process_queue
        download files → metadataScan → queue runPluginTask("Finalize imports")
  └─ "Finalize imports" ──► importer.finalize: match scanned files, set gallery/scene/
        performer/studio/tags/title/date/URL, add marker tag, write history
Tasks page: Check watchlist (count only), Download new watchlist content (optional bulk)
```

### Files

| File | Role |
|---|---|
| `main.py` | entry point. Reads stdin, builds `Stash`, `Store` and `Config`, dispatches on `args.mode` |
| `importer.py` | `Config` (settings, path checks), `preview_url`, `review`, `build_payload`, `process_queue`, `finalize_entry` / `finalize` |
| `watchlist.py` | `check` (counts per entry) and `download` (bulk without review). Batches are sized by `watchlistBatch` |
| `migrate.py` | import of an old scraper `accounts_v2.db` and of Firefox bookmarks (HTML / JSON / places.sqlite) into the watchlist |
| `store.py` | SQLite in `<config>/plugin_data/erome-nudostar-importer`. Tables: `watchlist`, `queue`, `history` (imported keys), `mappings` (tag/performer decisions) |
| `stash_api.py` | GraphQL client: session cookie from `server_connection`, settings, find/create entities |
| `sites/base.py` | HTTP client (delay, retries) and `SiteError` |
| `sites/erome.py`, `sites/nudostar.py` | HTML parsers. **These break first when a site changes its markup** |
| `plog.py` | Stash log and progress protocol on stderr |
| `ui/importer.js`, `ui/importer.css` | plain-JS UI in the look of stash-ppics: card grid, spotlight viewer (`openSpotlight`, modes `select` / `classify`), selection drawer, 4-step review wizard, progress cards |

### Per-file metadata (0.3.0)

- The review wizard's step "Pro Datei" (and the spotlight in `classify` mode) lets the user untick performers/tags per file.
- `enqueue` sends `exclude = {item_key: {"performers": [names], "tags": [names]}}`; `build_payload` keeps it (`clean_exclude`, only selected items).
- `finalize_entry` resolves every name to a Stash id once and gives each image/scene "all minus its exclusions" (`file_ids`). The gallery always gets everything; studio and the marker tag are never excluded.

### Several erome albums at once (0.4.0)

- In an erome listing (user, search, explore) the ✓ on a card marks the album; the selection (`S.albumSel`, `S.albumOrder`) survives paging within the same listing. "Weiter: Dateien auswählen" calls `preview_many` (`importer.preview_albums`): it loads every album, tags each item with `album_id` / `album_title` and returns `type: "multi"` with one draft per album plus `failed` for albums that could not be loaded.
- The gallery grid shows one group head per album (Alle / Nur neue / Keine). The review merges the drafts (`multiDraft`): entities remember their source albums, and files of other albums start excluded for album-specific tags/performers (shown as "aus n von m Alben").
- With more than one uploader the studio becomes `{per_album: true}` ("Uploader je Album"): `main._enqueue_entry` resolves it per album to the uploader's studio. `remember_mappings` skips it.
- Submit uses `enqueue_many`: one queue entry (= one gallery) per album, each with only the entities that apply to its files (`multiPayload`), and one "Process import queue" task for all of them.

### Entity picker (0.4.0)

- Every place to add or map a performer, studio or tag is an `entityPicker`: empty focus shows "Zuletzt verwendet" (localStorage `ennu-recent-<kind>`) and "Häufig in Stash" (top by scene + image count); typing searches names and aliases, ranks exact > prefix > usage, and offers "„x“ neu anlegen". Keys: ↑ ↓ Enter Esc.
- The picker queries Stash's `/graphql` directly from the browser (`findEntities`), not through a plugin operation: that would start Python for each keystroke.

### Download progress (0.3.0)

- `HttpClient.download(progress=cb)` reports bytes per 256 KB chunk. `importer._Progress` writes JSON into `queue.progress` (column added by `Store` on start) every ~1.5 s and logs 25 % steps for files ≥ 20 MB.
- The UI polls `queue_list` every 2.5 s while something is active and shows file, MB, speed, ETA and the step (waiting → download → scan & metadata → done).
- In the browser, erome/NudoStar thumbnails and full-size images load with `referrerpolicy="no-referrer"`. erome **videos return 403 without erome's own Referer**, so the spotlight only shows the poster plus a link.

### Debugging

- Errors show up in the Stash log (*Settings → Logs*, prefix `[Plugin / Erome & NudoStar Importer]`) and in the plugin's *Queue* tab.
- Parser test inside the plugin folder: `python3 -c "from sites import base, erome; print(erome.fetch_album(base.HttpClient(), 'ID'))"`
- Remember the job order: a task must not wait for a scan it queued.

---

## 2. Beta Safe (`beta-safe`)

**What it does:** censors pictures with NudeNet while the `beta_safe=1` cookie is set. Originals are never touched.

It has two parts:

| Part | Runs as | Code |
|---|---|---|
| Stash plugin | inside Stash (UI) plus short task processes | `beta-safe.yml`, `task.py`, `ui/` |
| Helper | systemd `beta-safe.service` as the Stash user, port 9998 | `helper/run.sh`, `helper/beta_safe_helper/` |

### Request flow

```
Browser ─► helper :9998 (server.py dispatch)
   /beta-safe-api/*                       → REST for the UI / task.py (auth checked against Stash)
   websocket                              → proxy_ws → Stash
   media route AND cookie beta_safe=1     → Server.media()  (after stash.authorized())
        image thumbnail / image / preview, scene screenshot, performer, gallery cover, group
              → engine.censored(kind, id, full) → cached JPEG or fresh render; placeholder on timeout
        sprites, marker screenshots, gallery previews → obscured (whole picture pixelated + blurred)
        scene/marker previews → 204;  scene streams → 403 unless id in cookie beta_safe_reveal
   everything else                        → proxy() streaming pass-through (Host kept; media
                                             responses get Cache-Control: private, no-cache)
```

**The original is never returned in Beta Safe mode.** If detection takes longer than 8 s, an obscured placeholder is served instead.

### Detection pipeline (`engine.py`)

- **Media kinds and their source pictures** (`stash.SOURCES`):

  | Kind | Source picture |
  |---|---|
  | `image` | thumbnail |
  | `scene` | screenshot |
  | `performer` | image |
  | `gallery` | cover |
  | `group_front`, `group_back` | front / back image |

- **`_poll_loop`:**
  - Runs every `poll_minutes`. It calls `sync_changed()`, which uses GraphQL `find*` with `updated_at > watermark` (stored as `meta.wm_<group>`).
  - The results go through `db.bulk_seen`: new or changed items become `pending`.
- **`_detect_loop`:**
  - Takes pending rows, newest first, with `workers` items in flight at a time.
  - `detect_item()` fetches the source and hashes it (`source_sha`). Detection is skipped if the sha and the model are unchanged.
  - Otherwise `worker.detect` runs in the `ProcessPoolExecutor` (nice 19), and the result is stored in `media.dets` as normalised boxes with score ≥ 0.2.
  - When Stash can't be reached, items stay pending. Real errors set `status='error'`, and errors are retried on every helper start.
- **Inline detection:**
  - When a browser asks for an item without detections, it is detected right away.
  - Background work holds at most `workers` pool slots, so an inline request waits for one job at most.
- **Render cache path:** `cache/<kind>/<thumb|full>/<id//1000>/<id>_<presetHash>_<detKey>.jpg`, where `detKey = sha1(source_sha|model)`.
  - Editing a preset changes its hash. The old files are deleted, and the cleanup job removes the files of unknown hashes and trims to `cache_max_gb`.
- **`detector.py`:** NudeNet v3 YOLOv8 export.
  - Preprocessing: pad to a square at the bottom/right, resize to 320 (640 for the 640m model), RGB/255, CHW.
  - Postprocessing: output `(1, 22, N)`, per-row max class score, class-agnostic NMS at IoU 0.45.
  - Labels are in `presets.LABELS`, in class-index order.
- **`render.py`:**
  - Every effect is relative to its box (blur radius, pixelate block count), so thumbnail and full image look the same.
  - The ellipse mask is feathered.
  - When no rule matches, the preset's `fallback` applies: `none`, `light` or `full`.

### Storage (`/var/lib/beta-safe/`)

```
venv/            (+ .req-sha: run.sh re-installs requirements when requirements.txt changes)
models/320n.onnx (from the PyPI wheel; 640m only by hand)
beta-safe.db     media(kind,id,status,priority,stash_updated,source_sha,model,width,height,dets,...),
                 presets(id,data,hash), settings(key,value JSON), meta(watermarks)
cache/
```

- The bootstrap configuration comes from environment variables set in the systemd unit: `BETA_SAFE_DATA`, `BETA_SAFE_PORT` and `BETA_SAFE_STASH_CONFIG`.
- The Stash URL and API key are read from Stash's `config.yml` (`config.py`).
- Runtime settings live in the DB. Their defaults and the default presets are in `presets.py`.

### Lifecycle

- `setup.sh` (root, once):
  - installs `python3-venv`,
  - creates the venv and the data directory owned by the Stash user,
  - gets the model with `run.sh --prepare`,
  - writes `/etc/systemd/system/beta-safe.service` with `PartOf` and `WantedBy` set to `stash.service`,
  - enables and starts the service.

  `--uninstall` and `--purge` remove it again.
- `server._watch_update` checks the version in `beta-safe.yml` every 20 s. When it changes, the helper sends itself SIGTERM, and systemd restarts it with the new code. That is how plugin updates take effect.
- `task.py` (Tasks page) POSTs `/beta-safe-api/jobs/<mode>` with the task's session cookie. It then follows `status.jobs[mode]` and reports the progress to Stash.

### UI (`ui/beta-safe.js`)

- **Navbar** (`MainNavBar.UtilityItems`): the toggle sets the cookie and reloads; ⚙ opens `/beta-safe`.
- **Settings page:** cards for status (`/status`), presets (editor plus `POST /preview` for unsaved settings) and settings. Built with a small DOM helper `h()`. Note that `append(el, child)` takes **one** child or an array.
- **`ScenePlayer` gate** (`patch.instead`): shows the censored cover until "Reveal". The original player is rendered as its own component (see lessons learned).
- **Body classes:**
  - `bs-on` hides hover videos with CSS.
  - `bs-nohelper` applies a blur safety net when the page doesn't come from the helper (no `/beta-safe-api/status`).

### Debugging

| Symptom | Look at |
|---|---|
| port 9998 unreachable | `systemctl status beta-safe`, `journalctl -u beta-safe -n 100` |
| everything pixelated / placeholders | model problem (status card), Stash API key missing (*no API key* warning), detection queue busy |
| item looks wrong | `sqlite3 /var/lib/beta-safe/beta-safe.db "select * from media where kind='image' and id=123"`, then try presets with the preview box on the Beta Safe page |
| login loops / 401 | `stash.authorized` (session cookie `session`), `login_disabled` |
| stale picture after edit | cache key = preset hash + source sha. Run *Clean up cache*, or delete `/var/lib/beta-safe/cache/<kind>` |

Running the helper by hand: `BETA_SAFE_DATA=/var/lib/beta-safe BETA_SAFE_STASH_CONFIG=~/.stash/config.yml sh helper/run.sh`. Stop the service first, because the port is taken otherwise.

### Not built yet (from the original spec)

- per-image full-resolution variants with a variant picker and "pin" in the image viewer
- multi-select "Censor selected" with a preset or ad-hoc settings
- sticker overlays
- tiled or full-resolution re-detect, and running 640m on the first full-size open
- tag- or performer-based rule overrides

The original specs are in `C:\Users\bruec\Homelabbing\stash\Beta Safe Plugin\`, which is not in this repo.
