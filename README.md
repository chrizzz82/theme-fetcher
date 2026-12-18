# Theme Fetcher

A self-hosted Docker tool that finds, previews, and saves `theme.mp3` files for your Jellyfin and Plex libraries (movies, TV shows, and collections).

I built this because existing theme plugins often miss German/regional releases, older movies, or collections, and frequently pull random covers, trailers, or dialogue clips instead of the actual score.

## What it does

- **Jellyfin & Plex sync:** Connects to your Jellyfin and/or Plex API, pulls your movies, TV shows, and collections (including movies inside box sets via `CollapseBoxSetItems=false`), and maps container paths automatically across multiple mounts.
- **Metadata lookup before searching:** Checks ThemerrDB (by TMDb/TVDb ID), MusicBrainz, and Wikidata for the composer and official soundtrack title before querying YouTube, SoundCloud, or Archive.org via `yt-dlp`.
- **Junk filtering & scoring:** Prefers official `- Topic` channels and soundtrack labels while filtering out covers, piano tutorials, trailers, reactions, and movie scenes.
- **In-browser preview & manual override:** Listen to candidates directly in the browser (with a 50% mid-track jump button), search manually with custom terms or a direct URL, or edit the original title if a localized title throws off the search.
- **Extract theme from the local video file:** If nothing good exists online (common for older TV shows or niche movies), open the built-in local cutter to pick a range from your own `.mkv`/`.mp4` file (with chapter markers, start/end sliders, and `-2s`/`+2s` fine-tuning) and extract it straight to `theme.mp3`.
- **Collection theme inheritance & Jellyfin sync:** Collections without their own theme automatically inherit the `theme.mp3` from their first movie in chronological order and copy it into Jellyfin's `[boxset]` folder if `/jellyfin-metadata` is mounted.
- **Audio processing:** Converts downloads to 192 kbps MP3 with optional 1.5s fade-in and 3.0s fade-out via FFmpeg.
- **Bilingual UI:** Switch between English and German in the header or settings.

## Quick start (Docker Compose)

```yaml
services:
  theme-fetcher:
    image: ghcr.io/chrizzz82/theme-fetcher:latest
    container_name: theme-fetcher
    restart: unless-stopped
    ports:
      - "8080:8080"
    environment:
      - TZ=Europe/Berlin
    volumes:
      - /appdata/theme-fetcher/data:/data
      # Mount your media folders (any container target path works)
      - /path/to/your/movies:/movies
      - /path/to/your/shows:/shows
      # Optional: mount Jellyfin's collections folder so collection themes play in Jellyfin
      # - /appdata/jellyfin/config/data/collections:/jellyfin-metadata
```

If you prefer building locally:

```bash
git clone https://github.com/chrizzz82/theme-fetcher.git
cd theme-fetcher
docker compose up -d --build
```

Then open `http://<your-server-ip>:8080`, go to **Settings**, enter your Jellyfin/Plex URL and API key/token, and run a scan.

## Notes on paths & Jellyfin collections

- **Media folders:** Theme Fetcher scans mounted folders in the container and matches them against the paths reported by Jellyfin/Plex, so you don't have to mirror the exact internal container paths (e.g. `/movies` or `/filme` both work).
- **Jellyfin collections:** Jellyfin stores collection metadata in `/config/data/collections/<Name> [boxset]/` rather than in your movie folders. Mount that host directory to `/jellyfin-metadata` in the container, run a scan in Theme Fetcher, and then trigger a library scan on **Collections** in Jellyfin.
- **File layout:** Each movie or show gets a standard `theme.mp3` placed directly in its folder:

```text
/movies/
└── Inception (2010)/
    ├── Inception (2010).mkv
    └── theme.mp3
/shows/
└── Breaking Bad/
    ├── theme.mp3
    └── Season 01/
```

## Settings

| Setting | Description | Default |
| :--- | :--- | :--- |
| **Jellyfin URL / API Key** | Connection details for Jellyfin | Empty |
| **Plex URL / Token** | Connection details for Plex (`X-Plex-Token`) | Empty |
| **Min / Max Duration** | Allowed track length in seconds | `25` – `270` |
| **Audio Fade** | 1.5s fade-in and 3.0s fade-out via FFmpeg | Enabled |
| **UI Language** | `en` or `de` | `de` |
| **Scan Interval** | Background scan interval in hours | `12` |
| **Custom Wallpaper** | Optional background image URL | Default |

## Stack

- Python 3.12, FastAPI, Uvicorn
- `yt-dlp`, `ffmpeg` / `ffprobe`, `requests`, `Pillow`
- Vanilla JS / HTML / CSS

## License

MIT
