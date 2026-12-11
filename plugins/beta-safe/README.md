# Beta Safe for Stash

Censors pictures in Stash with [NudeNet](https://github.com/notAI-tech/NudeNet). A **Beta Safe ON/OFF** switch in the navbar toggles it. Originals are never modified.

Covered while Beta Safe is on:

| | |
|---|---|
| image thumbnails, full images, lightbox, wall view | censored by the active preset |
| scene covers | censored by the active preset |
| performer images, gallery covers, group covers (and the page backgrounds made from them) | censored (each can be switched off) |
| scene hover previews, scrubber sprites, marker previews | hidden / blurred (can be allowed) |
| scene videos | hidden behind a *Reveal video* button |

## How it works

```
Browser ──► Beta Safe helper (:9998) ──► Stash (:9999)
             │ Beta Safe ON + picture URL → censored copy (never the original)
             └ everything else            → passed through unchanged
```

The **helper** is a small Python service next to Stash (systemd, no Docker). It:
- runs NudeNet once per picture and stores the boxes,
- renders censored versions on demand (a few ms per thumbnail) and caches them,
- sits in front of Stash as a transparent proxy.

Because every picture URL goes through the helper, all of Stash's pages are covered without patching them one by one. If a picture has not been analysed yet, it is analysed on the spot. If that takes too long, a pixelated placeholder is shown instead. **The original is never sent while Beta Safe is on.**

## Installation

1. Install the plugin: Stash → *Settings → Plugins → Available Plugins* → source `https://jammklox.github.io/Stash-Plugin-Importer/main/index.yml` → **Beta Safe**.
2. Install the helper **once** on the Stash server:
   ```
   sudo bash ~/.stash/plugins/beta-safe/setup.sh
   ```
   The setup script does the following:
   - installs `python3-venv` if it is missing
   - creates `/var/lib/beta-safe`, which holds the venv, the model, the database and the cache
   - downloads the NudeNet model
   - installs `beta-safe.service`

   The service starts and stops together with `stash.service`. Options: `--port`, `--user`, `--stash-service`, `--stash-config` (see the head of `setup.sh`).
3. If Stash has a **login**, make sure an API key exists (*Settings → Security → API Key*). The helper reads it from `config.yml` by itself.
4. From now on, open Stash on **`http://<server>:9998`** and switch **Beta Safe** on in the navbar. The ⚙ next to the switch opens the settings and preset page.

**Plugin updates** through the Stash plugin manager need no sudo. The helper notices the new version within about 20 s and restarts itself. Changed Python packages are installed automatically.

**Uninstall** the helper with `sudo bash ~/.stash/plugins/beta-safe/setup.sh --uninstall` (`--purge` also deletes `/var/lib/beta-safe`).

**Logs:** `journalctl -u beta-safe -f`

## Presets

Each preset sets, per NudeNet class (exposed or covered breast, genitalia, buttocks, anus, faces, feet, belly, armpits):
- the **effect**: blur, pixelate, bar or none
- the **strength**
- the **padding**, i.e. how much the box is enlarged
- the **minimum score**

A preset also has a **shape** (soft ellipse or rectangle) and a **"nothing detected"** fallback. The fallback can blur or hide the whole picture when NudeNet finds nothing, for when you would rather be safe.

One preset is **active**, and Beta Safe shows that one. Changing presets does not re-run NudeNet. Pictures are simply re-rendered on the next view, or all at once with *Pre-render active preset*.

The page has a **preview**: enter an image id and try the unsaved settings on it.

## Detection

- New and changed images, scenes, performers, galleries and groups are picked up automatically every 10 minutes. You can also start this manually: Tasks page → *Detect new media*.
- *Detect all media* queues everything at once, for the first full pass after installing.
- Detection runs with the lowest CPU priority on 2 worker processes. A pause window (e.g. 18:00–23:00) can keep the CPU free in the evening.
- The **320n** model is the default. Measured on an i5-8365U: 30 ms per picture and worker, plus 8 ms to render a censored thumbnail. An i5-4590 should manage 40–50 ms, so a first pass over 50k items with 2 workers takes roughly an hour.
- **640m** is more accurate but about 10× slower. GitHub only serves it to logged-in users, so download `640m.onnx` from the [NudeNet releases](https://github.com/notAI-tech/NudeNet/releases) yourself and copy it to `/var/lib/beta-safe/models/`. Then select it on the Beta Safe page and run *Re-detect everything*.

## Notes and limits

- Opening Stash directly on port 9999 bypasses the helper. With Beta Safe on, the plugin then blurs all pictures with CSS as a safety net, and the switch offers to move you to port 9998. Beta Safe is a viewing mode, not access control.
- Video frames are not censored. Videos are only hidden until you reveal them.
- Animated or video "images" (GIF, WebM) are shown as their censored thumbnail.
- If Stash has no login, the helper refuses requests from public IP addresses, the same as Stash does.

## Development

```
plugins/beta-safe/
  beta-safe.yml          plugin manifest (UI + Tasks-page triggers)
  task.py                Stash task → helper job (stdlib only)
  setup.sh               one-time root setup (venv, model, systemd unit)
  ui/                    beta-safe.js / beta-safe.css (navbar toggle, settings page, video gate)
  helper/run.sh          systemd entry: syncs requirements, starts the helper
  helper/beta_safe_helper/
    server.py            aiohttp proxy, media interception, REST API (/beta-safe-api/…)
    engine.py            detection queue, poller, render cache, jobs
    detector.py          NudeNet v3 on onnxruntime (numpy, no OpenCV)
    render.py            Pillow effects
    stash.py             Stash GraphQL / media / login check
    db.py                SQLite (media + detections, presets, settings)
```

Run the helper by hand:

```
BETA_SAFE_DATA=/tmp/bs BETA_SAFE_STASH_CONFIG=~/.stash/config.yml sh helper/run.sh
```

The venv must already exist in `$BETA_SAFE_DATA/venv`.
