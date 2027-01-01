# Docent

Send any image to your Samsung Frame TV with one click.

![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)
![Docker](https://img.shields.io/badge/docker-supported-blue?logo=docker)
[![Buy Me A Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-☕-6f888d?style=flat-square)](https://buymeacoffee.com/danmunz)

### What people are saying about Docent

> _"Docent finally made this click for me. In ~7 years I've never gotten images onto my Frame this easily."_ — community contributor
>
> _"This thing is spectacular... this should make life soo much easier to deal with my Frame TVs."_ — Frame TV owner
>
> _"Brilliant, found my next weekend project."_ — [The Verge](https://www.theverge.com/tech/940510/docent-is-a-free-open-source-art-gallery-manager-for-your-frame-tv)

Docent is a local web app that puts art on your TV. Drop an image in, press **Show on the Frame**, and it appears on your screen — no Samsung app, no USB drive, no cloud upload. It also manages your full gallery with a museum-quality interface: browse, organize into collections, crop to 16:9, and swap what's showing anytime. Add AI art identification, weather-aware recommendations, and Google Drive import.

<p align="center">
  <img src="assets/images/docent_working.jpeg" alt="A laptop running Docent in front of a Samsung Frame TV displaying the selected artwork" width="700">
</p>

## Features

- **One-click display** — browse your gallery and press **Show on the Frame** to put any artwork on your TV. No Samsung app needed
- Drag-and-drop upload in three steps (review, crop, send) with a 16:9 crop editor that suggests a crop and warns when a picture is too small to look sharp — images go straight to your TV's storage
- Collection mosaic with lazy-loaded thumbnails, a details drawer with a wall label for each work, a full screen view that shows the work bare or in its matte, and keyboard navigation (arrow keys move between tiles)
- Favorites, and details you can edit by hand (title, artist, year, medium, note) that a later re-analysis never overwrites
- **Look up again** for any selection of works, with a time and cost estimate first
- **Look harder** when a lookup misses: Docent searches the web for that one work (Claude only), starting from a link if you have one
- Automatic year grouping with adaptive bucketing and a sticky group navigation bar
- Matte selection (shadow box, modern, panoramic) and bulk operations. New work goes up without a matte unless you choose one, and Docent remembers your choice
- [Folder library](#folder-library): keep more art than the Frame holds on disk and swap it on and off
- Collections for organizing artwork into named groups, which you can rename or delete from the collection menu
- Add to Home Screen on a phone or tablet
- A tab icon that takes the colour of the artwork on the Frame
- AI art analysis — two-stage pipeline using Google Vision for identification and Claude or OpenAI for rich analysis (artist, title, year, medium, movement, mood)
- Wikipedia links — the artist in the details drawer, the group headers when sorted by artist, movement, medium or year, and each pick in Atmosphere
- Atmosphere — weather-aware recommendations that present three curated picks matched to local conditions, with poetic curator's notes and a variety engine that avoids repeats
- Google Drive sync — import artwork from a shared folder
- Art Mode toggle in the header
- A monthly estimate of AI calls, tokens, web searches and cost in Settings
- Health check endpoint (`/health`) for Docker and monitoring — returns data file integrity, directory writability, and uptime
- Silkscreen design: a paper ground, ink keylines, and pigment colour fields drawn from the artwork itself, with Archivo headlines and Newsreader wall labels
- One-click `Docent.command` launcher with guided setup for non-technical users

## Folder library

Keep more art than the Frame holds in a folder on disk (a network share works), one sub-folder per set. Choose the folder from **Library** or the collection menu.

- **Put on Frame** makes the Frame hold that folder (or your selection) and starts the TV's slideshow. You see the changes first. Pictures that are not in your folder stay unless you tick the box to remove them.
- **Load**, **Unload** and **Show** copy pictures to the Frame, take them off, or display one.
- **Add**, **Crop**, **Rename**, **Move**, **Copy** and **Delete** work on the files in your folder. With backups on, the original is saved in `.backups/` before a crop or delete, and can be restored.

The list of folders works in any browser. A system folder dialog is also offered when the browser is on the computer running Docent (macOS, Windows, or Linux with `zenity` or `kdialog`). Docent has no sign-in: anyone who can open it can change the files in your library folder, and can point it at another folder under your home folder or a mounted drive.

## Quick Start

**Prerequisites:** A Samsung Frame TV (2016+) on your local network. Python 3.10+ and [uv](https://docs.astral.sh/uv/) are installed automatically if needed.

> **Linux users:** Pillow may need system libraries. On Debian/Ubuntu: `sudo apt install libjpeg-dev zlib1g-dev`

### Option A: Double-click (macOS only)

Double-click **`Docent.command`** in Finder. On first run, a guided setup wizard walks you through:

1. **TV connection** — enter your Frame TV's IP address (found at TV Settings → General → Network → Network Status)
2. **AI art analysis** — optionally configure Claude or OpenAI for automatic artwork identification
3. **Reverse image search** — optionally add a Google Vision API key for web-based identification

All steps are skippable — you can configure them later in Settings. The script installs `uv` if needed, creates your `.env` and `ai_config.json`, starts the server, and opens your browser.

### Option B: Command line

```bash
# Clone and enter the project
git clone https://github.com/danmunz/docent.git
cd docent

# Configure your TV's IP address
cp .env.example .env
# Edit .env and set DOCENT_TV_IP to your Frame's IP
# (find it at: TV Settings > General > Network > Network Status)

# Install and run
uv run python3 server.py
```

Alternatively, if you prefer `pip`:

```bash
pip install -r requirements.txt
python3 server.py
```

Open **http://localhost:8000** in your browser.

On first connection, your TV will prompt you to allow the remote connection — accept it on the TV. A token is saved locally so you won't need to re-authorize.

A sample artwork is included in `assets/sample/` — drag it into the upload zone to get started. It's not 16:9, so the crop editor will open automatically; this is a good way to see how it works.

## AI Art Analysis

Docent's analysis pipeline has two stages:

1. **Google Vision** (optional) — reverse-image searches museum databases and art sites to identify the painting. Free for 1,000 images/month. Results are passed as context to Stage 2, graded by where they came from: a match on a museum or Wikipedia page is passed as strong context and shown as "identified by Google Vision", while a title or artist Vision only associates with the image is passed as a weak mention, and only if the title of a page holding the image names it. Category labels such as "Drawing" or "Abstract art" are never passed as a title or artist. What Vision returned is kept with each work (`vision_raw` in `artwork_meta.json`) so a failed lookup can be diagnosed.
   When Vision finds no museum or Wikipedia match, Docent reads up to three of the pages where the picture appears (skipping video, social and search sites, and reading shops last) and passes a short extract of each — title, caption, credit, location — to Stage 2. This adds at most about 6 seconds per picture. The pages used are saved with the work (`sources` in `artwork_meta.json`), not shown in the app yet.
2. **Claude or OpenAI** — analyzes the artwork image (with Vision hints when available) and returns artist, title, year, medium, art movement, mood, and a description.

Filenames from Unsplash and Pexels downloads name the photographer who posted the picture and the photo's id. Docent keeps the photographer as a `credit` on the work (not shown in the app yet), and reads the photo's own page on that site, as it does a link you give Look harder, for its title, credit, date and camera. When the photograph is itself the work (a landscape, a street, a texture, a wall of many people's graffiti), Docent names it with the photo's title, credits the photographer, and gives the medium as "Photograph", with the camera when the page names one. When the photograph shows someone else's painting, illustration or mural, the photographer is not credited as its artist unless a page says they made it.

Configure everything in **Settings** (in the header):

- **Recognition and cropping** — turn Google Vision on or off and enter your [Cloud Vision API key](https://console.cloud.google.com/apis/library/vision.googleapis.com)
- **Descriptions and moods** — choose Claude or OpenAI, pick a model, enter your API key, and turn on analysis of new uploads
- **Catch up** — analyze every work that has not been looked up yet, or re-analyze the whole collection, with a time and cost estimate first

Artwork is analyzed on upload (if analysis of new uploads is on), by hand with **Look it up** in the details drawer, or for several works at once: select them and choose **Look up again**. If you edit a work's details, your edits stay in place through any later re-analysis; empty a field to go back to Docent's version.

### Look harder

When a lookup can't name a work, the upload summary and the details drawer offer **Look harder**. Docent then has Claude search the web for that one work, with Anthropic's web search and web fetch tools: at most 5 searches and 6 pages, comparing what it finds with the picture before it names anything. If you know where the picture came from, paste the link into **Where did it come from?** and Docent reads that page first (a direct link to the picture's file goes through Google Vision, when it's on). The link is saved with the work and read again whenever the work is looked up later.

A search takes one to four minutes. It runs on Docent's server, so it finishes even if you close the page, and **Stop looking** ends it at once without changing the work. While it runs, Done and Close wait for it. A search that finds nothing keeps the work as it was. Look harder needs the Claude provider; with OpenAI it isn't offered.

In testing with Sonnet 4.6, a search cost 11 to 15 cents: about 5 cents for the web searches (Anthropic bills $10 per 1,000) and the rest in tokens, since the pages it reads become part of the input. That is about ten times an ordinary lookup, which is why Docent waits to be asked instead of searching on its own. Searches are counted in the monthly estimate in Settings.

### Models and Costs

| Provider | Model | Input / Output per MTok | Est. per image |
|----------|-------|------------------------|----------------|
| Claude | Sonnet 5 (default) | $2 / $10 | ~0.13c |
| Claude | Haiku 4.5 | $1 / $5 | ~0.08c |
| Claude | Opus 5 | $5 / $25 | ~0.33c |
| OpenAI | GPT-4.1 | $2 / $8 | ~0.1c |
| OpenAI | GPT-4.1 Mini | $0.40 / $1.60 | ~0.02c |
| OpenAI | GPT-4.1 Nano | $0.10 / $0.40 | ~0.005c |
| OpenAI | GPT-4o | $2.50 / $10 | ~0.13c |

Rough monthly example with Sonnet 5: upload 20 images (~4c), daily Atmosphere for a month (~6-18c), batch-analyze 100 images (~20c). The weather APIs (NWS and Open-Meteo) are free with no key required.

## Atmosphere

Click **Atmosphere** in the header. Docent reads your local weather via browser geolocation (or a city or zip code you type in, if the browser does not share a location) and the National Weather Service API (with Open-Meteo as fallback), matches it against your gallery's mood metadata, and presents three curated picks — each with a short curator's note. The top recommendation is marked "Curator's pick." Artwork titles link to Wikipedia so you can keep reading.

Click **Show on the Frame** on any card to send it to your TV. Click **Three more** to set all three aside and get fresh suggestions. Exclusions persist for 24 hours via localStorage, so reopening the modal continues where you left off. A variety engine tracks recommendation history and weights candidates to avoid repeating the same picks across sessions.

## Learn More Links

Once artwork is analyzed, the artist's name in the details drawer links to their Wikipedia biography, and each title in Atmosphere links to a Wikipedia search.

When you sort the collection by Artist, School, Medium, or Year, the group headers become quiet links too: artists and movements to their articles, mediums to search results, years to "YYYY in art" pages. They stay invisible until you hover, when a ↗ appears. No API keys required; all URLs are constructed client-side from existing AI metadata.

## Keyboard Shortcuts

| Key | Action |
|-----|--------|
| `Escape` | Close the open dialog, full screen view, crop editor, or details drawer (innermost first) |
| `Left` / `Right` | Move between artworks in the details drawer or full screen view |
| Arrow keys | Move between tiles in the collection; `Enter` opens one |
| `S` | Toggle selection mode |
| `R` | Refresh artwork grid |
| `Delete` / `Backspace` | Remove the selected artwork from the Frame, after asking (in selection mode) |

## Configuration

Docent uses environment variables for server configuration and a browser-based Settings UI for AI keys and preferences.

### Environment Variables

Copy `.env.example` to `.env` and edit:

| Variable | Default | Description |
|----------|---------|-------------|
| `DOCENT_TV_IP` | *(found automatically)* | Your Samsung Frame TV's IP address. If it is unset or the TV has moved, Docent searches the local network and remembers the TV in `tv_state.json`. With more than one Frame, set it. |
| `DOCENT_TV_DISCOVERY` | `1` | Set to `0` to never search the network for the TV. |
| `DOCENT_TV_MAC` | *(unset)* | TV's MAC address. When set, Docent sends a Wake-on-LAN packet to wake a sleeping Frame before retrying a connection. Find it with `arp -n <tv-ip>`. |
| `DOCENT_LIBRARY_DIR` | *(unset)* | Folder library: each sub-folder is a collection you can put on the Frame. It can also be chosen in the app. |
| `DOCENT_TV_PORT` | `8001` | TV WebSocket port |
| `DOCENT_TV_TIMEOUT` | `10` | Per-attempt TV connection/operation timeout in seconds |
| `DOCENT_TV_ATTEMPTS` | `3` | How many times to retry establishing a TV connection (the Frame often accepts the socket without answering the art handshake) |
| `DOCENT_TV_RETRY_DELAY` | `2` | Seconds to wait between TV connection attempts |
| `DOCENT_RELOAD` | *(off)* | Set to `1` to enable uvicorn auto-reload (development only — off by default so writing data files can't restart the server mid-operation) |
| `DOCENT_HOST` | `0.0.0.0` | Server bind address. `0.0.0.0` lets phones and other computers on your network open Docent; `127.0.0.1` keeps it to this computer. See [Security](#security). |
| `DOCENT_PORT` | `8000` | Server port |
| `DOCENT_LOG_LEVEL` | `INFO` | Log level (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`) |
| `DOCENT_DATA_DIR` | project root | Directory for data files (`.tv-token`, caches, JSON config) |

### AI and Sync Configuration

API keys for Claude, OpenAI, and Google Vision are managed through the Settings modal in the browser — not via environment variables or config files. Settings are stored locally in `ai_config.json` (auto-created, git-ignored).

## Security

Docent has no password. Anyone who can open its page can show, change and remove the art on your Frame, change and delete the files in your library folder, and run AI lookups that bill your API keys. Docent never shows the keys themselves in full. On a home network you trust, that's fine, and it's how your phone reaches Docent. Past that:

- **Don't expose port 8000 to the internet.** Don't forward it on your router, and don't put it behind a public reverse proxy or tunnel unless you add your own sign-in in front of it.
- **To use Docent away from home,** connect to your home network over a VPN such as [Tailscale](https://tailscale.com) or WireGuard instead of opening a port.
- **Docent visits public web pages.** With Google Vision on, Docent's server fetches a few of the public pages where an uploaded picture appears. It also fetches the link you give Look harder, and the Unsplash or Pexels page a download's filename names, identifying itself as Docent. It only fetches http(s) pages on public addresses, never your home network or the TV, and treats their text as evidence, not instructions. Look harder's own searches and page reads run on Anthropic's servers.
- **On a network you share** (guest Wi-Fi, a dorm, an office), everyone on it can reach Docent. Set `DOCENT_HOST=127.0.0.1` to keep it to the computer it runs on; phones and other computers then can't open it.

## Troubleshooting

### Docent can't reach the TV after its IP address changes

Your router may give the Frame a new IP address after a reboot or when its lease runs out, and Docent then can't find it.

1. On the TV, find its current address: **Settings → General → Network → Network Status**.
2. Quick fix: put that address in `DOCENT_TV_IP` in your `.env` (or the `-e DOCENT_TV_IP=` of your Docker command) and restart Docent.
3. Lasting fix: in your router's admin page, reserve that address for the TV. Routers call this a *DHCP reservation*, *address reservation* or *static lease*. [How-To Geek has a walkthrough](https://www.howtogeek.com/662002/how-to-assign-static-ip-addresses-in-your-router/).

If the TV is asleep rather than moved, set `DOCENT_TV_MAC` so Docent can wake it.

### The TV never asks to allow Docent

The first connection shows a prompt on the TV. If you missed it or chose Deny, find the device list on the TV (usually **Settings → General → External Device Manager → Device Connection Manager → Device List**; the names vary a little by model year), allow Docent there, and reload the page.

### Show on the Frame is slow, or says the Frame didn't answer

Sometimes a Frame puts the work up but never confirms it, most often right after a batch of uploads. Docent tries three times. Before each retry it checks what the TV is showing, and stops if the work is already up. After 20 seconds the page says the Frame is slow to answer, and it waits up to 90 seconds before giving up. If it ends with "The Frame didn't answer in time", look at the TV: the work is often up anyway. If not, wait a minute and press **Show on the Frame** again.

## Project Structure

```
docent/
  Docent.command     # Double-click launcher with first-run setup wizard
  server.py          # FastAPI backend — TV control, AI pipeline, Drive sync
  index.html         # Single-page frontend (vanilla HTML/CSS/JS)
  library*.py        # Folder library: listing, file operations, API routes
  folder_dialog.py   # System folder dialog for macOS, Windows and Linux
  tv_discovery.py    # Finds the TV again when its address changes
  assets/            # Logo, fonts, and sample artwork
  tests/             # 200+ tests, run via pre-commit hook
  CHANGELOG.md       # What changed in each release
  pyproject.toml     # Dependencies and project metadata
  .env.example       # Environment variable template
```

Data files are auto-created on first run and git-ignored: `.tv-token`, `ai_config.json`, `api_usage.json`, `drive_sync.json`, `artwork_meta.json`, `collections.json`, `atmosphere_history.json`, `library_state.json`, `tv_state.json`. Docent keeps a `.bak` copy of each JSON file from before its last save.

## Docker

Docker is the easiest way to run Docent on Linux, Unraid, Synology, or any home server.

**Quick start** (pre-built image, single copy-paste command):

```bash
docker run -d --network host -e DOCENT_TV_IP=192.168.1.XXX -v docent-data:/data --name docent ghcr.io/danmunz/docent:latest
```

Open **http://localhost:8000** in your browser. Replace `192.168.1.XXX` with your Frame TV's IP address.

**Docker Compose** (if you prefer; the compose file uses the published image, or uncomment `build: .` to build from source):

```bash
git clone https://github.com/danmunz/docent.git
cd docent
cp .env.example .env
# Edit .env and set DOCENT_TV_IP
docker compose up -d
```

`--network host` is recommended so the server can reach your TV on the local network. It also makes Docent reachable on port 8000 from your whole network, so read [Security](#security) before you forward that port anywhere. Data (artwork metadata, caches, TV token) persists in the `docent-data` volume.

**Upgrading:** `latest` follows the newest release, so `docker pull ghcr.io/danmunz/docent:latest` and recreating the container moves you to it. Your data volume carries over. To stay on a version, use its tag, for example `ghcr.io/danmunz/docent:1.5.2`. See [CHANGELOG.md](CHANGELOG.md) for what changed.

The image includes a `HEALTHCHECK` that polls `/health` every 30 seconds. Container orchestrators (Docker, Portainer, Unraid) will automatically mark the container unhealthy if data files are corrupt or the data directory is unwritable.

## Development

```bash
# Run the server
uv run python3 server.py

# Run tests
PYTHONPATH=. uv run pytest -x -q

# Install with test dependencies
uv pip install -e ".[test]"
```

A pre-commit hook runs the full test suite and blocks commits that contain secret files (`.env`, `ai_config.json`, `.tv-token`) or API key patterns.

### Measuring lookups

`scripts/eval_lookup.py` runs the real analysis pipeline on the pictures listed in `eval/manifest.json` and grades each answer (correct, partial, empty or wrong) against what a person could find. It uses your AI keys in a throwaway data folder, so your collection is never touched, but it calls paid APIs and downloads pictures, so it asks before it starts:

```bash
uv run python scripts/eval_lookup.py --variants current,uncropped-vision
```

The `look-harder` variant runs each lookup and then a Look harder search, and reports its searches, time and cost apart from the first lookup's.

Results go to `eval/results/` and downloads to `eval/.cache/` (both git-ignored).

## Credits

Built on:

- **[samsung-tv-ws-api](https://github.com/xchwarze/samsung-tv-ws-api)** by [xchwarze](https://github.com/xchwarze) (LGPL-3.0) — Samsung Smart TV WebSocket communication with Art Mode support. The core dependency.
- **[FastAPI](https://github.com/fastapi/fastapi)** (MIT), **[Uvicorn](https://github.com/encode/uvicorn)** (BSD-3-Clause), **[Pillow](https://github.com/python-pillow/Pillow)** (HPND), **[httpx](https://github.com/encode/httpx)** (BSD-3-Clause), **[python-multipart](https://github.com/Kludex/python-multipart)** (Apache-2.0)

Typefaces: [Afacad](https://github.com/Dicotype/Afacad), [Archivo](https://github.com/Omnibus-Type/Archivo), and [Newsreader](https://github.com/productiontype/Newsreader), all under the SIL Open Font License (licenses in `assets/fonts/`).

AI identification uses the [Google Cloud Vision API](https://cloud.google.com/vision/docs/detecting-web). Analysis supports the [Claude Messages API](https://docs.anthropic.com/en/api/messages) and [OpenAI Chat Completions API](https://platform.openai.com/docs/api-reference/chat).

Sample artwork: Vincent van Gogh, *The Starry Night* (1889). Public domain, sourced from the [Museum of Modern Art](https://www.moma.org/collection/works/79802) via [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Van_Gogh_-_Starry_Night_-_Google_Art_Project.jpg).

Inspired by **[ha-samsungtv-smart](https://github.com/TheFab21/ha-samsungtv-smart)** by [TheFab21](https://github.com/TheFab21), which demonstrated the scope of Samsung's Art Mode API.

## License

[MIT](LICENSE)
