# Theme Fetcher (v39)

> Autonomous background theme music downloader, candidate audition player, and media enrichment suite for Jellyfin, Plex, and Emby.

---

## Overview

Both **Jellyfin** and **Plex** support background audio playback while browsing movies, TV shows, and box set collections. However, existing plugins and databases frequently lack coverage for regional releases, classic cinema, and franchise collections, or inadvertently pull poor-quality covers and dialogue scenes.

**Theme Fetcher** is an autonomous Docker container that connects directly to your media server APIs and cross-references titles with **ThemerrDB**, **MusicBrainz**, and **Wikidata**. It provides an in-browser streaming player for real-time auditioning, intelligent junk filtering, automated 192 kbps mastering with 1.5s fade-in and 3.0s fade-out curves, and in-place library synchronization.

---

## Key Features

- **Curated & Automated Discovery:** Checks ThemerrDB via TMDb/TVDb IDs first for verified community themes, falling back to MusicBrainz and Wikidata to pinpoint canonical composers and official soundtrack titles.
- **Intelligent Candidate Scoring:** Ranks verified artist channels (`- Topic`) and major soundtrack labels (WaterTower, Sony Classical, Hollywood Records, Milan, Universal) at the top of candidate results.
- **Strict Junk & Scene Filtering:** Rejects channels containing `cover`, `piano`, `guitar`, `clip`, `scene`, `reaction`, `review`, `gameplay`, `trailer`, `parody`, or `podcast`.
- **Original Production Title Search:** Formulates queries combining the English production title and studio branding to block localized dub commentary and fan edits.
- **In-Browser Audio Player:** Integrated modal player with scrub slider, duration timestamps, and a `Mid` (50%) seek button for rapid theme verification.
- **Studio Mastering Engine:** Automated FFmpeg post-processing standardizing tracks to 192 kbps MP3 with 1.5-second fade-in and 3.0-second fade-out curves.
- **BoxSet & Collection Sync:** Automatically syncs movie franchise theme tracks into Jellyfin's internal collection metadata storage.
- **Glassmorphic Cinema UI:** Translucent cards with `backdrop-filter: blur(16px)`, cinema artwork backdrop, and responsive controls.
- **Asynchronous Single-Item Downloads:** Initiating downloads via modal or row buttons runs in the background with in-place DOM updates (no disruptive page reloads).
- **Multi-Mount Directory Discovery:** Scans all container mounts to dynamically resolve paths across OMV, ZimaOS, and custom Linux storage pools.
- **Bilingual Interface:** Toggle between English and German with preserved search states.

---

## Quick Start

### Docker Compose

```yaml
version: '3.8'

services:
  theme-fetcher:
    image: ghcr.io/chrizzz82/theme-fetcher:latest
    container_name: theme-fetcher
    restart: unless-stopped
    ports:
      - '8080:8080'
    environment:
      - PUID=1000
      - PGID=1000
      - TZ=Europe/Berlin
    volumes:
      - /DATA/AppData/theme-fetcher/data:/data
      - /srv/dev-disk-by-uuid-YOUR-DRIVE:/media
      - /DATA/AppData/jellyfin/metadata:/jellyfin-metadata
    pull_policy: always
```

Access the web interface at `http://<your-server-ip>:8080`.

---

## Configuration

Under **Settings** in the top navigation bar, configure the following options:

| Setting | Description | Default |
| :--- | :--- | :--- |
| **Jellyfin URL** | Full address of your Jellyfin server | *Empty* |
| **Jellyfin API Key** | Created under Jellyfin Dashboard -> Advanced -> API Keys | *Empty* |
| **Plex URL** | Address of your Plex server | *Empty* |
| **Plex Token** | Your X-Plex-Token | *Empty* |
| **Custom Wallpaper** | Optional URL for custom dashboard background | *Default Cinema Art* |
| **Min Duration** | Minimum track duration in seconds | `25` sec |
| **Max Duration** | Maximum track duration in seconds | `270` sec |
| **Audio Fade** | Apply automated 1.5s fade-in and 3.0s fade-out curves | `Enabled` |
| **UI Language** | Default interface language (`en` or `de`) | `de` |
| **Scan Interval** | Background automated scan interval in hours | `12` hours |

---

## Storage & Directory Conventions

Theme Fetcher writes `theme.mp3` files directly beside your media content in accordance with Jellyfin, Emby, and Plex standards:

```text
/media/
├── Movies/
│   └── Inception (2010)/
│       ├── Inception (2010).mkv
│       ├── poster.jpg
│       └── theme.mp3
├── TV Shows/
│   └── Breaking Bad/
│       ├── theme.mp3
│       ├── Season 01/
│       │   └── S01E01.mkv
│       └── Season 02/
│           └── S02E01.mkv
└── Collections/
    └── Harry Potter Collection/
        └── theme.mp3
```

---

## Technology Stack

- **Backend:** Python 3.11+, FastAPI, Uvicorn
- **Audio Extraction:** yt-dlp with hardened Android/Safari client emulation
- **Audio Processing:** FFmpeg with libmp3lame (192 kbps, curve filtering)
- **Metadata Discovery:** ThemerrDB API, MusicBrainz Web Service 2, Wikidata Action API
- **Frontend:** Vanilla JavaScript (ES6+), CSS3 with glassmorphism backdrop-filter, HTML5 Audio API

---

## License

This project is licensed under the MIT License.
