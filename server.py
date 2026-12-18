import hashlib
import html
import os
import json
import re
import time
import shutil
import threading
import subprocess
import requests
from pathlib import Path
from urllib.parse import quote
from typing import List, Optional, Tuple, Dict, Union
from fastapi import FastAPI, Form, HTTPException, Response
from fastapi.responses import HTMLResponse, FileResponse, RedirectResponse
from pydantic import BaseModel
try:
    from PIL import Image
except Exception:
    Image = None

app = FastAPI(title="Theme Fetcher")

DATA_DIR = Path("/data")
COLLECTIONS_DIR = DATA_DIR / "collections"
LOCAL_THEMES_DIR = DATA_DIR / "local_themes"
POSTERS_DIR = DATA_DIR / "posters"
POSTERS_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_FILE = DATA_DIR / "config.json"
STATE_FILE = DATA_DIR / "state.json"

DATA_DIR.mkdir(parents=True, exist_ok=True)
COLLECTIONS_DIR.mkdir(parents=True, exist_ok=True)

VIDEO_EXTS = {".mkv", ".mp4", ".avi", ".ts", ".mov", ".m4v", ".iso", ".wmv", ".webm", ".flv"}

SCENE_JUNK_REGEX = re.compile(
    r'\b('
    r'german|deutsch|english|dl|multi|dubbed|ac3|dts(-hd)?|truehd|atmos|dd\+?5\.1|5\.1|7\.1|'
    r'1080[pi]|720[pi]|2160[pi]|4k|uhd|bluray|bdrip|dvdrip|hdtv|web-?dl|web-?rip|'
    r'x264|x265|h264|hevc|xvid|divx|remux|repack|proper|internal|microhd|unrated|extended'
    r')\b',
    re.IGNORECASE
)

def clean_release_title(raw_name: str) -> tuple[str, Optional[str]]:
    s = re.sub(r"[\._]", " ", raw_name).strip()
    s = re.sub(r"-[a-zA-Z0-9]+$", "", s).strip()

    year = None
    m_year = re.search(r"\b(19\d\d|20\d\d)\b", s)
    if m_year:
        year = m_year.group(1)
        idx = m_year.start()
        title_part = s[:idx].strip()
        if len(title_part) >= 2:
            s = title_part

    s = SCENE_JUNK_REGEX.sub("", s)
    s = re.sub(r"[\(\[\)\]]", "", s)
    s = re.sub(r"\s+", " ", s).strip(" -")
    return s or raw_name, year

def clean_key(s: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]", "", str(s)).lower()

def get_container_media_mounts() -> List[Path]:
    system_dirs = {
        "proc", "sys", "dev", "etc", "usr", "lib", "lib64", "bin", "sbin",
        "root", "run", "tmp", "boot", "var", "opt", "app", "workspace"
    }
    mounts = []
    for m in (Path("/media"), Path("/data")):
        if m.exists() and m.is_dir():
            mounts.append(m)
    try:
        for entry in Path("/").iterdir():
            if entry.is_dir() and entry.name.lower() not in system_dirs and not entry.name.startswith("."):
                if entry not in mounts:
                    mounts.append(entry)
    except Exception:
        pass
    return mounts
LOCAL_THEMES_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_CONFIG = {
    "jellyfin_url": os.getenv("JELLYFIN_URL", "").rstrip("/"),
    "jellyfin_api_key": os.getenv("JELLYFIN_API_KEY", ""),
    "jf_metadata_dir": os.getenv("JF_METADATA_DIR", "/jellyfin-metadata"),
    "plex_url": os.getenv("PLEX_URL", "").rstrip("/"),
    "plex_token": os.getenv("PLEX_TOKEN", ""),
    "min_duration_sec": int(os.getenv("MIN_DURATION_SEC", "25")),
    "max_duration_sec": int(os.getenv("MAX_DURATION_SEC", "270")),
    "scan_interval_hours": int(os.getenv("SCAN_INTERVAL_HOURS", "12")),
    "audio_fade": True,
    "embed_cover": True,
    "auto_download": False,
    "ui_language": "de",
    "custom_bg_url": os.getenv("CUSTOM_BG_URL", "https://images.unsplash.com/photo-1536440136628-849c177e76a1?q=80&w=2025&auto=format&fit=crop")
}

BAD_CHANNELS = [
    "cover", "piano", "guitar", "clip", "clips", "scene", "scenes",
    "reaction", "review", "gameplay", "gaming", "parody", "trailer",
    "karaoke", "bass", "edit", "status", "shorts", "fandub", "amv",
    "compilation", "radio", "podcast", "talk"
]

GOOD_CHANNELS = [
    "topic", "soundtrack", "records", "watertower", "sony", "hollywood",
    "milan", "classical", "official", "universal", "disney", "paramount", "warner"
]

EXCLUDE_KEYWORDS = [
    "scene", "szene", "clip", "movieclip", "movie clip", "dialog", "dialogue", "gelaber",
    "teaser", "trailer", "ausschnitt", "interview", "making of", "featurette", "behind the scenes",
    "reaction", "reaktion", "review", "kritik", "talk", "hörspiel", "ganzer film", "full movie",
    "parody", "parodie", "gameplay", "walkthrough", "1 hour", "10 hours", "loop", "tutorial",
    "piano", "klavier", "guitar", "gitarre", "cover version", "guitar cover", "piano cover",
    "karaoke", "bass boosted", "nightcore", "slowed", "reverb", "8d audio", "remix",
    "compilation", "blooper", "deleted scene", "fight scene",
    "ending scene", "death scene", "final scene", "opening scene", "unboxing"
]

EXCLUDE_PATTERN = re.compile(r"\b(?:" + "|".join(re.escape(k) for k in EXCLUDE_KEYWORDS) + r")\b", re.IGNORECASE)
BAD_CHANNEL_PATTERN = re.compile(r"\b(?:" + "|".join(re.escape(k) for k in BAD_CHANNELS) + r")\b", re.IGNORECASE)

THEME_REGEX = re.compile(r".*themes?.*\.(mp3|m4a|flac|ogg|wav|aac|opus)$", re.IGNORECASE)

LANG_PACK = {
    "de": {
        "app_title": "Theme Fetcher",
        "movies": "Filme",
        "shows": "Serien",
        "collections": "Collections",
        "libraries": "Eingelesene Mediatheken",
        "movies_plural": "Filme",
        "shows_plural": "Serien",
        "collections_plural": "Collections",
        "all_media": "alle Medien",
        "settings": "Einstellungen",
        "settings_title": "Einstellungen & Quellen",
        "back_to_lib": "← Zurück zur Mediathek",
        "scan_only": "🔍 Nur {scope} scannen",
        "scan_all": "🌐 Alles scannen",
        "download_missing": "⬇️ {scope} laden ({count})",
        "cancel": "🛑 Abbrechen",
        "cancelling": "Abbruch angefordert...",
        "cancel_requested": "Abbruch angefordert",
        "ready": "Bereit",
        "scanning": "Lese {scope} ein...",
        "fetching_jf": "Lese Jellyfin ({scope}) ein...",
        "fetching_plex": "Lese Plex ({scope}) ein...",
        "scanning_local": "Prüfe lokale Ordner ({scope})...",
        "scan_cancelled": "Scan abgebrochen!",
        "scan_complete": "Scan abgeschlossen: {count} {scope} erfasst.",
        "scan_error": "Fehler beim Scan: {err}",
        "init_queue": "Initialisiere Download-Warteschlange...",
        "no_missing": "Keine fehlenden Themes in dieser Kategorie!",
        "download_cancelled": "Download abgebrochen!",
        "downloading_item": "Lade ({idx}/{total}): {title}...",
        "download_complete": "Download fertig! {down} geladen, {fail} fehlgeschlagen.",
        "download_error": "Fehler beim Download: {err}",
        "searching_soundtrack": "Suche Soundtrack...",
        "no_soundtrack_found": "Kein Soundtrack gefunden",
        "no_clean_theme": "Keine reine Titelmusik gefunden (nur Trailer/Szenen oder keine Treffer)",
        "downloading_candidate": "Lade ({idx}/{total}): {title}...",
        "mastering_audio": "Schneide Audio (Fade-In/Out)...",
        "download_success": "Erfolgreich geladen!",
        "error_prefix": "Fehler: ",
        "all_failed": "Alle Treffer fehlgeschlagen ({err})",
        "op_in_progress": "Aktion läuft...",
        "processing": "Verarbeite...",
        "downloaded_stat": "Erfolgreich geladen",
        "failed_stat": "Fehler",
        "next_in_queue": "📋 Nächste in der Download-Warteschlange:",
        "recently_finished": "✓ Zuletzt abgeschlossen:",
        "no_more_queue": "Keine weiteren Titel in der Warteschlange.",
        "filter_label": "Filter:",
        "all_pill": "Alle ({count})",
        "missing_pill": "❌ Fehlt ({count})",
        "present_pill": "✓ Vorhanden ({count})",
        "search_placeholder": "{scope} durchsuchen...",
        "search_btn": "Suchen",
        "th_cover": "Cover",
        "th_title_path": "Titel & Pfad",
        "th_status": "Status",
        "th_preview": "Vorschau",
        "th_actions": "Aktionen",
        "th_progress": "Fortschritt",
        "status_present": "✓ Vorhanden",
        "status_missing": "✕ Fehlt",
        "status_ready": "✓ Bereit",
        "no_entries": "Keine Einträge unter {scope} gefunden.",
        "btn_select": "🎵 Auswählen",
        "btn_select_title": "Theme auswählen (Top Vorschläge vorhören)",
        "btn_dl_placeholder": "YouTube URL...",
        "btn_dl_title": "Direkt laden",
        "btn_recheck_title": "Nur diesen Eintrag neu prüfen",
        "btn_delete_confirm": "Theme löschen und sperren?",
        "btn_delete_title": "Löschen & Blockieren",
        "modal_title": "🎵 Theme-Vorschläge: {title}",
        "modal_search_placeholder": "Titel / Komponist / YouTube URL...",
        "modal_search_btn": "🔍 Neue Suche",
        "modal_searching": "Suche Soundtrack-Kandidaten (MusicBrainz, ThemerrDB, YouTube)...",
        "modal_identified": "🎯 <strong>Erkannter Soundtrack:</strong> {display} <span style=\"color:#8b929a;\">(Quelle: {source})</span>",
        "modal_no_matches": "Keine passenden Soundtracks gefunden. Probiere einen anderen Suchbegriff oben!",
        "modal_open_yt": "Auf YouTube öffnen ↗",
        "modal_length": "Länge: ",
        "modal_apply": "✓ Übernehmen",
        "modal_seek_mid": "⏩ Mitte",
        "modal_seek_title": "Zur Mitte springen (50%)",
        "settings_saved_banner": "✓ Einstellungen erfolgreich gespeichert!",
        "sec_servers": "🎬 Medienserver (Jellyfin / Plex)",
        "btn_test_jf": "🔌 Jellyfin Verbindung prüfen",
        "btn_test_plex": "🍿 Plex Verbindung prüfen",
        "lbl_jf_url": "Jellyfin Server-Adresse & Port",
        "sub_jf_url": "z. B. <code>192.168.1.50:8096</code>",
        "lbl_jf_key": "Jellyfin API-Key",
        "sub_jf_key": "Erstellt unter Jellyfin: Dashboard ➔ API-Schlüssel",
        "lbl_plex_url": "Plex Server-Adresse & Port (Optional)",
        "sub_plex_url": "z. B. <code>192.168.1.50:32400</code>",
        "lbl_plex_token": "Plex Token (Optional)",
        "sub_plex_token": "X-Plex-Token",
        "sec_appearance": "🎨 Erscheinungsbild & Hintergrund",
        "lbl_bg_url": "Hintergrundbild URL (Wallpaper / Film-Collage)",
        "sub_bg_url": "Trage hier deine Wunsch-URL oder ein lokales Bild ein (Standard: Vintage Cinema Collage ohne störende Logos).",
        "sec_audio": "⚡ Audio & Download",
        "lbl_min_dur": "Min. Titellänge (Sek.)",
        "sub_min_dur": "Filtert kurze Jingles heraus (Standard: 25s)",
        "lbl_max_dur": "Max. Titellänge (Sek.)",
        "sub_max_dur": "Filtert Alben und Endlos-Loops heraus (Standard: 270s)",
        "lbl_fade": "<strong>Fade-In / Fade-Out:</strong> 1.5s sanft anblenden, 3s sanft ausblenden",
        "sec_lang": "🌐 Sprache / Language",
        "lbl_lang": "Oberfläche",
        "btn_save_settings": "💾 Einstellungen speichern",
        "btn_cancel_settings": "Abbrechen",
        "lib_title": "Mediatheken & Verzeichnisse",
        "lib_desc": "Erfasste Bibliotheken und Pfade:",
        "lib_empty": "Keine Bibliotheken erfasst. Klicke auf 'Alles scannen'!"
    },
    "en": {
        "app_title": "Theme Fetcher",
        "movies": "Movies",
        "shows": "TV Shows",
        "collections": "Collections",
        "libraries": "Libraries",
        "movies_plural": "Movies",
        "shows_plural": "TV Shows",
        "collections_plural": "Collections",
        "all_media": "all media",
        "settings": "Settings",
        "settings_title": "Settings & Sources",
        "back_to_lib": "← Back to Library",
        "scan_only": "🔍 Scan {scope} Only",
        "scan_all": "🌐 Scan All",
        "download_missing": "⬇️ Download {scope} ({count})",
        "cancel": "🛑 Cancel",
        "cancelling": "Cancelling...",
        "cancel_requested": "Cancellation requested",
        "ready": "Ready",
        "scanning": "Scanning {scope}...",
        "fetching_jf": "Fetching Jellyfin ({scope})...",
        "fetching_plex": "Fetching Plex ({scope})...",
        "scanning_local": "Scanning local folders ({scope})...",
        "scan_cancelled": "Scan cancelled!",
        "scan_complete": "Scan complete: {count} {scope} indexed.",
        "scan_error": "Scan error: {err}",
        "init_queue": "Initializing download queue...",
        "no_missing": "No missing themes in this category!",
        "download_cancelled": "Download cancelled!",
        "downloading_item": "Downloading ({idx}/{total}): {title}...",
        "download_complete": "Download complete! {down} downloaded, {fail} failed.",
        "download_error": "Download error: {err}",
        "searching_soundtrack": "Searching soundtrack...",
        "no_soundtrack_found": "No soundtrack found",
        "no_clean_theme": "No clean theme music found (only trailers/scenes or no matches)",
        "downloading_candidate": "Downloading ({idx}/{total}): {title}...",
        "mastering_audio": "Mastering audio (Fade-in/out)...",
        "download_success": "Successfully downloaded!",
        "error_prefix": "Error: ",
        "all_failed": "All candidates failed ({err})",
        "op_in_progress": "Operation in progress...",
        "processing": "Processing...",
        "downloaded_stat": "Downloaded",
        "failed_stat": "Failed",
        "next_in_queue": "📋 Next in Download Queue:",
        "recently_finished": "✓ Recently Finished:",
        "no_more_queue": "No more items in queue.",
        "filter_label": "Filter:",
        "all_pill": "All ({count})",
        "missing_pill": "❌ Missing ({count})",
        "present_pill": "✓ Present ({count})",
        "search_placeholder": "Search {scope}...",
        "search_btn": "Search",
        "th_cover": "Cover",
        "th_title_path": "Title & Path",
        "th_status": "Status",
        "th_preview": "Preview",
        "th_actions": "Actions",
        "th_progress": "Progress",
        "status_present": "✓ Present",
        "status_missing": "✕ Missing",
        "status_ready": "✓ Ready",
        "no_entries": "No entries found in {scope}.",
        "btn_select": "🎵 Select",
        "btn_select_title": "Select theme (preview top recommendations)",
        "btn_dl_placeholder": "YouTube URL / query...",
        "btn_dl_title": "Download directly",
        "btn_recheck_title": "Re-check this item",
        "btn_delete_confirm": "Delete theme and block URL?",
        "btn_delete_title": "Delete & block",
        "modal_title": "🎵 Theme Recommendations: {title}",
        "modal_search_placeholder": "Title / Composer / YouTube URL...",
        "modal_search_btn": "🔍 Search",
        "modal_searching": "Searching soundtrack candidates (MusicBrainz, Wikidata, YouTube)...",
        "modal_identified": "🎯 <strong>Identified Soundtrack:</strong> {display} <span style=\"color:#8b929a;\">(Source: {source})</span>",
        "modal_no_matches": "No matching soundtracks found. Try a different search query above!",
        "modal_open_yt": "Open on YouTube ↗",
        "modal_length": "Length: ",
        "modal_apply": "✓ Apply",
        "modal_seek_mid": "⏩ Mid",
        "modal_seek_title": "Jump to middle (50%)",
        "settings_saved_banner": "✓ Settings saved successfully!",
        "sec_local": "📁 1. Local Media Storage (Hard Drives & Mounts)",
        "btn_test_path": "📂 Test Path",
        "lbl_paths": "Container Media Path(s)",
        "sub_paths": "Default: <code>/media</code>. Matches your Docker volume mount.",
        "lbl_local_scan": "Enable local storage scan (automatically deduplicated with Jellyfin/Plex)",
        "sec_servers": "🎬 2. Media Servers (Jellyfin / Plex)",
        "btn_test_jf": "🔌 Test Jellyfin",
        "btn_test_plex": "🍿 Test Plex",
        "lbl_jf_url": "Jellyfin Server IP & Port",
        "sub_jf_url": "Default Port: <strong>8096</strong> (e.g. <code>192.168.1.50:8096</code>)",
        "lbl_jf_key": "Jellyfin API Key",
        "sub_jf_key": "Generated in Jellyfin: Dashboard ➔ API Keys",
        "lbl_plex_url": "Plex Server IP & Port (Optional)",
        "sub_plex_url": "Default Port: <strong>32400</strong> (e.g. <code>192.168.1.50:32400</code>)",
        "lbl_plex_token": "Plex Token (Optional)",
        "sub_plex_token": "Your personal X-Plex-Token",
        "sec_audio": "⚡ 3. Download Criteria & Audio Mastering",
        "lbl_min_dur": "Min. Track Duration (seconds)",
        "sub_min_dur": "Prevents stingers, logos and sound effects (Default: 25s)",
        "lbl_max_dur": "Max. Track Duration (seconds)",
        "sub_max_dur": "Prevents full OST albums and long loops (Default: 270s)",
        "lbl_fade": "<strong>Smooth Audio Fade-In & Fade-Out:</strong> 1.5s gentle fade-in, 3.0s fade-out",
        "sec_lang": "🌐 4. Interface Language",
        "lbl_lang": "Select UI Language",
        "btn_save_settings": "💾 Save & Apply Settings",
        "btn_cancel_settings": "Cancel",
        "lib_title": "Discovered Libraries & Media Directories:",
        "lib_desc": "Overview of all storage paths and media server libraries indexed by Theme Fetcher:",
        "lib_empty": "No libraries indexed yet. Click 'Scan All' to scan your media!"
    }
}

def get_t(cfg: dict, key: str, **kwargs) -> str:
    lang = cfg.get("ui_language", "de")
    pack = LANG_PACK.get(lang, LANG_PACK["de"])
    val = pack.get(key, LANG_PACK["en"].get(key, key))
    if kwargs:
        try:
            return val.format(**kwargs)
        except Exception:
            return val
    return val

state_lock = threading.Lock()
stop_requested = False

scan_progress = {
    "is_running": False,
    "action_type": "",
    "current_step": "Ready",
    "current_item_id": "",
    "current_item_title": "",
    "last_completed_id": "",
    "last_completed_title": "",
    "item_status": {},
    "processed": 0,
    "total": 0,
    "percent": 0,
    "new_downloaded": 0,
    "failed": 0,
    "queue": [],
    "recent_finished": [],
    "run_id": "",
    "is_finished": False
}

def clean_url_input(val: str) -> str:
    val = (val or "").strip().rstrip("/")
    if not val:
        return ""
    if not val.startswith("http://") and not val.startswith("https://"):
        return f"http://{val}"
    return val

def load_config() -> dict:
    cfg = DEFAULT_CONFIG.copy()
    if CONFIG_FILE.exists():
        try:
            stored = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            cfg.update(stored)
        except Exception as e:
            print(f"[Config Warnung] {e}")
    return cfg

def save_config(cfg: dict):
    with state_lock:
        CONFIG_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")

def deduplicate_items_dict(raw_dict: dict) -> dict:
    seen_keys = {}
    obj_by_id = {}

    for k, v in raw_dict.items():
        if not isinstance(v, dict):
            continue
        if v.get("source") == "Lokal":
            continue

        raw_dir = v.get("dir") or ""
        v_type = v.get("type", "Film")

        if v_type != "Collection":
            p_dir = Path(raw_dir)
            if not p_dir.exists():
                resolved = resolve_media_path(v.get("raw_path") or raw_dir)
                if not resolved.exists():
                    continue
                v["dir"] = str(resolved)
                raw_dir = str(resolved)

        clean_t, parsed_y = clean_release_title(v.get("title", ""))
        eff_title_slug = slugify(clean_t)
        eff_year = str(v.get("year") or parsed_y or "")

        tmdb = str(v.get("tmdb_id") or "")
        imdb = str(v.get("imdb_id") or "")
        norm_path = raw_dir.replace("\\", "/").rstrip("/").lower()

        keys = []
        if tmdb:
            keys.append(f"tmdb_{v_type}_{tmdb}")
        if imdb:
            keys.append(f"imdb_{v_type}_{imdb}")
        if norm_path and norm_path not in ("/media", "/data"):
            keys.append(f"path_{norm_path}")
        if eff_title_slug:
            keys.append(f"slug_{v_type}_{eff_title_slug}_{eff_year}")
            if not eff_year:
                keys.append(f"slug_{v_type}_{eff_title_slug}")

        matched_entry_id = None
        for key in keys:
            if key in seen_keys:
                matched_entry_id = seen_keys[key]
                break

        if matched_entry_id and matched_entry_id in obj_by_id:
            prev_v = obj_by_id[matched_entry_id]
            prev_has_theme = prev_v.get("has_theme", False)
            curr_has_theme = v.get("has_theme", False)

            prev_is_jf = 100 if str(matched_entry_id).startswith(("jf_", "plex_")) else 0
            curr_is_jf = 100 if str(k).startswith(("jf_", "plex_")) else 0
            prev_score = prev_is_jf + (10 if prev_has_theme else 0)
            curr_score = curr_is_jf + (10 if curr_has_theme else 0)

            if curr_score > prev_score:
                winner_id = k
                winner_v = {**prev_v, **v}
                del obj_by_id[matched_entry_id]
                obj_by_id[winner_id] = winner_v
            else:
                winner_id = matched_entry_id
                winner_v = {**v, **prev_v}
                obj_by_id[winner_id] = winner_v

            if prev_has_theme or curr_has_theme:
                winner_v["has_theme"] = True
                winner_v["status"] = (prev_v.get("video_title") if prev_has_theme else None) or (v.get("video_title") if curr_has_theme else None) or winner_v.get("status") or "Vorhanden"
                winner_v["video_id"] = prev_v.get("video_id") or v.get("video_id")
                winner_v["video_title"] = prev_v.get("video_title") or v.get("video_title")

            for key in keys:
                seen_keys[key] = winner_id
        else:
            obj_by_id[k] = v
            for key in keys:
                seen_keys[key] = k

    return obj_by_id

def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if "items" in data and isinstance(data["items"], dict):
                data["items"] = deduplicate_items_dict(data["items"])
            return data
        except Exception:
            pass
    return {"items": {}, "blacklist": {}, "folders": [], "soundtrack_cache": {}}

def save_state(state: dict):
    with state_lock:
        STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")

def slugify(text: str) -> str:
    clean = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE).strip().lower()
    return re.sub(r"[-\s]+", "_", clean) or "item"

def normalize_tab(tab_name: str) -> str:
    t = (tab_name or "").lower().strip()
    if "seri" in t or "show" in t or "tv" in t:
        return "shows"
    if "col" in t or "box" in t:
        return "collections"
    if "ordn" in t or "fold" in t or "lib" in t:
        return "libraries"
    return "movies"

def find_theme_file_in_dir(d: Path) -> Optional[Path]:
    if not d.exists() or not d.is_dir():
        return None
    try:
        for f in d.iterdir():
            if f.is_file() and THEME_REGEX.match(f.name):
                return f
        for sub in d.iterdir():
            if sub.is_dir() and re.search(r"season|staffel|\bs\d+", sub.name, re.IGNORECASE):
                for sf in sub.iterdir():
                    if sf.is_file() and THEME_REGEX.match(sf.name):
                        return sf
    except Exception:
        pass
    return None

def find_local_cover_image(d: Union[Path, str], title: str = "", raw_path_str: str = "") -> Optional[Path]:
    img_exts = {".jpg", ".jpeg", ".png", ".webp"}

    if raw_path_str:
        try:
            rp = resolve_media_path(raw_path_str)
            if rp.is_file() or rp.suffix.lower() in VIDEO_EXTS:
                base_dir = rp.parent
            else:
                base_dir = rp

            if not base_dir.exists():
                base_dir = resolve_media_path(str(base_dir))

            if base_dir.exists() and base_dir.is_dir():
                stem = rp.stem
                for ext in img_exts:
                    for suffix in ("-poster", ".poster", "-cover", ".cover", "-front", ""):
                        candidate = base_dir / f"{stem}{suffix}{ext}"
                        if candidate.exists() and candidate.is_file() and candidate.stat().st_size > 500:
                            return candidate

                for cand_name in ("poster", "folder", "cover", "front", "default", "movie", "show"):
                    for ext in img_exts:
                        candidate = base_dir / f"{cand_name}{ext}"
                        if candidate.exists() and candidate.is_file() and candidate.stat().st_size > 500:
                            return candidate
        except Exception:
            pass

    dir_path = None
    if d:
        p = Path(d)
        dir_path = p if p.exists() else resolve_media_path(str(d))

    if not dir_path or not dir_path.exists() or not dir_path.is_dir():
        return None

    candidates = []
    try:
        for f in dir_path.iterdir():
            if f.is_file() and f.suffix.lower() in img_exts and f.stat().st_size > 500:
                candidates.append(f)
    except Exception:
        pass

    if not candidates and dir_path.parent.exists() and dir_path.parent != dir_path:
        parent_name = dir_path.name.lower()
        if any(x in parent_name for x in ("season", "staffel", "specials")) or re.match(r"^s\d+$", parent_name):
            try:
                for f in dir_path.parent.iterdir():
                    if f.is_file() and f.suffix.lower() in img_exts and f.stat().st_size > 500:
                        candidates.append(f)
            except Exception:
                pass

    if not candidates:
        return None

    title_slug = slugify(title) if title else ""

    for f in candidates:
        fname = f.stem.lower()
        if fname in ("poster", "folder", "cover", "front", "default", "show", "movie"):
            return f
        if any(k in fname for k in ("poster", "-cover", ".cover", "folder", "front")):
            return f
        if title_slug and title_slug in slugify(fname):
            return f

    portraits = []
    if Image is not None:
        for f in candidates:
            try:
                with Image.open(f) as img:
                    w, h = img.size
                    if h > w and (h / max(1, w)) >= 1.15:
                        portraits.append((h / w, f))
            except Exception:
                pass

    if portraits:
        portraits.sort(key=lambda x: abs(x[0] - 1.48))
        return portraits[0][1]

    for f in candidates:
        fname = f.stem.lower()
        if not any(x in fname for x in ("backdrop", "fanart", "thumb", "banner", "logo", "clearart", "art", "landscape")):
            return f

    return candidates[0]

def resolve_media_path(raw_path_str: str) -> Path:
    raw_str = raw_path_str.replace("\\", "/")
    p = Path(raw_str)
    if p.exists():
        return p

    parts = [part for part in p.parts if part not in ("/", "\\", "")]
    if not parts:
        return Path("/media")

    mounts = get_container_media_mounts()
    cand_lists = [parts]
    if parts and parts[0].lower() in ("media", "data", "mnt", "srv"):
        cand_lists.append(parts[1:])
    if len(parts) > 2 and parts[0].lower() in ("srv", "mnt"):
        cand_lists.append(parts[2:])

    for plist in cand_lists:
        if not plist:
            continue
        first_norm = clean_key(plist[0])
        for m in mounts:
            m_norm = clean_key(m.name)
            if first_norm == m_norm:
                cand = m.joinpath(*plist[1:])
                if cand.exists() or cand.parent.exists():
                    return cand

            if m.exists() and m.is_dir():
                cand = m.joinpath(*plist)
                if cand.exists() or cand.parent.exists():
                    return cand
                try:
                    for sub in m.iterdir():
                        if sub.is_dir() and clean_key(sub.name) == first_norm:
                            cand = sub.joinpath(*plist[1:])
                            if cand.exists() or cand.parent.exists():
                                return cand
                except Exception:
                    pass

    target_name = parts[-1].lower()
    target_slug = slugify(parts[-1])
    for m in mounts:
        if m.exists() and m.is_dir():
            try:
                for root, dirs, _ in os.walk(m):
                    for d in dirs:
                        if d.lower() == target_name or slugify(d) == target_slug:
                            return Path(root) / d
                    if len(Path(root).relative_to(m).parts) >= 4:
                        dirs.clear()
            except Exception:
                pass

    cand_parts = parts[1:] if (parts and parts[0].lower() == "media") else parts
    return Path("/media").joinpath(*cand_parts)

def get_jellyfin_headers(api_key: str) -> dict:
    clean_key = api_key.strip()
    return {
        "X-Emby-Token": clean_key,
        "X-MediaBrowser-Token": clean_key,
        "Authorization": f'MediaBrowser Token="{clean_key}", Client="ThemeFetcher", Device="MediaServer", DeviceId="theme-fetcher-app", Version="3.9.0"',
        "Accept": "application/json"
    }

def check_jellyfin_has_theme(jf_url: str, api_key: str, jf_raw_id: str) -> Tuple[bool, str]:
    if not jf_url or not api_key or not jf_raw_id:
        return False, ""
    headers = get_jellyfin_headers(api_key)
    try:
        r = requests.get(f"{jf_url}/Items/{jf_raw_id}/ThemeSongs", headers=headers, timeout=4)
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, list) and len(data) > 0:
                t_name = data[0].get("Name") or "Jellyfin Theme"
                return True, t_name
            elif isinstance(data, dict):
                items = data.get("Items", [])
                if items:
                    t_name = items[0].get("Name") or "Jellyfin Theme"
                    return True, t_name
                if data.get("TotalRecordCount", 0) > 0:
                    return True, "Jellyfin Theme"
    except Exception:
        pass
    return False, ""

"""Metadaten-Ermittlung (ThemerrDB / MusicBrainz / Wikidata)"""
import re
import requests

def query_wikidata_by_ids(imdb_id: str = "", tmdb_id: str = "", itype: str = "Film") -> Tuple[str, str]:
    clean_imdb = re.sub(r"[^a-zA-Z0-9]", "", str(imdb_id or ""))
    clean_tmdb = re.sub(r"[^0-9]", "", str(tmdb_id or ""))
    clauses = []
    if clean_imdb:
        clauses.append(f'{{ ?item wdt:P345 "{clean_imdb}". }}')
    if clean_tmdb:
        tmdb_prop = "P4983" if itype in ("Serie", "Series") else "P4947"
        clauses.append(f'{{ ?item wdt:{tmdb_prop} "{clean_tmdb}". }}')
    if not clauses:
        return "", ""
    where_clause = " UNION ".join(clauses)
    sparql = (
        "SELECT ?composerLabel ?origTitle ?enLabel WHERE { "
        + where_clause
        + " OPTIONAL { ?item wdt:P86 ?composer. } "
        + " OPTIONAL { ?item wdt:P1476 ?origTitle. } "
        + ' OPTIONAL { ?item rdfs:label ?enLabel . FILTER(LANG(?enLabel) = "en") } '
        + ' SERVICE wikibase:label { bd:serviceParam wikibase:language "en,de". } '
        + "} LIMIT 3"
    )
    try:
        r = requests.get(
            "https://query.wikidata.org/sparql",
            params={"query": sparql, "format": "json"},
            headers={"User-Agent": "ThemeFetcher/1.6.0", "Accept": "application/sparql-results+json"},
            timeout=4
        )
        if r.status_code == 200:
            bindings = r.json().get("results", {}).get("bindings", [])
            composer = ""
            orig_title = ""
            for b in bindings:
                if not composer and b.get("composerLabel", {}).get("value"):
                    c_val = b["composerLabel"]["value"]
                    if not re.match(r"^Q\d+$", c_val):
                        composer = c_val
                if not orig_title:
                    orig_title = (
                        b.get("origTitle", {}).get("value")
                        or b.get("enLabel", {}).get("value")
                        or ""
                    )
            return composer, orig_title
    except Exception:
        pass
    return "", ""

def query_itunes_and_deezer(search_title: str, composer_hint: str = "", itype: str = "Film") -> Tuple[str, str, str]:
    clean = re.sub(r"[^\w\s\-']", " ", search_title or "").strip()
    if not clean or len(clean) < 2:
        return "", "", ""
    title_words = [w.lower() for w in re.findall(r"\w+", clean) if len(w) >= 3]
    theme_hints = (
        "main title", "main theme", "opening", "theme from", "title theme",
        "end credits", "end title", "intro", "titelmelodie", "prolog", "overture"
    )

    def _score_track(track_name: str, artist_name: str, album_name: str, genre_name: str = "") -> int:
        tl = (track_name or "").lower()
        al = (album_name or "").lower()
        arl = (artist_name or "").lower()
        gl = (genre_name or "").lower()
        if any(bad in tl for bad in ("karaoke", "ringtone", "8-bit", "lullaby", "tribute", "cover", "piano version", "workout")):
            return -100
        if any(bad in al for bad in ("karaoke", "tribute", "ringtone", "lullaby", "made famous by")):
            return -100
        sc = 0
        if "soundtrack" in gl or "soundtrack" in al or "motion picture" in al or "score" in al or "television" in al:
            sc += 35
        if title_words:
            matched_alb = sum(1 for w in title_words if w in al)
            matched_trk = sum(1 for w in title_words if w in tl)
            if matched_alb == 0 and matched_trk == 0:
                return -50
            sc += int((max(matched_alb, matched_trk) / len(title_words)) * 40)
        if composer_hint and composer_hint.lower() in arl:
            sc += 40
        if any(h in tl for h in theme_hints):
            sc += 45
        if "theme" in tl or "title" in tl:
            sc += 20
        return sc

    try:
        term = f"{clean} {composer_hint}".strip() if composer_hint else f"{clean} soundtrack"
        resp = requests.get(
            "https://itunes.apple.com/search",
            params={"term": term, "media": "music", "entity": "song", "limit": "15"},
            timeout=4
        )
        if resp.status_code == 200:
            best_sc = 0
            best_res = None
            for r in resp.json().get("results", []):
                tr = (r.get("trackName") or "").strip()
                ar = (r.get("artistName") or "").strip()
                al = (r.get("collectionName") or "").strip()
                gn = (r.get("primaryGenreName") or "").strip()
                sc = _score_track(tr, ar, al, gn)
                if sc > best_sc and tr and ar:
                    best_sc = sc
                    best_res = (ar, tr, "iTunes/Apple Music")
            if best_res and best_sc >= 35:
                return best_res
    except Exception:
        pass

    try:
        q_dz = f"{clean} {composer_hint}".strip() if composer_hint else f"{clean} soundtrack"
        resp = requests.get(
            "https://api.deezer.com/search",
            params={"q": q_dz, "limit": "15"},
            timeout=4
        )
        if resp.status_code == 200:
            best_sc = 0
            best_res = None
            for r in resp.json().get("data", []):
                tr = (r.get("title") or "").strip()
                ar = (r.get("artist", {}).get("name") or "").strip()
                al = (r.get("album", {}).get("title") or "").strip()
                sc = _score_track(tr, ar, al, "")
                if sc > best_sc and tr and ar:
                    best_sc = sc
                    best_res = (ar, tr, "Deezer")
            if best_res and best_sc >= 35:
                return best_res
    except Exception:
        pass

    return "", "", ""

def discover_soundtrack(title: str, orig: str = "", tmdb_id: str = "", imdb_id: str = "", itype: str = "Film") -> dict:
    info = {"title": "", "composer": "", "source": "", "display": "", "direct_url": "", "resolved_orig_title": "", "v": 48}

    if tmdb_id:
        scope_segment = "tv" if itype in ("Serie", "Series") else "movies"
        try:
            gh_host = "raw.githubusercontent" + ".com"
            t_url = f"https://{gh_host}/LizardByte/Themerr-data/main/{scope_segment}/{tmdb_id}.json"
            t_resp = requests.get(t_url, timeout=3)
            if t_resp.status_code == 200:
                t_data = t_resp.json()
                theme_yt = t_data.get("youtube_theme_url") or t_data.get("youtube")
                if theme_yt and str(theme_yt).startswith("http"):
                    info["direct_url"] = str(theme_yt)
                    info["source"] = "ThemerrDB"
                    info["title"] = "Theme Song"
                    info["display"] = f"{orig or title} (ThemerrDB)"
                    return info
        except Exception:
            pass

    wd_comp = ""
    wd_orig = ""
    if imdb_id or tmdb_id:
        wd_comp, wd_orig = query_wikidata_by_ids(imdb_id=imdb_id, tmdb_id=tmdb_id, itype=itype)
        if wd_orig:
            info["resolved_orig_title"] = wd_orig

    effective_title = orig or info["resolved_orig_title"] or title
    it_artist, it_track, it_src = query_itunes_and_deezer(effective_title, composer_hint=wd_comp, itype=itype)
    if not it_track and title and title.lower() != effective_title.lower():
        it_artist, it_track, it_src = query_itunes_and_deezer(title, composer_hint=wd_comp, itype=itype)

    if it_track and it_artist:
        info["composer"] = it_artist
        info["title"] = it_track
        info["source"] = it_src
        info["display"] = f"{it_artist} - {it_track}"
        return info

    if wd_comp:
        info["composer"] = wd_comp
        info["title"] = "Soundtrack"
        info["source"] = "Wikidata (ID)"
        info["display"] = f"{wd_comp} - Soundtrack"
        return info

    clean = re.sub(r"[^\w\s]", "", effective_title).strip()
    headers = {"User-Agent": "ThemeFetcher/1.6.0"}
    try:
        url = "https://musicbrainz.org/ws/2/release-group"
        p = {"query": f'releasegroup:"{clean}" AND type:soundtrack', "fmt": "json", "limit": "3"}
        r = requests.get(url, headers=headers, params=p, timeout=4)
        if r.status_code == 200:
            rgs = r.json().get("release-groups", [])
            if rgs:
                rg = rgs[0]
                artists = rg.get("artist-credit", [])
                c_name = artists[0].get("name", "") if artists else ""
                info["composer"] = c_name
                info["title"] = "Soundtrack"
                info["source"] = "MusicBrainz"
                info["display"] = f"{c_name} - Soundtrack" if c_name else "Soundtrack"
                return info
    except Exception:
        pass

    try:
        w_url = "https://www.wikidata.org/w/api.php"
        wp = {"action": "wbsearchentities", "search": clean, "language": "en", "format": "json", "limit": "3"}
        wr = requests.get(w_url, params=wp, timeout=3)
        if wr.status_code == 200:
            for ent in wr.json().get("search", []):
                e_id = ent.get("id")
                if e_id:
                    cp = {"action": "wbgetclaims", "entity": e_id, "property": "P86", "format": "json"}
                    cr = requests.get(w_url, params=cp, timeout=3)
                    if cr.status_code == 200:
                        cl = cr.json().get("claims", {}).get("P86", [])
                        if cl:
                            comp_id = cl[0].get("mainsnak", {}).get("datavalue", {}).get("value", {}).get("id")
                            if comp_id:
                                lp = {"action": "wbgetentities", "ids": comp_id, "props": "labels", "languages": "en,de", "format": "json"}
                                lr = requests.get(w_url, params=lp, timeout=3)
                                if lr.status_code == 200:
                                    labels = lr.json().get("entities", {}).get(comp_id, {}).get("labels", {})
                                    lbl = labels.get("en", {}).get("value") or labels.get("de", {}).get("value")
                                    if lbl:
                                        info["composer"] = lbl
                                        info["title"] = "Soundtrack"
                                        info["source"] = "Wikidata"
                                        info["display"] = f"{lbl} - Soundtrack"
                                        return info
    except Exception:
        pass

    return info

def discover_soundtrack_info(item: dict) -> dict:
    state = load_state()
    cache = state.setdefault("soundtrack_cache", {})
    item_id = item.get("id", "")
    cached = cache.get(item_id)
    if cached and cached.get("v") == 48:
        if cached.get("resolved_orig_title") and item_id in state.get("items", {}) and not state["items"][item_id].get("original_title"):
            state["items"][item_id]["original_title"] = cached["resolved_orig_title"]
            save_state(state)
        return cached
    info = discover_soundtrack(
        item.get("title", ""),
        item.get("original_title", ""),
        item.get("tmdb_id", ""),
        imdb_id=item.get("imdb_id", ""),
        itype=item.get("type", "Film")
    )
    cache[item_id] = info
    if info.get("resolved_orig_title") and item_id in state.get("items", {}) and not state["items"][item_id].get("original_title"):
        state["items"][item_id]["original_title"] = info["resolved_orig_title"]
    save_state(state)
    return info

def check_item_theme(it: dict, existing: Optional[dict] = None, cfg: Optional[dict] = None) -> Tuple[bool, str, Optional[Path]]:
    existing = existing or {}
    candidates = []

    if it.get("dir"):
        p_dir = Path(it["dir"])
        if p_dir.is_file() or str(p_dir).lower().endswith(tuple(VIDEO_EXTS)):
            p_dir = p_dir.parent
        candidates.append(p_dir)
        candidates.append(resolve_media_path(str(p_dir)))

    raw_p = it.get("raw_path") or existing.get("raw_path")
    if raw_p:
        resolved = resolve_media_path(raw_p)
        if resolved.is_file() or str(resolved).lower().endswith(tuple(VIDEO_EXTS)):
            resolved = resolved.parent
        candidates.append(resolved)

    seen = set()
    for d in candidates:
        if not d:
            continue
        d_str = str(d)
        if d_str in seen:
            continue
        seen.add(d_str)

        if not d.exists():
            continue

        theme_file = find_theme_file_in_dir(d)
        if theme_file:
            if theme_file.name.lower() != "theme.mp3":
                standard_mp3 = d / "theme.mp3"
                if not standard_mp3.exists():
                    try:
                        shutil.copy2(theme_file, standard_mp3)
                        theme_file = standard_mp3
                    except Exception:
                        pass
            it["dir"] = str(d)
            return True, str(d), theme_file

    item_id = it.get("id") or existing.get("id")
    if item_id:
        old_local_dir = LOCAL_THEMES_DIR / item_id
        old_local_file = old_local_dir / "theme.mp3"
        if old_local_file.exists():
            real_media_dir = candidates[0] if (candidates and candidates[0].exists()) else None
            if real_media_dir and real_media_dir.is_dir():
                target_mp3 = real_media_dir / "theme.mp3"
                try:
                    shutil.move(str(old_local_file), str(target_mp3))
                    shutil.rmtree(str(old_local_dir), ignore_errors=True)
                    it["dir"] = str(real_media_dir)
                    return True, str(real_media_dir), target_mp3
                except Exception as e:
                    print(f"[Migration Warnung] {e}")

    title_raw = it.get("title", "").strip().lower()
    title_slug = slugify(title_raw)
    for mount in get_container_media_mounts():
        if mount.exists() and len(title_slug) >= 3:
            try:
                for root, dirs, _ in os.walk(mount):
                    for d in dirs:
                        d_lower = d.lower()
                        d_slug = slugify(d)
                        if d_lower in ("ac3", "dts", "sample", "subs", "extrafanart"):
                            continue
                        if d_lower == title_raw or d_slug == title_slug or (len(title_slug) >= 6 and title_slug in d_slug):
                            cand_dir = Path(root) / d
                            theme_file = find_theme_file_in_dir(cand_dir)
                            if theme_file:
                                it["dir"] = str(cand_dir)
                                return True, str(cand_dir), theme_file
                    if len(Path(root).relative_to(mount).parts) >= 4:
                        dirs.clear()
            except Exception:
                pass

    if cfg and it.get("source") == "Jellyfin" and it.get("jf_raw_id") and cfg.get("jellyfin_url"):
        has_jf_theme, t_name = check_jellyfin_has_theme(cfg["jellyfin_url"], cfg.get("jellyfin_api_key", ""), it["jf_raw_id"])
        if has_jf_theme:
            default_dir = str(it.get("dir") or (candidates[0] if candidates else "/media"))
            it["video_title"] = t_name
            return True, default_dir, None

    default_dir = str(candidates[0] if (candidates and candidates[0].exists()) else (it.get("dir") or "/media"))
    return False, default_dir, None

def find_jellyfin_boxset_dir(title: str, jf_meta_base: str) -> Optional[Path]:
    base = Path(jf_meta_base)
    if not base.exists():
        return None
    target_slug = slugify(title)
    try:
        for p in base.rglob("*"):
            if p.is_dir() and slugify(p.name) == target_slug:
                if any(x in str(p).lower() for x in ("boxset", "collection", "metadata")):
                    return p
    except Exception:
        pass
    return None

def sync_collection_theme(item: dict, mp3_path: Path, jf_meta_base: str):
    if item.get("type") != "Collection" or not mp3_path or not mp3_path.exists():
        return
    jf_dir = find_jellyfin_boxset_dir(item["title"], jf_meta_base)
    if jf_dir:
        try:
            shutil.copy2(mp3_path, jf_dir / "theme.mp3")
        except Exception as e:
            print(f"[Collection Sync Warnung] {e}")

def fetch_jellyfin_items(url: str, api_key: str, filter_type: Optional[str] = None) -> tuple[List[dict], List[str]]:
    if not url or not api_key:
        return [], []
    headers = get_jellyfin_headers(api_key)
    results = []
    scanned_folders = []
    seen_ids = set()

    type_mapping = {"Film": "Movie", "Serie": "Series", "Collection": "BoxSet"}
    item_types = type_mapping.get(filter_type, "Movie,Series,BoxSet")

    try:
        vf_resp = requests.get(f"{url}/Library/VirtualFolders", headers=headers, params={"api_key": api_key.strip()}, timeout=10)
        if vf_resp.status_code == 200:
            for vf in vf_resp.json():
                name = vf.get("Name", "Unbenannt")
                locations = vf.get("Locations", [])
                loc_txt = ", ".join(locations) if locations else "Standardpfad"
                scanned_folders.append(f"🎬 Jellyfin Library: '{name}' [{loc_txt}]")
    except Exception as e:
        print(f"[Jellyfin VirtualFolders Warnung] {e}")

    try:
        params = {
            "IncludeItemTypes": item_types,
            "Recursive": "true",
            "Fields": "Path,ProductionYear,OriginalTitle,ImageTags,PrimaryImageAspectRatio,ProviderIds,Studios",
            "EnableTotalRecordCount": "true",
            "api_key": api_key.strip()
        }
        resp = requests.get(f"{url}/Items", headers=headers, params=params, timeout=35)
        resp.raise_for_status()

        for item in resp.json().get("Items", []):
            item_type = item.get("Type")
            if item_type not in ("Movie", "Series", "BoxSet"):
                continue
            title = item.get("Name", "Unbekannt")
            clean_id = item["Id"]
            item_id = f"jf_{clean_id}"

            if item_id in seen_ids:
                continue
            seen_ids.add(item_id)

            has_image = bool(item.get("ImageTags", {}).get("Primary"))
            p_ids = item.get("ProviderIds") or {}
            tmdb_id = p_ids.get("Tmdb") or p_ids.get("TmdbCollection")
            imdb_id = p_ids.get("Imdb")
            tvdb_id = p_ids.get("Tvdb")

            studios_list = item.get("Studios") or []
            studio_name = ""
            if studios_list and isinstance(studios_list, list):
                s0 = studios_list[0]
                studio_name = s0.get("Name", "") if isinstance(s0, dict) else str(s0)

            if item_type == "BoxSet":
                if filter_type and filter_type != "Collection":
                    continue
                col_dir = COLLECTIONS_DIR / f"{item_id}_{slugify(title)}"
                col_dir.mkdir(parents=True, exist_ok=True)
                results.append({
                    "id": item_id,
                    "jf_raw_id": clean_id,
                    "source": "Jellyfin",
                    "type": "Collection",
                    "title": title,
                    "original_title": item.get("OriginalTitle") or "",
                    "year": item.get("ProductionYear"),
                    "dir": str(col_dir),
                    "has_poster": has_image,
                    "tmdb_id": tmdb_id,
                    "imdb_id": imdb_id,
                    "tvdb_id": tvdb_id,
                    "studio": studio_name
                })
                continue

            raw_path = item.get("Path")
            if not raw_path:
                continue

            resolved = resolve_media_path(raw_path)
            if item_type == "Movie":
                if resolved.is_file() or resolved.suffix.lower() in VIDEO_EXTS or raw_path.lower().endswith(tuple(VIDEO_EXTS)):
                    target_dir = resolved.parent
                else:
                    target_dir = resolved
            else:
                target_dir = resolved
            itype = "Serie" if item_type == "Series" else "Film"

            if filter_type and itype != filter_type:
                continue

            results.append({
                "id": item_id,
                "jf_raw_id": clean_id,
                "source": "Jellyfin",
                "type": itype,
                "title": title,
                "original_title": item.get("OriginalTitle") or "",
                "year": item.get("ProductionYear"),
                "dir": str(target_dir),
                "raw_path": raw_path,
                "has_poster": has_image,
                "tmdb_id": tmdb_id,
                "imdb_id": imdb_id,
                "tvdb_id": tvdb_id,
                "studio": studio_name
            })
    except Exception as e:
        print(f"[Jellyfin Fetch Fehler] {e}")
        scanned_folders.append(f"❌ Jellyfin Fetch Error: {e}")

    return results, scanned_folders

def fetch_plex_items(url: str, token: str, filter_type: Optional[str] = None) -> tuple[List[dict], List[str]]:
    if not url or not token:
        return [], []
    headers = {"X-Plex-Token": token, "Accept": "application/json"}
    results = []
    scanned_folders = []
    try:
        sec_resp = requests.get(f"{url}/library/sections", headers=headers, timeout=10)
        sec_resp.raise_for_status()
        data = sec_resp.json().get("MediaContainer", {})

        for directory in data.get("Directory", []):
            sec_id = directory.get("key")
            sec_type = directory.get("type")
            sec_title = directory.get("title", "Library")
            if sec_type not in ("movie", "show"):
                continue

            scanned_folders.append(f"🍿 Plex Library: '{sec_title}' ({sec_type})")
            items_resp = requests.get(f"{url}/library/sections/{sec_id}/all?includeGuids=1", headers=headers, timeout=25)
            items_data = items_resp.json().get("MediaContainer", {})

            for video in items_data.get("Metadata", []):
                rkey = video.get("ratingKey")
                vtype = "Film" if sec_type == "movie" else "Serie"
                if filter_type and vtype != filter_type:
                    continue

                vtitle = video.get("title", "Unbekannt")
                thumb = video.get("thumb")

                tmdb_id = ""
                imdb_id = ""
                tvdb_id = ""
                for g_obj in (video.get("Guid") or []):
                    g_val = str(g_obj.get("id") or "")
                    if g_val.startswith("imdb://"):
                        imdb_id = g_val.split("imdb://", 1)[1].split("?")[0]
                    elif g_val.startswith("tmdb://"):
                        tmdb_id = g_val.split("tmdb://", 1)[1].split("?")[0]
                    elif g_val.startswith("tvdb://"):
                        tvdb_id = g_val.split("tvdb://", 1)[1].split("?")[0]
                if not imdb_id and not tmdb_id:
                    legacy_guid = str(video.get("guid") or "")
                    m_imdb = re.search(r"imdb://(tt\d+)", legacy_guid)
                    m_tmdb = re.search(r"themoviedb://(\d+)", legacy_guid)
                    if m_imdb:
                        imdb_id = m_imdb.group(1)
                    if m_tmdb:
                        tmdb_id = m_tmdb.group(1)

                media_parts = video.get("Media", [{}])[0].get("Part", [{}])
                file_path = media_parts[0].get("file") if media_parts else None
                if not file_path:
                    continue

                resolved = resolve_media_path(file_path)
                if vtype == "Film":
                    if resolved.is_file() or resolved.suffix.lower() in VIDEO_EXTS or file_path.lower().endswith(tuple(VIDEO_EXTS)):
                        p = resolved.parent
                    else:
                        p = resolved
                else:
                    p = resolved

                results.append({
                    "id": f"plex_{rkey}",
                    "plex_thumb": thumb,
                    "source": "Plex",
                    "type": vtype,
                    "title": vtitle,
                    "original_title": video.get("originalTitle", ""),
                    "year": video.get("year"),
                    "dir": str(p),
                    "raw_path": file_path,
                    "has_poster": bool(thumb),
                    "tmdb_id": tmdb_id,
                    "imdb_id": imdb_id,
                    "tvdb_id": tvdb_id
                })

            if not filter_type or filter_type == "Collection":
                try:
                    col_resp = requests.get(f"{url}/library/sections/{sec_id}/collections", headers=headers, timeout=15)
                    for col in col_resp.json().get("MediaContainer", {}).get("Metadata", []):
                        rkey = col.get("ratingKey")
                        ctitle = col.get("title", "Collection")
                        cid = f"plex_col_{rkey}"
                        cdir = COLLECTIONS_DIR / f"{cid}_{slugify(ctitle)}"
                        cdir.mkdir(parents=True, exist_ok=True)
                        results.append({
                            "id": cid,
                            "plex_thumb": col.get("thumb"),
                            "source": "Plex",
                            "type": "Collection",
                            "title": ctitle,
                            "original_title": "",
                            "year": col.get("maxYear") or col.get("minYear"),
                            "dir": str(cdir),
                            "has_poster": bool(col.get("thumb"))
                        })
                except Exception:
                    pass

    except Exception as e:
        print(f"[Plex Fehler] {e}")
    return results, scanned_folders

def build_search_queries(item: dict) -> List[str]:
    title = item["title"].strip()
    year = item.get("year")
    itype = item["type"]
    studio = (item.get("studio") or "").strip()
    queries = []

    st_info = discover_soundtrack_info(item)
    orig = (item.get("original_title") or st_info.get("resolved_orig_title") or "").strip()
    primary = orig if orig else title
    has_distinct_orig = bool(orig and orig.lower() != title.lower())

    composer = st_info.get("composer", "")
    exact_song = (st_info.get("title") or "").strip()
    direct_url = st_info.get("direct_url", "")
    is_generic_song = exact_song.lower() in ("", "soundtrack", "theme song", "titelmusik")

    if direct_url:
        queries.append(direct_url)

    if composer and not is_generic_song:
        queries.append(f"ytsearch10:{composer} {exact_song} {primary} Official Soundtrack")
        queries.append(f"ytsearch8:{composer} {primary} {exact_song} Official Audio")
    elif composer:
        queries.append(f"ytsearch10:{composer} {primary} Official Soundtrack Score")
        queries.append(f"ytsearch8:{composer} {primary} Main Theme Score")
        if has_distinct_orig:
            queries.append(f"ytsearch8:{composer} {title} Official Soundtrack Score")
    elif not is_generic_song:
        queries.append(f"ytsearch10:{primary} {exact_song} Soundtrack")

    if itype == "Serie":
        queries.append(f"ytsearch10:{primary} Opening Theme Song Official")
        queries.append(f"ytsearch8:{primary} TV Theme Song Official")
        queries.append(f"ytsearch8:{title} Intro Titelmelodie Soundtrack")
    elif itype == "Collection":
        clean_prim = re.sub(r"\b(collection|reihe|sammlung|filmreihe)\b", "", primary, flags=re.IGNORECASE).strip()
        queries.append(f"ytsearch10:{clean_prim or primary} Main Theme Soundtrack Score")
        if has_distinct_orig:
            clean_de = re.sub(r"\b(collection|reihe|sammlung|filmreihe)\b", "", title, flags=re.IGNORECASE).strip()
            queries.append(f"ytsearch8:{clean_de or title} Main Theme Score")
    else:
        is_classic = False
        try:
            if year and int(str(year)[:4]) < 1995:
                is_classic = True
        except Exception:
            pass

        if is_classic:
            queries.append(f"ytsearch10:Theme from {primary} {year or ''}".strip())
            queries.append(f"ytsearch10:{primary} Main Title {year or ''}".strip())
            queries.append(f"ytsearch8:{primary} Opening Credits Theme")

        if studio:
            queries.append(f"ytsearch10:{primary} {studio} Official Soundtrack Score")
            queries.append(f"ytsearch8:{primary} {year or ''} {studio} Score")
        queries.append(f"ytsearch10:{primary} {year or ''} Official Soundtrack Score")
        queries.append(f"ytsearch8:{primary} Main Title Theme Score")

        if has_distinct_orig:
            if studio:
                queries.append(f"ytsearch8:{title} {studio} Official Soundtrack Score")
            queries.append(f"ytsearch8:{title} {year or ''} Official Soundtrack Score")
            queries.append(f"ytsearch8:{title} Soundtrack Score")

    return queries

def search_archive_org(query_text: str, blacklist: List[str], min_dur: int, max_dur: int) -> List[dict]:
    q_clean = re.sub(r"[^\w\s\-']", " ", query_text or "").strip()
    if not q_clean:
        return []
    candidates = []
    try:
        adv_url = "https://archive.org/advancedsearch.php"
        params = {
            "q": f'({q_clean}) AND mediatype:(audio)',
            "fl[]": ["identifier", "title", "creator"],
            "rows": 6,
            "output": "json"
        }
        resp = requests.get(adv_url, params=params, timeout=6)
        if resp.status_code != 200:
            return []
        docs = resp.json().get("response", {}).get("docs", [])
        for doc in docs[:5]:
            ident = doc.get("identifier")
            if not ident:
                continue
            doc_title = doc.get("title") or ident
            if isinstance(doc_title, list):
                doc_title = doc_title[0]
            creator = doc.get("creator") or "Internet Archive"
            if isinstance(creator, list):
                creator = creator[0]
            if EXCLUDE_PATTERN.search(str(doc_title).lower()):
                continue
            try:
                meta_resp = requests.get(f"https://archive.org/metadata/{ident}/files", timeout=5)
                if meta_resp.status_code != 200:
                    continue
                files = meta_resp.json().get("result", [])
                best_file = None
                for f in files:
                    fname = f.get("name", "")
                    if not fname.lower().endswith((".mp3", ".ogg", ".m4a", ".flac")):
                        continue
                    if fname.lower().endswith("_64kb.mp3"):
                        continue
                    try:
                        dur = int(float(f.get("length") or 0))
                    except Exception:
                        dur = 0
                    if dur and (dur < min_dur or dur > max_dur):
                        continue
                    if EXCLUDE_PATTERN.search(fname.lower()):
                        continue
                    f_title = f.get("title") or fname.rsplit(".", 1)[0]
                    score = 20
                    if fname.lower().endswith(".mp3"):
                        score += 10
                    if any(t in (str(f_title) + " " + str(doc_title)).lower() for t in ("theme", "main title", "soundtrack", "score", "opening")):
                        score += 30
                    best_file = {
                        "id": f"ia_{ident}_{hashlib.md5(fname.encode('utf-8')).hexdigest()[:8]}",
                        "url": f"https://archive.org/download/{ident}/{quote(fname)}",
                        "title": f"{doc_title} - {f_title}" if str(f_title).lower() not in str(doc_title).lower() else str(doc_title),
                        "duration": dur,
                        "uploader": str(creator),
                        "source": "Archive.org",
                        "score": score
                    }
                    if best_file["id"] not in blacklist and best_file["url"] not in blacklist:
                        candidates.append(best_file)
                        break
            except Exception:
                continue
    except Exception:
        pass
    candidates.sort(key=lambda c: c.get("score", 0), reverse=True)
    return candidates

def find_all_candidates(search_expr: str, blacklist: List[str], min_dur: int, max_dur: int, orig_title: str = "", local_title: str = "") -> List[dict]:
    cmd = [
        "yt-dlp",
        search_expr,
        "--dump-json",
        "--flat-playlist",
        "--no-warnings"
    ]
    candidates = []
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        lines = res.stdout.strip().splitlines()
        for line in lines:
            if not line:
                continue
            try:
                entry = json.loads(line)
            except Exception:
                continue
            vid_id = entry.get("id", "")
            vid_title = entry.get("title", "")
            duration = entry.get("duration") or 0
            uploader = entry.get("uploader") or entry.get("channel") or ""
            raw_url = entry.get("webpage_url") or entry.get("url") or ""
            if vid_id and (not raw_url or not raw_url.startswith("http")):
                url = f"https://www.youtube.com/watch?v={vid_id}"
            elif raw_url.startswith("http"):
                url = raw_url
            elif raw_url:
                url = f"https://www.youtube.com/watch?v={raw_url}"
            else:
                url = f"https://www.youtube.com/watch?v={vid_id}" if vid_id else ""
            lower_title = vid_title.lower()
            lower_uploader = (uploader or "").lower()

            if not url or vid_id in blacklist:
                continue
            if duration and (duration < min_dur or duration > max_dur):
                continue
            check_title = lower_title
            for t_ignore in (orig_title, local_title):
                t_clean = (t_ignore or "").strip().lower()
                if len(t_clean) >= 3:
                    check_title = check_title.replace(t_clean, " ")
            if EXCLUDE_PATTERN.search(check_title):
                continue
            if "- topic" not in lower_uploader and BAD_CHANNEL_PATTERN.search(lower_uploader):
                continue

            score = 0
            if any(good in lower_uploader for good in GOOD_CHANNELS):
                score += 50
            if "- topic" in lower_uploader:
                score += 100
            if any(term in lower_title for term in ("official soundtrack", "official audio", "soundtrack score", "main title", "main theme", "opening theme", "end credits", "ost")):
                score += 35
            if "score" in lower_title:
                score += 15
            if orig_title and len(orig_title.strip()) >= 3 and orig_title.strip().lower() in lower_title:
                score += 40
            elif local_title and len(local_title.strip()) >= 3 and local_title.strip().lower() in lower_title:
                score += 20

            src_label = "SoundCloud" if ("soundcloud.com" in url.lower() or search_expr.startswith("scsearch")) else "YouTube"
            candidates.append({
                "id": vid_id or url,
                "url": url,
                "title": vid_title,
                "duration": int(round(duration)) if duration else 0,
                "uploader": uploader,
                "source": src_label,
                "score": score
            })
    except Exception:
        pass
    candidates.sort(key=lambda c: c.get("score", 0), reverse=True)
    return candidates


def parse_time_to_sec(val: Union[str, int, float]) -> float:
    if isinstance(val, (int, float)):
        return max(0.0, float(val))
    s = str(val or "").strip()
    if not s:
        return 0.0
    if ":" not in s and s.count(".") >= 2:
        s = s.replace(".", ":")
    if ":" in s:
        parts = [p for p in s.split(":") if p.strip() != ""]
        try:
            nums = [float(p.strip().replace(",", ".")) for p in parts]
            if len(nums) == 2:
                return max(0.0, nums[0] * 60.0 + nums[1])
            if len(nums) == 3:
                return max(0.0, nums[0] * 3600.0 + nums[1] * 60.0 + nums[2])
        except Exception:
            return 0.0
    try:
        return max(0.0, float(s.replace(",", ".")))
    except Exception:
        return 0.0


def format_hms(sec: float) -> str:
    total = max(0, int(round(sec)))
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def find_item_video_file(item: dict) -> Optional[Path]:
    candidates = []
    raw_p = item.get("raw_path")
    if raw_p:
        for p_cand in (Path(raw_p), resolve_media_path(raw_p)):
            if p_cand.exists() and p_cand.is_file() and p_cand.suffix.lower() in VIDEO_EXTS:
                return p_cand

    item_dir = Path(item.get("dir", ""))
    if item_dir.exists() and item_dir.is_file() and item_dir.suffix.lower() in VIDEO_EXTS:
        return item_dir

    search_dirs = []
    if item_dir.exists() and item_dir.is_dir():
        search_dirs.append(item_dir)
    elif raw_p:
        rp = resolve_media_path(raw_p)
        if rp.exists() and rp.is_dir():
            search_dirs.append(rp)

    for sdir in search_dirs:
        try:
            for root, dirs, files in os.walk(sdir):
                rel_depth = len(Path(root).relative_to(sdir).parts)
                if rel_depth > 2:
                    dirs[:] = []
                    continue
                for fn in sorted(files):
                    fp = Path(root) / fn
                    if fp.suffix.lower() in VIDEO_EXTS:
                        candidates.append(fp)
        except Exception:
            pass

    if not candidates:
        return None

    non_sample = [c for c in candidates if not any(w in c.name.lower() for w in ("sample", "trailer", "extras", "featurette"))]
    pool = non_sample if non_sample else candidates

    if item.get("type") == "Serie":
        pool.sort(key=lambda p: str(p).lower())
        return pool[0]

    pool.sort(key=lambda p: p.stat().st_size if p.exists() else 0, reverse=True)
    return pool[0]


def probe_video_chapters_and_duration(video_path: Path) -> dict:
    duration = 0.0
    chapters = []
    try:
        cmd = [
            "ffprobe", "-v", "quiet",
            "-print_format", "json",
            "-show_format", "-show_chapters",
            str(video_path)
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        if res.returncode == 0 and res.stdout.strip():
            data = json.loads(res.stdout)
            fmt = data.get("format", {})
            duration = float(fmt.get("duration") or 0.0)
            for idx, ch in enumerate(data.get("chapters", []), 1):
                st = float(ch.get("start_time") or 0.0)
                en = float(ch.get("end_time") or st)
                ch_dur = max(15, min(180, int(round(en - st)))) if en > st else 60
                tags = ch.get("tags") or {}
                ch_title = (tags.get("title") or f"Kapitel {idx}").strip()
                chapters.append({
                    "title": ch_title,
                    "start": round(st, 1),
                    "start_str": format_hms(st),
                    "duration": ch_dur
                })
    except Exception as e:
        print(f"[FFprobe Warnung bei {video_path.name}] {e}")

    return {"duration": int(round(duration)), "duration_str": format_hms(duration), "chapters": chapters}

def post_process_audio(input_file: Path, output_file: Path, duration: int, fade: bool = True):
    temp_processed = input_file.parent / f"processed_{input_file.name}"
    
    af_filter = []
    if fade:
        af_filter.append("afade=t=in:ss=0:d=1.5")
        if duration and duration > 6:
            out_start = max(1.0, duration - 3.0)
            af_filter.append(f"afade=t=out:st={out_start}:d=3.0")

    af_arg = ",".join(af_filter) if af_filter else "anull"
    cmd = ["ffmpeg", "-y", "-i", str(input_file), "-c:a", "libmp3lame", "-b:a", "192k", "-af", af_arg, str(temp_processed)]

    try:
        subprocess.run(cmd, capture_output=True, timeout=30)
        if temp_processed.exists() and temp_processed.stat().st_size > 1024:
            if output_file.exists():
                output_file.unlink()
            temp_processed.rename(output_file)
            input_file.unlink(missing_ok=True)
            return True
    except Exception as e:
        print(f"[FFmpeg Filter Warnung] {e}")

    if input_file.exists():
        if output_file.exists():
            output_file.unlink()
        input_file.rename(output_file)
    return True

def search_and_download(item: dict, custom_query_or_url: Optional[str] = None, custom_title: Optional[str] = None, blacklist: List[str] = None, min_dur: int = 25, max_dur: int = 270, jf_meta_base: str = "/jellyfin-metadata", fade: bool = True) -> dict:
    global scan_progress
    item_id = item["id"]
    blacklist = blacklist or []

    target_dir = Path(item["dir"])
    if target_dir.is_file() or str(target_dir).lower().endswith(tuple(VIDEO_EXTS)):
        target_dir = target_dir.parent

    if not target_dir.exists():
        raw_p = item.get("raw_path") or str(target_dir)
        resolved = resolve_media_path(raw_p)
        if resolved.is_file() or str(resolved).lower().endswith(tuple(VIDEO_EXTS)):
            resolved = resolved.parent
        if resolved.exists():
            target_dir = resolved
            item["dir"] = str(resolved)

    if not target_dir.exists():
        scan_progress["item_status"][item_id] = {"status": "failed", "percent": 100, "step": "Ordner nicht gefunden"}
        return {"ok": False, "msg": f"Medienordner existiert nicht auf Festplatte: {target_dir}"}

    try:
        test_write = target_dir / ".theme_test_write"
        test_write.write_text("ok")
        test_write.unlink()
    except Exception as e:
        scan_progress["item_status"][item_id] = {"status": "failed", "percent": 100, "step": "Schreibschutz"}
        return {"ok": False, "msg": f"Keine Schreibrechte im Medienordner {target_dir}: {e}"}

    output_mp3 = target_dir / "theme.mp3"
    temp_template = str(target_dir / "theme_temp.%(ext)s")

    for old_tmp in target_dir.glob("theme_temp.*"):
        old_tmp.unlink(missing_ok=True)

    is_direct_url = custom_query_or_url and (
        custom_query_or_url.startswith("http://") or custom_query_or_url.startswith("https://")
    )

    candidates = []
    if is_direct_url:
        cand_title = (custom_title or "").strip()
        if not cand_title:
            try:
                t_res = subprocess.run(["yt-dlp", "--print", "title", custom_query_or_url], capture_output=True, text=True, timeout=12)
                if t_res.returncode == 0 and t_res.stdout.strip():
                    cand_title = t_res.stdout.strip()
            except Exception:
                pass
        if not cand_title:
            cand_title = "Theme Music"
        candidates = [{"url": custom_query_or_url, "title": cand_title, "id": custom_query_or_url, "duration": 180}]
    else:
        scan_progress["item_status"][item_id] = {"status": "searching", "percent": 20, "step": "Searching soundtrack..."}
        if custom_query_or_url:
            q_txt = custom_query_or_url.strip()
            search_list = [
                f"ytsearch10:{q_txt} Soundtrack Score",
                f"ytsearch8:{q_txt}",
                f"scsearch6:{q_txt}"
            ]
        else:
            search_list = build_search_queries(item)
            prim_q = (item.get("original_title") or item.get("title") or "").strip()
            if prim_q:
                search_list.append(f"scsearch6:{prim_q} Theme")
                search_list.append(f"scsearch5:{prim_q} Soundtrack")
        for expr in search_list:
            cands = find_all_candidates(expr, blacklist, min_dur, max_dur, orig_title=item.get("original_title", ""), local_title=item.get("title", ""))
            if cands:
                candidates.extend(cands)
                if len(candidates) >= 5:
                    break
        if len(candidates) < 2:
            ia_q = custom_query_or_url.strip() if custom_query_or_url else (item.get("original_title") or item.get("title") or "").strip()
            if ia_q:
                ia_cands = search_archive_org(ia_q, blacklist, min_dur, max_dur)
                candidates.extend(ia_cands)

    if not candidates:
        scan_progress["item_status"][item_id] = {"status": "failed", "percent": 100, "step": "No soundtrack found"}
        return {"ok": False, "msg": "No clean theme music found (only trailers/scenes or no matches)"}

    last_err = ""
    for idx, chosen_video in enumerate(candidates, 1):
        scan_progress["item_status"][item_id] = {
            "status": "downloading",
            "percent": int(30 + (idx / len(candidates)) * 40),
            "step": f"Downloading ({idx}/{len(candidates)}): {chosen_video['title'][:35]}..."
        }

        base_dl_args = [
            "yt-dlp",
            "-x",
            "--audio-format", "mp3",
            "--audio-quality", "192K",
            "--no-playlist",
            "--no-warnings",
            "--no-check-certificates",
            "--socket-timeout", "20",
        ]
        dl_attempts = [
            base_dl_args + ["-f", "ba/b", "-o", temp_template, chosen_video["url"]],
            base_dl_args + ["-f", "bestaudio/best", "--extractor-args", "youtube:player_client=tv,ios,web_safari,mweb", "-o", temp_template, chosen_video["url"]],
            base_dl_args + ["--extractor-args", "youtube:player_client=default,-android_sdkless", "-o", temp_template, chosen_video["url"]],
        ]
        try:
            if scan_progress.get("total") == 1:
                scan_progress["percent"] = int(30 + (idx / len(candidates)) * 40)
                scan_progress["current_step"] = f"Lade ({idx}/{len(candidates)}): {chosen_video['title'][:35]}..."
            res = None
            c_url = chosen_video["url"]
            direct_dl_ok = False
            if c_url.lower().endswith((".mp3", ".ogg", ".m4a", ".flac", ".wav")) or "archive.org/download/" in c_url.lower():
                try:
                    ext = Path(c_url.split("?")[0]).suffix.lower() or ".mp3"
                    raw_tmp = target_dir / f"theme_temp_raw{ext}"
                    r_dl = requests.get(c_url, stream=True, timeout=30, headers={"User-Agent": "ThemeFetcher/1.0"})
                    if r_dl.status_code == 200:
                        with open(raw_tmp, "wb") as f_out:
                            for chunk in r_dl.iter_content(chunk_size=65536):
                                if chunk:
                                    f_out.write(chunk)
                        if raw_tmp.exists() and raw_tmp.stat().st_size > 1024:
                            if ext == ".mp3":
                                raw_tmp.rename(target_dir / "theme_temp.mp3")
                            else:
                                subprocess.run(["ffmpeg", "-y", "-i", str(raw_tmp), "-c:a", "libmp3lame", "-b:a", "192k", str(target_dir / "theme_temp.mp3")], capture_output=True, timeout=30)
                                raw_tmp.unlink(missing_ok=True)
                            if (target_dir / "theme_temp.mp3").exists():
                                direct_dl_ok = True
                except Exception:
                    pass
            if not direct_dl_ok:
                for dl_cmd in dl_attempts:
                    for old_tmp in target_dir.glob("theme_temp.*"):
                        old_tmp.unlink(missing_ok=True)
                    res = subprocess.run(dl_cmd, capture_output=True, text=True, timeout=45)
                    if res.returncode == 0 and (target_dir / "theme_temp.mp3").exists():
                        break
            if direct_dl_ok:
                class _DummyRes:
                    returncode = 0
                    stderr = ""
                res = _DummyRes()
            if not res or res.returncode != 0:
                err_line = res.stderr.strip().splitlines()[-1] if (res and res.stderr) else "Error"
                last_err = err_line[:80]
                blacklist.append(chosen_video["id"])
                continue

            downloaded = target_dir / "theme_temp.mp3"
            if downloaded.exists() and downloaded.stat().st_size > 1024:
                scan_progress["item_status"][item_id] = {"status": "processing", "percent": 85, "step": "Mastering audio (Fade-in/out)..."}
                if scan_progress.get("total") == 1:
                    scan_progress["percent"] = 85
                    scan_progress["current_step"] = "Mastering Audio (Fade & Lautstärke)..."

                post_process_audio(downloaded, output_mp3, chosen_video.get("duration", 180), fade=fade)
                sync_collection_theme(item, output_mp3, jf_meta_base)

                scan_progress["item_status"][item_id] = {"status": "done", "percent": 100, "step": "Successfully downloaded!"}
                return {
                    "ok": True,
                    "video_id": chosen_video["id"],
                    "video_title": chosen_video["title"]
                }
        except Exception as e:
            last_err = str(e)
            continue

    scan_progress["item_status"][item_id] = {"status": "failed", "percent": 100, "step": f"Error: {last_err[:40]}"}
    return {"ok": False, "msg": f"All candidates failed ({last_err[:60]})"}

def run_scan(scope: str = "all"):
    global scan_progress, stop_requested
    if scan_progress["is_running"]:
        return

    stop_requested = False
    scan_progress["is_running"] = True
    scan_progress["is_finished"] = False
    scan_progress["action_type"] = "scan"
    scan_progress["run_id"] = f"scan_{int(time.time())}"
    cfg = load_config()
    scope_key = "all_media" if scope == "all" else ("movies_plural" if scope in ("Movie", "Film") else ("shows_plural" if scope in ("Serie", "Series") else "collections_plural"))
    scope_name = get_t(cfg, scope_key)
    scan_progress["current_step"] = get_t(cfg, "scanning", scope=scope_name)
    scan_progress["processed"] = 0
    scan_progress["total"] = 0
    scan_progress["percent"] = 0
    scan_progress["new_downloaded"] = 0
    scan_progress["failed"] = 0

    try:
        cfg = load_config()
        state = load_state()

        filter_type = None if scope == "all" else scope

        raw_items = []
        all_scanned_folders = []
        jf_slugs = set()

        if cfg.get("jellyfin_url") and cfg.get("jellyfin_api_key"):
            scan_progress["current_step"] = get_t(cfg, "fetching_jf", scope=scope_name)
            jf_items, jf_folders = fetch_jellyfin_items(cfg.get("jellyfin_url", ""), cfg.get("jellyfin_api_key", ""), filter_type=filter_type)
            raw_items.extend(jf_items)
            all_scanned_folders.extend(jf_folders)
            for it in jf_items:
                jf_slugs.add(f"{slugify(it['title'])}_{it.get('year') or ''}")
                jf_slugs.add(slugify(it["title"]))
                if it.get("dir"):
                    jf_slugs.add(it["dir"])

        if cfg.get("plex_url") and cfg.get("plex_token"):
            scan_progress["current_step"] = get_t(cfg, "fetching_plex", scope=scope_name)
            plex_items, plex_folders = fetch_plex_items(cfg.get("plex_url", ""), cfg.get("plex_token", ""), filter_type=filter_type)
            raw_items.extend(plex_items)
            all_scanned_folders.extend(plex_folders)
            for it in plex_items:
                jf_slugs.add(f"{slugify(it['title'])}_{it.get('year') or ''}")
                jf_slugs.add(slugify(it["title"]))
                if it.get("dir"):
                    jf_slugs.add(it["dir"])

        current_state_items = {}
        for it in raw_items:
            current_state_items[it["id"]] = it

        unified_items = {}
        source_prio = {"Jellyfin": 3, "Plex": 2}

        existing_other = {}
        existing_same = {}
        for k, v in state.get("items", {}).items():
            if scope != "all" and v.get("type") != scope:
                existing_other[k] = v
            else:
                existing_same[k] = v

        for it in current_state_items.values():
            it_type = it.get("type", "Film")
            it_title_slug = slugify(it.get("title", ""))
            it_year = it.get("year") or ""
            unique_key = f"{it_type}_{it_title_slug}_{it_year}"

            existing = existing_same.get(it["id"]) or existing_same.get(unique_key) or {}
            
            merged = {**existing, **it}
            merged["dir"] = it["dir"]
            merged["raw_path"] = it.get("raw_path", "")
            unified_items[unique_key] = merged

        items_to_process = list(unified_items.values())
        if scope != "all":
            items_to_process = [it for it in items_to_process if it.get("type") == scope]

        total_items = len(items_to_process)
        scan_progress["total"] = total_items
        jf_meta = cfg.get("jf_metadata_dir", "/jellyfin-metadata")
        fresh_category_items = {}

        for idx, it in enumerate(items_to_process, 1):
            if stop_requested:
                scan_progress["current_step"] = get_t(cfg, "scan_cancelled")
                break

            item_id = it["id"]
            scan_progress["processed"] = idx
            scan_progress["percent"] = int((idx / max(1, total_items)) * 100)
            scan_progress["current_item_title"] = f"{it['title']}"
            scan_progress["current_item_id"] = item_id

            existing = existing_same.get(item_id, {})
            if it.get("dir") and any(bad in it["dir"].lower() for bad in ("ac3", "dts", "sample", "subs")):
                it["dir"] = str(resolve_media_path(it.get("raw_path") or it["dir"]))
            if existing.get("dir") and any(bad in existing["dir"].lower() for bad in ("ac3", "dts", "sample", "subs")):
                existing["dir"] = str(resolve_media_path(it.get("raw_path") or existing["dir"]))

            theme_exists, actual_dir, mp3_file = check_item_theme(it, existing, cfg)
            it["dir"] = actual_dir

            if theme_exists and it.get("type") == "Collection" and mp3_file:
                sync_collection_theme(it, mp3_file, jf_meta)

            if theme_exists:
                status_txt = it.get("video_title") or existing.get("video_title") or (mp3_file.name if mp3_file else "Present")
                scan_progress["item_status"][item_id] = {"status": "ok", "percent": 100, "step": "Present"}
            else:
                prev_status = existing.get("status", "")
                status_txt = prev_status if prev_status and prev_status not in ("Vorhanden", "Present") else "Missing"
                scan_progress["item_status"][item_id] = {"status": "missing", "percent": 0, "step": "Missing"}

            record = {
                **existing,
                **it,
                "has_theme": theme_exists,
                "status": status_txt
            }
            if existing.get("manual_orig_title") and existing.get("original_title"):
                record["original_title"] = existing["original_title"]
                record["manual_orig_title"] = True
            fresh_category_items[item_id] = record

        if not stop_requested:
            state["items"] = deduplicate_items_dict({**existing_other, **fresh_category_items})

        if scope == "all":
            state["folders"] = all_scanned_folders

        save_state(state)
        if not stop_requested:
            scan_progress["current_step"] = get_t(cfg, "scan_complete", count=total_items, scope=scope_name)
    except Exception as e:
        scan_progress["current_step"] = get_t(cfg, "scan_error", err=e)
    finally:
        scan_progress["is_running"] = False
        scan_progress["current_item_id"] = ""
        scan_progress["is_finished"] = True
        scan_progress["is_finished"] = True

def run_download_queue(scope: str = "all"):
    global scan_progress, stop_requested
    if scan_progress["is_running"]:
        return

    stop_requested = False
    scan_progress["is_running"] = True
    scan_progress["is_finished"] = False
    scan_progress["action_type"] = "download"
    scan_progress["run_id"] = f"dl_{int(time.time())}"
    scan_progress["current_step"] = "Initializing download queue..."
    scan_progress["processed"] = 0
    scan_progress["percent"] = 0
    scan_progress["new_downloaded"] = 0
    scan_progress["failed"] = 0
    scan_progress["queue"] = []
    scan_progress["recent_finished"] = []

    try:
        cfg = load_config()
        state = load_state()
        min_dur = cfg.get("min_duration_sec", 25)
        max_dur = cfg.get("max_duration_sec", 270)
        fade_active = cfg.get("audio_fade", True)
        jf_meta = cfg.get("jf_metadata_dir", "/jellyfin-metadata")

        all_missing = [it for it in state["items"].values() if not it.get("has_theme")]
        if scope != "all":
            missing_items = [it for it in all_missing if it.get("type") == scope]
        else:
            missing_items = all_missing

        total_missing = len(missing_items)
        scan_progress["total"] = total_missing

        if total_missing == 0:
            scan_progress["current_step"] = get_t(cfg, "no_missing")
            return

        scan_progress["queue"] = [it["title"] for it in missing_items]

        for idx, it in enumerate(missing_items, 1):
            if stop_requested:
                scan_progress["current_step"] = get_t(cfg, "download_cancelled")
                break

            item_id = it["id"]
            title = it["title"]
            scan_progress["processed"] = idx
            scan_progress["percent"] = int((idx / total_missing) * 100)
            scan_progress["current_item_title"] = f"{title} ({it.get('type')})"
            scan_progress["current_item_id"] = item_id
            scan_progress["current_step"] = f"Lade ({idx}/{total_missing}): {title}..."

            if scan_progress["queue"]:
                scan_progress["queue"].pop(0)

            bl = state["blacklist"].get(item_id, [])
            dl_res = search_and_download(
                it,
                blacklist=bl,
                min_dur=min_dur,
                max_dur=max_dur,
                jf_meta_base=jf_meta,
                fade=fade_active
            )

            if dl_res["ok"]:
                it["has_theme"] = True
                it["video_id"] = dl_res["video_id"]
                it["video_title"] = dl_res["video_title"]
                it["status"] = dl_res["video_title"] or "Downloaded"
                scan_progress["new_downloaded"] += 1
                scan_progress["recent_finished"].insert(0, {"title": title, "ok": True, "msg": dl_res["video_title"] or "Downloaded"})
            else:
                it["status"] = dl_res["msg"]
                scan_progress["failed"] += 1
                scan_progress["recent_finished"].insert(0, {"title": title, "ok": False, "msg": dl_res["msg"]})

            scan_progress["recent_finished"] = scan_progress["recent_finished"][:8]

            state["items"][item_id] = it
            save_state(state)

        if not stop_requested:
            scan_progress["current_step"] = get_t(cfg, "download_complete", down=scan_progress["new_downloaded"], fail=scan_progress["failed"])
    except Exception as e:
        scan_progress["current_step"] = get_t(cfg, "download_error", err=e)
    finally:
        scan_progress["is_running"] = False
        scan_progress["current_item_id"] = ""
        scan_progress["is_finished"] = True
        scan_progress["is_finished"] = True
        scan_progress["current_item_id"] = ""

@app.get("/poster/{item_id}")
def get_poster(item_id: str):
    state = load_state()
    cfg = load_config()
    item = state["items"].get(item_id)
    if not item:
        raise HTTPException(status_code=404)

    cached_cover = POSTERS_DIR / f"{item_id}.jpg"

    p = item.get("dir", "")
    raw_p = item.get("raw_path", "")
    cover_file = find_local_cover_image(p, title=item.get("title", ""), raw_path_str=raw_p)
    if cover_file and cover_file.exists():
        ext = cover_file.suffix.lower()
        media_type = "image/jpeg"
        if ext == ".png":
            media_type = "image/png"
        elif ext == ".webp":
            media_type = "image/webp"

        try:
            if not cached_cover.exists() or cached_cover.stat().st_size != cover_file.stat().st_size:
                shutil.copyfile(cover_file, cached_cover)
        except Exception:
            pass
        return FileResponse(cover_file, media_type=media_type, headers={"Cache-Control": "public, max-age=604800"})

    if cached_cover.exists() and cached_cover.stat().st_size > 500:
        return FileResponse(cached_cover, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=604800"})

    if item.get("source") == "Jellyfin" and item.get("jf_raw_id") and cfg.get("jellyfin_url"):
        jf_url = clean_url_input(cfg["jellyfin_url"])
        raw_id = item["jf_raw_id"]
        api_key = cfg.get("jellyfin_api_key", "").strip()

        img_headers = {
            "X-Emby-Token": api_key,
            "Authorization": f'MediaBrowser Token="{api_key}", Client="ThemeFetcher", Device="MediaServer", DeviceId="theme-fetcher-app", Version="3.9.0"'
        }

        for img_type in ("Primary", "Thumb", "Backdrop"):
            img_url = f"{jf_url}/Items/{raw_id}/Images/{img_type}"
            try:
                r = requests.get(
                    img_url,
                    headers=img_headers,
                    params={"fillWidth": "300", "quality": "90", "api_key": api_key},
                    timeout=3
                )
                if r.status_code == 200 and len(r.content) > 500:
                    ct = r.headers.get("Content-Type", "image/jpeg")
                    try:
                        cached_cover.write_bytes(r.content)
                    except Exception:
                        pass
                    return Response(content=r.content, media_type=ct, headers={"Cache-Control": "public, max-age=604800"})
            except Exception:
                pass

    if item.get("source") == "Plex" and item.get("plex_thumb") and cfg.get("plex_url"):
        plex_url = clean_url_input(cfg["plex_url"])
        token = cfg.get("plex_token", "").strip()
        try:
            r = requests.get(f"{plex_url}{item['plex_thumb']}", headers={"X-Plex-Token": token}, timeout=3)
            if r.status_code == 200 and len(r.content) > 500:
                ct = r.headers.get("Content-Type", "image/jpeg")
                try:
                    cached_cover.write_bytes(r.content)
                except Exception:
                    pass
                return Response(content=r.content, media_type=ct, headers={"Cache-Control": "public, max-age=604800"})
        except Exception:
            pass

    initial = (item.get("title") or "?")[0].upper()
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="60" height="90" viewBox="0 0 60 90">
        <rect width="100%" height="100%" fill="#262a32" rx="4"/>
        <text x="50%" y="54%" font-family="sans-serif" font-size="24" fill="#7d8590" text-anchor="middle" dominant-baseline="middle">{initial}</text>
    </svg>"""
    return Response(content=svg, media_type="image/svg+xml")

@app.get("/audio/{item_id}")
def stream_audio(item_id: str):
    state = load_state()
    item = state["items"].get(item_id)
    if not item:
        raise HTTPException(status_code=404)

    has_theme, real_dir, mp3_file = check_item_theme(item)
    if not has_theme or not mp3_file or not mp3_file.exists():
        raise HTTPException(status_code=404)

    return FileResponse(mp3_file, media_type="audio/mpeg", headers={"Accept-Ranges": "bytes"})

@app.get("/api/candidate-stream")
def candidate_stream(v: str):
    v = (v or "").strip()
    if not v:
        raise HTTPException(status_code=400, detail="Keine Video-ID angegeben")

    target = v if v.startswith("http") else f"https://www.youtube.com/watch?v={v}"
    preview_dir = Path("/tmp/theme_previews")
    preview_dir.mkdir(parents=True, exist_ok=True)
    safe_key = hashlib.md5(target.encode("utf-8")).hexdigest()[:16]
    preview_mp3 = preview_dir / f"{safe_key}.mp3"

    if preview_mp3.exists() and preview_mp3.stat().st_size > 1024:
        return FileResponse(preview_mp3, media_type="audio/mpeg", headers={"Accept-Ranges": "bytes"})

    try:
        cached_files = sorted(preview_dir.glob("*.mp3"), key=lambda p: p.stat().st_mtime)
        while len(cached_files) > 50:
            oldest = cached_files.pop(0)
            oldest.unlink(missing_ok=True)
    except Exception:
        pass

    out_tpl = str(preview_dir / f"{safe_key}.%(ext)s")
    base_args = [
        "yt-dlp",
        "-x",
        "--audio-format", "mp3",
        "--audio-quality", "128K",
        "--no-playlist",
        "--no-warnings",
        "--no-check-certificates",
        "--socket-timeout", "15",
        "-o", out_tpl
    ]
    attempts = [
        base_args + ["-f", "ba/b", target],
        base_args + ["-f", "bestaudio/best", "--extractor-args", "youtube:player_client=tv,ios,web_safari,mweb", target],
        base_args + ["--extractor-args", "youtube:player_client=default,-android_sdkless", target],
    ]

    if target.lower().endswith((".mp3", ".ogg", ".m4a", ".flac", ".wav")) or "archive.org/download/" in target.lower():
        try:
            ext = Path(target.split("?")[0]).suffix.lower() or ".mp3"
            raw_prev = preview_dir / f"{safe_key}_raw{ext}"
            r_prev = requests.get(target, stream=True, timeout=20, headers={"User-Agent": "ThemeFetcher/1.0"})
            if r_prev.status_code == 200:
                with open(raw_prev, "wb") as f_out:
                    for chunk in r_prev.iter_content(chunk_size=65536):
                        if chunk:
                            f_out.write(chunk)
                if raw_prev.exists() and raw_prev.stat().st_size > 1024:
                    if ext == ".mp3":
                        raw_prev.rename(preview_mp3)
                    else:
                        subprocess.run(["ffmpeg", "-y", "-i", str(raw_prev), "-c:a", "libmp3lame", "-b:a", "128k", str(preview_mp3)], capture_output=True, timeout=25)
                        raw_prev.unlink(missing_ok=True)
                    if preview_mp3.exists() and preview_mp3.stat().st_size > 1024:
                        return FileResponse(preview_mp3, media_type="audio/mpeg", headers={"Accept-Ranges": "bytes"})
        except Exception as e:
            print(f"[Candidate Direct Stream Fehler bei {target}] {e}")

    for cmd in attempts:
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=35)
            if res.returncode == 0 and preview_mp3.exists() and preview_mp3.stat().st_size > 1024:
                return FileResponse(preview_mp3, media_type="audio/mpeg", headers={"Accept-Ranges": "bytes"})
        except Exception as e:
            print(f"[Candidate Stream Fehler bei {target}] {e}")

    raise HTTPException(status_code=404, detail="Audio-Stream konnte nicht geladen werden")

@app.get("/api/theme-candidates/{item_id}")
def api_theme_candidates(item_id: str, q: Optional[str] = None, source: str = "all"):
    state = load_state()
    cfg = load_config()
    item = state["items"].get(item_id)
    if not item:
        return {"ok": False, "msg": "Eintrag nicht gefunden", "candidates": []}

    blacklist = state.get("blacklist", {}).get(item_id, [])
    min_dur = cfg.get("min_duration_sec", 20)
    max_dur = cfg.get("max_duration_sec", 360)
    src_filter = (source or "all").strip().lower()

    st_info = discover_soundtrack_info(item)
    orig_title = (item.get("original_title") or st_info.get("resolved_orig_title") or "").strip()
    local_title = (item.get("title") or "").strip()
    clean_q = (q or "").strip()

    all_found = []
    seen_ids = set()

    if not clean_q and src_filter in ("all", "youtube") and st_info.get("direct_url"):
        direct_u = st_info["direct_url"]
        seen_ids.add(direct_u)
        all_found.append({
            "id": direct_u,
            "dom_id": "cand_direct",
            "url": direct_u,
            "title": f"🎯 [Offiziell] {st_info.get('display') or 'Theme'}",
            "duration": 180,
            "duration_str": "~03:00",
            "uploader": st_info.get("source", "Community-DB"),
            "source": st_info.get("source", "ThemerrDB")
        })

    if clean_q:
        yt_exprs = [f"ytsearch8:{clean_q} Soundtrack Score", f"ytsearch6:{clean_q}"]
        sc_exprs = [f"scsearch6:{clean_q}"]
        ia_query = clean_q
    else:
        yt_exprs = build_search_queries(item)
        prim_q = orig_title or local_title
        sc_exprs = [f"scsearch6:{prim_q} Theme", f"scsearch5:{prim_q} Soundtrack"] if prim_q else []
        ia_query = prim_q

    if src_filter in ("all", "youtube"):
        for expr in yt_exprs:
            if expr.startswith("http"):
                continue
            cands = find_all_candidates(expr, blacklist, min_dur, max_dur, orig_title=orig_title, local_title=local_title)
            for c in cands:
                cid = c.get("id")
                if cid and cid not in seen_ids:
                    seen_ids.add(cid)
                    dur = c.get("duration") or 0
                    c["duration_str"] = f"{int(dur // 60):02d}:{int(dur % 60):02d}" if dur else "-:--"
                    if not c.get("url") or not str(c["url"]).startswith("http"):
                        c["url"] = f"https://www.youtube.com/watch?v={cid}"
                    all_found.append(c)
            if len(all_found) >= (6 if src_filter == "all" else 8):
                break

    if src_filter in ("all", "soundcloud") and (src_filter == "soundcloud" or len(all_found) < 6 or bool(clean_q)):
        for expr in sc_exprs:
            cands = find_all_candidates(expr, blacklist, min_dur, max_dur, orig_title=orig_title, local_title=local_title)
            for c in cands:
                cid = c.get("id")
                if cid and cid not in seen_ids:
                    seen_ids.add(cid)
                    dur = c.get("duration") or 0
                    c["duration_str"] = f"{int(dur // 60):02d}:{int(dur % 60):02d}" if dur else "-:--"
                    all_found.append(c)
            if len(all_found) >= 10:
                break

    if src_filter in ("all", "archive") and ia_query and (src_filter == "archive" or len(all_found) < 6 or bool(clean_q)):
        ia_cands = search_archive_org(ia_query, blacklist, min_dur, max_dur)
        for c in ia_cands:
            cid = c.get("id")
            if cid and cid not in seen_ids:
                seen_ids.add(cid)
                dur = c.get("duration") or 0
                c["duration_str"] = f"{int(dur // 60):02d}:{int(dur % 60):02d}" if dur else "-:--"
                all_found.append(c)

    for idx_c, c in enumerate(all_found[:12]):
        c["dom_id"] = f"cand_{idx_c}"

    return {
        "ok": True,
        "item_id": item_id,
        "title": local_title,
        "original_title": orig_title,
        "soundtrack_info": st_info,
        "candidates": all_found[:12]
    }


class LocalExtractReq(BaseModel):
    start_sec: Union[str, int, float] = 0
    duration_sec: int = 60


@app.get("/api/local-video-info/{item_id}")
def api_local_video_info(item_id: str):
    state = load_state()
    item = state["items"].get(item_id)
    if not item:
        return {"ok": False, "msg": "Eintrag nicht gefunden"}

    vfile = find_item_video_file(item)
    if not vfile:
        return {"ok": False, "msg": "Keine lokale Videodatei in diesem Ordner gefunden."}

    probe = probe_video_chapters_and_duration(vfile)
    dur = probe["duration"]
    presets = []
    if item.get("type") == "Serie":
        presets.append({"label": "Intro (00:00)", "start": 0, "start_str": "00:00", "duration": min(75, dur or 75)})
        if dur > 180:
            presets.append({"label": "Nach Kaltstart (01:30)", "start": 90, "start_str": "01:30", "duration": 75})
    else:
        presets.append({"label": "Anfang (00:00)", "start": 0, "start_str": "00:00", "duration": min(90, dur or 90)})
        if dur > 300:
            cred_start = max(0, dur - 270)
            presets.append({"label": f"Abspann (~{format_hms(cred_start)})", "start": cred_start, "start_str": format_hms(cred_start), "duration": 90})

    return {
        "ok": True,
        "filename": vfile.name,
        "duration": dur,
        "duration_str": probe["duration_str"],
        "chapters": probe["chapters"][:15],
        "presets": presets
    }


@app.get("/api/local-audio-preview/{item_id}")
def api_local_audio_preview(item_id: str, start: str = "0", duration: int = 60):
    state = load_state()
    item = state["items"].get(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Eintrag nicht gefunden")

    vfile = find_item_video_file(item)
    if not vfile:
        raise HTTPException(status_code=404, detail="Keine lokale Videodatei gefunden")

    start_sec = parse_time_to_sec(start)
    dur_sec = max(10, min(270, int(duration)))

    preview_dir = Path("/tmp/theme_previews")
    preview_dir.mkdir(parents=True, exist_ok=True)
    safe_key = hashlib.md5(f"{vfile}_{start_sec}_{dur_sec}".encode("utf-8")).hexdigest()[:16]
    preview_mp3 = preview_dir / f"loc_{safe_key}.mp3"

    if preview_mp3.exists() and preview_mp3.stat().st_size > 1024:
        return FileResponse(preview_mp3, media_type="audio/mpeg", headers={"Accept-Ranges": "bytes"})

    try:
        cached_files = sorted(preview_dir.glob("*.mp3"), key=lambda p: p.stat().st_mtime)
        while len(cached_files) > 50:
            oldest = cached_files.pop(0)
            oldest.unlink(missing_ok=True)
    except Exception:
        pass

    cmd = [
        "ffmpeg", "-y",
        "-ss", str(start_sec),
        "-i", str(vfile),
        "-t", str(dur_sec),
        "-vn", "-sn", "-dn",
        "-acodec", "libmp3lame",
        "-b:a", "128k",
        str(preview_mp3)
    ]
    err_detail = "Audio-Vorschau konnte nicht extrahiert werden"
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if res.returncode == 0 and preview_mp3.exists() and preview_mp3.stat().st_size > 1024:
            return FileResponse(preview_mp3, media_type="audio/mpeg", headers={"Accept-Ranges": "bytes"})
        if res.stderr:
            last_line = res.stderr.strip().splitlines()[-1]
            err_detail = f"FFmpeg: {last_line[:120]}"
    except subprocess.TimeoutExpired:
        err_detail = "FFmpeg Zeitüberschreitung (>60s) bei dieser Stelle"
    except Exception as e:
        print(f"[Local Preview Fehler bei {vfile.name}] {e}")
        err_detail = str(e)[:120]

    raise HTTPException(status_code=500, detail=err_detail)


@app.post("/api/extract-local-theme/{item_id}")
def api_extract_local_theme(item_id: str, req: LocalExtractReq):
    state = load_state()
    cfg = load_config()
    item = state["items"].get(item_id)
    if not item:
        return {"ok": False, "msg": "Eintrag nicht gefunden"}

    vfile = find_item_video_file(item)
    if not vfile:
        return {"ok": False, "msg": "Keine lokale Videodatei gefunden"}

    target_dir = Path(item.get("dir", ""))
    if target_dir.is_file() or str(target_dir).lower().endswith(tuple(VIDEO_EXTS)):
        target_dir = target_dir.parent
    if not target_dir.exists():
        target_dir = vfile.parent

    try:
        test_write = target_dir / ".theme_test_write"
        test_write.write_text("ok")
        test_write.unlink()
    except Exception as e:
        return {"ok": False, "msg": f"Keine Schreibrechte im Ordner {target_dir}: {e}"}

    start_sec = parse_time_to_sec(req.start_sec)
    dur_sec = max(10, min(270, int(req.duration_sec)))
    temp_mp3 = target_dir / "theme_temp.mp3"
    output_mp3 = target_dir / "theme.mp3"
    temp_mp3.unlink(missing_ok=True)

    cmd = [
        "ffmpeg", "-y",
        "-ss", str(start_sec),
        "-i", str(vfile),
        "-t", str(dur_sec),
        "-vn", "-sn", "-dn",
        "-acodec", "libmp3lame",
        "-b:a", "192k",
        str(temp_mp3)
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        if res.returncode != 0 or not temp_mp3.exists() or temp_mp3.stat().st_size <= 1024:
            temp_mp3.unlink(missing_ok=True)
            return {"ok": False, "msg": "FFmpeg konnte keinen Audiostream extrahieren."}

        post_process_audio(temp_mp3, output_mp3, dur_sec, fade=cfg.get("audio_fade", True))
        sync_collection_theme(item, output_mp3, cfg.get("jf_metadata_dir", "/jellyfin-metadata"))

        v_title = f"Lokal ({vfile.name} @ {format_hms(start_sec)})"
        item["has_theme"] = True
        item["video_id"] = f"local_{int(start_sec)}_{dur_sec}"
        item["video_title"] = v_title
        item["status"] = v_title
        state["items"][item_id] = item
        save_state(state)
        return {"ok": True, "video_title": v_title}
    except Exception as e:
        temp_mp3.unlink(missing_ok=True)
        return {"ok": False, "msg": f"Fehler beim Extrahieren: {e}"}

@app.get("/api/progress")
def get_progress():
    return scan_progress

@app.post("/api/cancel")
def cancel_action():
    global stop_requested, scan_progress
    stop_requested = True
    scan_progress["current_step"] = "Cancelling..."
    return {"ok": True, "msg": "Cancellation requested"}

@app.post("/scan")
def trigger_scan(
    scope: str = Form("all"),
    tab: str = Form("filme"),
    filter_status: str = Form("all"),
    q: str = Form("")
):
    threading.Thread(target=run_scan, kwargs={"scope": scope}, daemon=True).start()
    clean_tab = normalize_tab(tab)
    return RedirectResponse(f"/?tab={clean_tab}&filter_status={filter_status}&q={q}", status_code=303)

@app.post("/download")
def trigger_download(
    scope: str = Form("all"),
    tab: str = Form("filme"),
    filter_status: str = Form("all"),
    q: str = Form("")
):
    threading.Thread(target=run_download_queue, kwargs={"scope": scope}, daemon=True).start()
    clean_tab = normalize_tab(tab)
    return RedirectResponse(f"/?tab={clean_tab}&filter_status={filter_status}&q={q}", status_code=303)

@app.post("/scan-single/{item_id}")
def scan_single(
    item_id: str,
    tab: str = Form("filme"),
    filter_status: str = Form("all"),
    q: str = Form("")
):
    state = load_state()
    cfg = load_config()
    item = state["items"].get(item_id)
    if not item:
        raise HTTPException(status_code=404)

    theme_exists, actual_dir, mp3_file = check_item_theme(item, cfg=cfg)
    item["dir"] = actual_dir
    item["has_theme"] = theme_exists
    if theme_exists:
        item["status"] = item.get("video_title") or (mp3_file.name if mp3_file else "Present")
        if item.get("type") == "Collection" and mp3_file:
            sync_collection_theme(item, mp3_file, cfg.get("jf_metadata_dir", "/jellyfin-metadata"))
    else:
        item["status"] = "Missing"

    state["items"][item_id] = item
    save_state(state)

    clean_tab = normalize_tab(tab)
    return RedirectResponse(f"/?tab={clean_tab}&filter_status={filter_status}&q={q}", status_code=303)

@app.post("/api/download-single/{item_id}")
def api_download_single(
    item_id: str,
    custom_input: str = Form(""),
    custom_title: Optional[str] = Form("")
):
    global scan_progress
    state = load_state()
    cfg = load_config()
    item = state["items"].get(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Item nicht gefunden")

    def worker():
        global scan_progress
        scan_progress["is_running"] = True
        scan_progress["is_finished"] = False
        scan_progress["action_type"] = "download"
        scan_progress["run_id"] = f"single_{int(time.time())}"
        scan_progress["current_step"] = f"Lade Theme: {item.get('title')}..."
        scan_progress["current_item_title"] = item.get("title")
        scan_progress["current_item_id"] = item_id
        scan_progress["percent"] = 25
        scan_progress["total"] = 1
        scan_progress["processed"] = 0
        scan_progress["new_downloaded"] = 0
        scan_progress["failed"] = 0
        scan_progress["queue"] = [item.get("title")]

        try:
            dl_res = search_and_download(
                item,
                custom_query_or_url=custom_input.strip() or None,
                custom_title=custom_title.strip() if custom_title else None,
                blacklist=state["blacklist"].get(item_id, []),
                min_dur=cfg.get("min_duration_sec", 25),
                max_dur=cfg.get("max_duration_sec", 270),
                jf_meta_base=cfg.get("jf_metadata_dir", "/jellyfin-metadata"),
                fade=cfg.get("audio_fade", True)
            )
            st = load_state()
            scan_progress["processed"] = 1
            scan_progress["percent"] = 100
            if dl_res["ok"]:
                item["has_theme"] = True
                item["video_id"] = dl_res["video_id"]
                item["video_title"] = dl_res["video_title"]
                item["status"] = dl_res["video_title"] or "Heruntergeladen"
                scan_progress["new_downloaded"] = 1
                scan_progress["current_step"] = f"Erfolgreich geladen: {item.get('title')}"
                scan_progress["item_status"][item_id] = {"status": "ok", "percent": 100, "step": "Erfolgreich geladen!"}
                scan_progress["last_completed_id"] = item_id
                scan_progress["last_completed_title"] = dl_res.get("video_title") or item.get("title")
            else:
                item["status"] = dl_res["msg"]
                scan_progress["failed"] = 1
                scan_progress["current_step"] = f"Fehlgeschlagen: {dl_res['msg'][:40]}"
                scan_progress["item_status"][item_id] = {"status": "failed", "percent": 100, "step": dl_res["msg"][:30]}
                scan_progress["last_completed_id"] = item_id
                scan_progress["last_completed_title"] = dl_res["msg"][:40]

            st["items"][item_id] = item
            save_state(st)
        except Exception as e:
            scan_progress["processed"] = 1
            scan_progress["failed"] = 1
            scan_progress["percent"] = 100
            scan_progress["current_step"] = f"Fehler: {e}"
            scan_progress["item_status"][item_id] = {"status": "failed", "percent": 100, "step": f"Fehler: {str(e)[:30]}"}
        finally:
            scan_progress["is_running"] = False
            scan_progress["current_item_id"] = ""
            scan_progress["is_finished"] = True

    threading.Thread(target=worker, daemon=True).start()
    return {"ok": True, "msg": "Download im Hintergrund gestartet"}

@app.post("/replace/{item_id}")
def replace_theme(
    item_id: str,
    custom_input: str = Form(""),
    custom_title: Optional[str] = Form(""),
    tab: str = Form("filme"),
    filter_status: str = Form("all"),
    q: str = Form("")
):
    state = load_state()
    cfg = load_config()
    item = state["items"].get(item_id)
    if not item:
        raise HTTPException(status_code=404)

    old_vid = item.get("video_id")
    if old_vid:
        bl = state["blacklist"].setdefault(item_id, [])
        if old_vid not in bl:
            bl.append(old_vid)

    dl_res = search_and_download(
        item,
        custom_query_or_url=custom_input.strip() or None,
        custom_title=custom_title.strip() if custom_title else None,
        blacklist=state["blacklist"].get(item_id, []),
        min_dur=cfg.get("min_duration_sec", 25),
        max_dur=cfg.get("max_duration_sec", 270),
        jf_meta_base=cfg.get("jf_metadata_dir", "/jellyfin-metadata"),
        fade=cfg.get("audio_fade", True)
    )
    if dl_res["ok"]:
        item["has_theme"] = True
        item["video_id"] = dl_res["video_id"]
        item["video_title"] = dl_res["video_title"]
        item["status"] = dl_res["video_title"] or "Heruntergeladen"
    else:
        item["status"] = dl_res["msg"]

    state["items"][item_id] = item
    save_state(state)

    clean_tab = normalize_tab(tab)
    return RedirectResponse(f"/?tab={clean_tab}&filter_status={filter_status}&q={q}", status_code=303)

@app.post("/delete/{item_id}")
def delete_theme(
    item_id: str,
    tab: str = Form("filme"),
    filter_status: str = Form("all"),
    q: str = Form("")
):
    state = load_state()
    item = state["items"].get(item_id)
    if item:
        for p in (Path(item.get("dir", "")) / "theme.mp3", LOCAL_THEMES_DIR / item["id"] / "theme.mp3"):
            p.unlink(missing_ok=True)

        old_vid = item.get("video_id")
        if old_vid:
            state["blacklist"].setdefault(item_id, []).append(old_vid)
        item["has_theme"] = False
        item["status"] = "Deleted (blocked)"
        save_state(state)

    clean_tab = normalize_tab(tab)
    return RedirectResponse(f"/?tab={clean_tab}&filter_status={filter_status}&q={q}", status_code=303)

def test_jellyfin_connection(url: str, api_key: str) -> dict:
    url = clean_url_input(url)
    api_key = (api_key or "").strip()
    if not url:
        return {"ok": False, "msg": "Please enter Jellyfin IP and port (e.g. 192.168.1.50:8096)"}
    if not api_key:
        return {"ok": False, "msg": "Please enter Jellyfin API Key"}

    headers = get_jellyfin_headers(api_key)
    try:
        sys_resp = requests.get(f"{url}/System/Info", headers=headers, timeout=6)
        server_name = "Jellyfin"
        version = ""
        if sys_resp.status_code == 200:
            s_data = sys_resp.json()
            server_name = s_data.get("ServerName", "Jellyfin")
            version = s_data.get("Version", "")

        users_resp = requests.get(f"{url}/Users", headers=headers, params={"api_key": api_key}, timeout=6)
        if users_resp.status_code in (401, 403):
            return {"ok": False, "msg": f"URL reachable, but API key is invalid (HTTP {users_resp.status_code})"}
        users_resp.raise_for_status()
        users = users_resp.json()

        it_resp = requests.get(
            f"{url}/Items",
            headers=headers,
            params={"IncludeItemTypes": "Movie,Series,BoxSet", "Recursive": "true", "Limit": "1", "api_key": api_key},
            timeout=6
        )
        item_count = it_resp.json().get("TotalRecordCount", 0) if it_resp.status_code == 200 else 0

        info_txt = f"Connected to '{server_name}' (v{version}) • {len(users)} users • {item_count} media items found!"
        return {"ok": True, "msg": info_txt}
    except requests.exceptions.ConnectTimeout:
        return {"ok": False, "msg": "Connection timeout. Is Jellyfin running on this IP and port?"}
    except requests.exceptions.ConnectionError:
        return {"ok": False, "msg": "Connection refused. Please verify IP and port (e.g. 192.168.1.50:8096)!"}
    except Exception as e:
        return {"ok": False, "msg": f"Error: {str(e)}"}


def test_plex_connection(url: str, token: str) -> dict:
    url = clean_url_input(url)
    token = (token or "").strip()
    if not url:
        return {"ok": False, "msg": "Please enter Plex IP and port (e.g. 192.168.1.50:32400)"}
    if not token:
        return {"ok": False, "msg": "Please enter Plex Token"}

    headers = {"X-Plex-Token": token, "Accept": "application/json"}
    try:
        resp = requests.get(f"{url}/", headers=headers, timeout=6)
        if resp.status_code in (401, 403):
            return {"ok": False, "msg": "URL reachable, but Plex token is invalid!"}
        resp.raise_for_status()
        data = resp.json().get("MediaContainer", {})
        friendly_name = data.get("friendlyName", "Plex Server")
        version = data.get("version", "")
        return {"ok": True, "msg": f"Connected to '{friendly_name}' (v{version})!"}
    except requests.exceptions.ConnectTimeout:
        return {"ok": False, "msg": "Connection timeout. Is Plex running on this IP and port?"}
    except requests.exceptions.ConnectionError:
        return {"ok": False, "msg": "Connection refused. Please verify IP and port (e.g. 192.168.1.50:32400)!"}
    except Exception as e:
        return {"ok": False, "msg": f"Error: {str(e)}"}


class TestJellyfinReq(BaseModel):
    url: str
    api_key: str

class TestPlexReq(BaseModel):
    url: str
    token: str

@app.post("/api/test-jellyfin")
def api_test_jellyfin(data: TestJellyfinReq):
    return test_jellyfin_connection(data.url, data.api_key)

@app.post("/api/test-plex")
def api_test_plex(data: TestPlexReq):
    return test_plex_connection(data.url, data.token)

class UpdateOrigTitleReq(BaseModel):
    original_title: str = ""

@app.post("/api/update-orig-title/{item_id}")
def api_update_orig_title(item_id: str, data: UpdateOrigTitleReq):
    state = load_state()
    items = state.get("items", {})
    if item_id not in items:
        return {"ok": False, "msg": "Item not found"}
    new_orig = (data.original_title or "").strip()
    if new_orig:
        items[item_id]["original_title"] = new_orig
        items[item_id]["manual_orig_title"] = True
    else:
        items[item_id]["original_title"] = ""
        items[item_id].pop("manual_orig_title", None)
    if "soundtrack_cache" in state and item_id in state["soundtrack_cache"]:
        del state["soundtrack_cache"][item_id]
    save_state(state)
    return {"ok": True, "original_title": new_orig}

@app.get("/set-language")
def set_language(lang: str = "en", tab: str = "movies", filter_status: str = "all", q: str = ""):
    cfg = load_config()
    cfg["ui_language"] = "de" if lang == "de" else "en"
    save_config(cfg)
    clean_tab = normalize_tab(tab)
    return RedirectResponse(f"/?tab={clean_tab}&filter_status={filter_status}&q={q}", status_code=303)

@app.get("/settings", response_class=HTMLResponse)
def get_settings_page():
    cfg = load_config()
    bg_url = cfg.get("custom_bg_url") or "https://images.unsplash.com/photo-1536440136628-849c177e76a1?q=80&w=2025&auto=format&fit=crop"
    return f"""
    <!doctype html>
    <html lang="de">
    <head>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>{get_t(cfg, "settings_title")} • Theme Fetcher</title>
        <style>
            :root {{
                --bg: #07090e;
                --card-bg: rgba(13, 17, 24, 0.65);
                --border: rgba(255, 255, 255, 0.12);
                --text: #f5f7fa;
                --text-muted: #a2acba;
                --primary: #3b82f6;
                --primary-hover: #2563eb;
                --success: #10b981;
                --danger: #ef4444;
            }}
            * {{ box-sizing: border-box; }}
            body {{
                font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
                background:
                    linear-gradient(180deg, rgba(5, 7, 10, 0.35) 0%, rgba(5, 7, 10, 0.65) 100%),
                    url('{bg_url}') center center / cover no-repeat fixed;
                background-color: var(--bg);
                color: var(--text);
                margin: 0 auto;
                padding: 24px;
                max-width: 900px;
                min-height: 100vh;
                text-shadow: 0 1px 3px rgba(0, 0, 0, 0.85);
            }}
            .nav-back {{ margin-bottom: 20px; }}
            .nav-back a {{ color: var(--text-muted); text-decoration: none; font-size: 0.95rem; font-weight: 600; display: inline-flex; align-items: center; gap: 6px; }}
            .nav-back a:hover {{ color: #fff; }}
            h1 {{ margin: 0 0 20px 0; font-size: 1.7rem; }}
            .card {{ background: var(--card-bg); backdrop-filter: blur(14px); -webkit-backdrop-filter: blur(14px); border: 1px solid var(--border); border-radius: 10px; padding: 22px; margin-bottom: 20px; box-shadow: 0 8px 24px rgba(0,0,0,0.35); }}
            .card h2 {{ margin-top: 0; font-size: 1.15rem; border-bottom: 1px solid var(--border); padding-bottom: 8px; display: flex; justify-content: space-between; align-items: center; }}
            .form-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 16px; margin-top: 14px; }}
            .form-group {{ display: flex; flex-direction: column; gap: 6px; }}
            .form-group label {{ font-size: 0.85rem; font-weight: 600; color: var(--text-muted); }}
            .form-group small {{ font-size: 0.78rem; color: #7d8590; }}
            input[type="text"], input[type="number"] {{ background: #1e2126; border: 1px solid #343840; color: #fff; padding: 8px 12px; border-radius: 6px; font-size: 0.9rem; }}
            input[type="text"]:focus, input[type="number"]:focus {{ outline: none; border-color: var(--primary); }}
            .checkbox-group {{ display: flex; align-items: center; gap: 10px; font-size: 0.9rem; margin-top: 6px; }}
            .checkbox-group input {{ width: 18px; height: 18px; cursor: pointer; }}
            button, .btn {{ background: var(--primary); color: white; border: none; padding: 10px 18px; border-radius: 6px; cursor: pointer; font-weight: 600; font-size: 0.95rem; text-decoration: none; display: inline-flex; align-items: center; gap: 6px; }}
            button.test {{ background: #2f3e54; color: #7db2ff; border: 1px solid #415575; font-size: 0.8rem; padding: 6px 12px; }}
            .test-result {{ margin-top: 6px; font-size: 0.85rem; padding: 8px 12px; border-radius: 4px; display: none; }}
            .test-result.ok {{ display: block; background: #133824; color: #5ce69a; border: 1px solid #1f5938; }}
            .test-result.err {{ display: block; background: #421c1c; color: #ff8585; border: 1px solid #6b2d2d; }}
        </style>
    </head>
    <body>
        <div class="nav-back">
            <a href="/">{get_t(cfg, "back_to_lib")}</a>
        </div>
        <h1>⚙️ {get_t(cfg, "settings_title")} <span style="font-size:0.75rem; background:#2b7de9; color:#fff; padding:2px 8px; border-radius:12px; vertical-align:middle; font-weight:600;">v50</span></h1>

        <form method="post" action="/settings">
            <div class="card">
                <h2>
                    <span>{get_t(cfg, "sec_servers")}</span>
                    <div style="display:flex; gap:6px;">
                        <button type="button" class="test" onclick="runTestJellyfin()">{get_t(cfg, "btn_test_jf")}</button>
                        <button type="button" class="test" onclick="runTestPlex()">{get_t(cfg, "btn_test_plex")}</button>
                    </div>
                </h2>
                <div class="form-grid">
                    <div class="form-group">
                        <label>{get_t(cfg, "lbl_jf_url")}</label>
                        <input type="text" id="cfg_jf_url" name="jellyfin_url" value="{cfg.get('jellyfin_url', '')}">
                        <small>{get_t(cfg, "sub_jf_url")}</small>
                    </div>
                    <div class="form-group">
                        <label>{get_t(cfg, "lbl_jf_key")}</label>
                        <input type="text" id="cfg_jf_key" name="jellyfin_api_key" value="{cfg.get('jellyfin_api_key', '')}">
                        <small>{get_t(cfg, "sub_jf_key")}</small>
                    </div>
                    <div id="res_jf" class="test-result" style="grid-column: 1 / -1;"></div>

                    <div class="form-group">
                        <label>{get_t(cfg, "lbl_plex_url")}</label>
                        <input type="text" id="cfg_plex_url" name="plex_url" value="{cfg.get('plex_url', '')}">
                        <small>{get_t(cfg, "sub_plex_url")}</small>
                    </div>
                    <div class="form-group">
                        <label>{get_t(cfg, "lbl_plex_token")}</label>
                        <input type="text" id="cfg_plex_token" name="plex_token" value="{cfg.get('plex_token', '')}">
                        <small>{get_t(cfg, "sub_plex_token")}</small>
                    </div>
                    <div id="res_plex" class="test-result" style="grid-column: 1 / -1;"></div>
                </div>
            </div>

            <div class="card">
                <h2><span>{get_t(cfg, "sec_appearance")}</span></h2>
                <div class="form-grid">
                    <div class="form-group" style="grid-column: 1 / -1;">
                        <label>{get_t(cfg, "lbl_bg_url")}</label>
                        <input type="text" name="custom_bg_url" value="{cfg.get('custom_bg_url', 'https://images.unsplash.com/photo-1536440136628-849c177e76a1?q=80&w=2025&auto=format&fit=crop')}" placeholder="https://...">
                        <small>{get_t(cfg, "sub_bg_url")}</small>
                    </div>
                </div>
            </div>

            <div class="card">
                <h2>{get_t(cfg, "sec_audio")}</h2>
                <div class="form-grid">
                    <div class="form-group">
                        <label>{get_t(cfg, "lbl_min_dur")}</label>
                        <input type="number" name="min_duration_sec" value="{cfg.get('min_duration_sec', 25)}">
                        <small>{get_t(cfg, "sub_min_dur")}</small>
                    </div>
                    <div class="form-group">
                        <label>{get_t(cfg, "lbl_max_dur")}</label>
                        <input type="number" name="max_duration_sec" value="{cfg.get('max_duration_sec', 270)}">
                        <small>{get_t(cfg, "sub_max_dur")}</small>
                    </div>
                    <div class="checkbox-group">
                        <input type="checkbox" id="audio_fade" name="audio_fade" {'checked' if cfg.get('audio_fade', True) else ''}>
                        <label for="audio_fade">{get_t(cfg, "lbl_fade")}</label>
                    </div>
                </div>
            </div>

            <div class="card">
                <h2><span>{get_t(cfg, "sec_lang")}</span></h2>
                <div class="form-grid">
                    <div class="form-group" style="grid-column: 1 / -1;">
                        <label>{get_t(cfg, "lbl_lang")}</label>
                        <select name="ui_language" style="padding: 8px 12px; font-size: 0.95rem; width: 220px;">
                            <option value="de" {'selected' if cfg.get('ui_language', 'de') == 'de' else ''}>🇩🇪 Deutsch (German)</option>
                            <option value="en" {'selected' if cfg.get('ui_language', 'de') == 'en' else ''}>🇬🇧 English</option>
                        </select>
                    </div>
                </div>
            </div>

            <div style="margin-top:20px; display:flex; gap:12px;">
                <button type="submit" style="background:#28a745; font-size:1.05rem; padding:12px 24px;">{get_t(cfg, "btn_save_settings")}</button>
                <a href="/" class="btn" style="background:#2a2e36;">{get_t(cfg, "btn_cancel_settings")}</a>
            </div>
        </form>

        <script>
            async function runTestJellyfin() {{
                const resEl = document.getElementById('res_jf');
                resEl.className = 'test-result';
                resEl.style.display = 'block';
                resEl.innerText = 'Testing connection to Jellyfin...';
                
                const url = document.getElementById('cfg_jf_url').value;
                const apiKey = document.getElementById('cfg_jf_key').value;

                try {{
                    const resp = await fetch('/api/test-jellyfin', {{
                        method: 'POST',
                        headers: {{ 'Content-Type': 'application/json' }},
                        body: JSON.stringify({{ url: url, api_key: apiKey }})
                    }});
                    const rawText = await resp.text();
                    let data;
                    try {{
                        data = JSON.parse(rawText);
                    }} catch (parseErr) {{
                        throw new Error('HTTP ' + resp.status + ': ' + rawText.slice(0, 120));
                    }}
                    resEl.className = 'test-result ' + (data.ok ? 'ok' : 'err');
                    resEl.innerText = (data.ok ? '✓ ' : '✕ ') + data.msg;
                }} catch (e) {{
                    resEl.className = 'test-result err';
                    resEl.innerText = '✕ Request failed: ' + e;
                }}
            }}

            async function runTestPlex() {{
                const resEl = document.getElementById('res_plex');
                resEl.className = 'test-result';
                resEl.style.display = 'block';
                resEl.innerText = 'Testing connection to Plex...';
                
                const url = document.getElementById('cfg_plex_url').value;
                const token = document.getElementById('cfg_plex_token').value;

                try {{
                    const resp = await fetch('/api/test-plex', {{
                        method: 'POST',
                        headers: {{ 'Content-Type': 'application/json' }},
                        body: JSON.stringify({{ url: url, token: token }})
                    }});
                    const rawText = await resp.text();
                    let data;
                    try {{
                        data = JSON.parse(rawText);
                    }} catch (parseErr) {{
                        throw new Error('HTTP ' + resp.status + ': ' + rawText.slice(0, 120));
                    }}
                    resEl.className = 'test-result ' + (data.ok ? 'ok' : 'err');
                    resEl.innerText = (data.ok ? '✓ ' : '✕ ') + data.msg;
                }} catch (e) {{
                    resEl.className = 'test-result err';
                    resEl.innerText = '✕ Request failed: ' + e;
                }}
            }}

        </script>
    </body>
    </html>
    """

@app.post("/settings")
def update_settings(
    jellyfin_url: str = Form(""),
    jellyfin_api_key: str = Form(""),
    plex_url: str = Form(""),
    plex_token: str = Form(""),
    custom_bg_url: str = Form(""),
    min_duration_sec: int = Form(25),
    max_duration_sec: int = Form(270),
    audio_fade: Optional[str] = Form(None),
    ui_language: str = Form("de"),
    scan_interval_hours: int = Form(12)
):
    cfg = load_config()
    cfg["jellyfin_url"] = clean_url_input(jellyfin_url)
    cfg["jellyfin_api_key"] = jellyfin_api_key.strip()
    cfg["plex_url"] = clean_url_input(plex_url)
    cfg["plex_token"] = plex_token.strip()
    if custom_bg_url.strip():
        cfg["custom_bg_url"] = custom_bg_url.strip()
    cfg["min_duration_sec"] = min_duration_sec
    cfg["max_duration_sec"] = max_duration_sec
    cfg["audio_fade"] = bool(audio_fade)
    cfg["ui_language"] = ui_language.strip() or "de"
    cfg["scan_interval_hours"] = scan_interval_hours

    save_config(cfg)
    threading.Thread(target=run_scan, kwargs={"scope": "all"}, daemon=True).start()
    return RedirectResponse("/?settings=saved", status_code=303)

@app.get("/", response_class=HTMLResponse)
def index(q: str = "", filter_status: str = "all", tab: str = "filme", settings: str = ""):
    cfg = load_config()
    bg_url = cfg.get("custom_bg_url") or "https://images.unsplash.com/photo-1536440136628-849c177e76a1?q=80&w=2025&auto=format&fit=crop"
    state = load_state()
    all_items = list(state["items"].values())

    clean_tab = normalize_tab(tab)

    total_filme = sum(1 for i in all_items if i.get("type") == "Film")
    filme_ok = sum(1 for i in all_items if i.get("type") == "Film" and i.get("has_theme"))
    filme_miss = total_filme - filme_ok

    total_serien = sum(1 for i in all_items if i.get("type") == "Serie")
    serien_ok = sum(1 for i in all_items if i.get("type") == "Serie" and i.get("has_theme"))
    serien_miss = total_serien - serien_ok

    total_cols = sum(1 for i in all_items if i.get("type") == "Collection")
    cols_ok = sum(1 for i in all_items if i.get("type") == "Collection" and i.get("has_theme"))
    cols_miss = total_cols - cols_ok

    scanned_folders = state.get("folders", [])

    type_map = {"movies": "Film", "shows": "Serie", "collections": "Collection", "filme": "Film", "serien": "Serie"}
    current_scope = type_map.get(clean_tab, "Film")

    tab_items = [i for i in all_items if i.get("type") == current_scope]
    tab_total = len(tab_items)
    tab_ok = sum(1 for i in tab_items if i.get("has_theme"))
    tab_miss = tab_total - tab_ok

    items = tab_items
    if q:
        items = [
            i for i in items
            if q.lower() in i.get("title", "").lower() or q.lower() in (i.get("original_title") or "").lower() or q.lower() in (st_cache.get(i.get("id", ""), {}).get("resolved_orig_title") or "").lower()
        ]
    if filter_status == "missing":
        items = [i for i in items if not i.get("has_theme")]
    elif filter_status == "ok":
        items = [i for i in items if i.get("has_theme")]

    items.sort(key=lambda x: (x.get("has_theme", False), x.get("title", "").lower()))
    st_cache = state.get("soundtrack_cache", {})

    del_confirm_msg = get_t(cfg, "btn_delete_confirm")
    rows = ""
    for it in items:
        iid = it["id"]
        has_theme = bool(it.get("has_theme"))
        st_hint = ""
        c_info = st_cache.get(iid)
        if c_info and c_info.get("display"):
            st_hint = f"<div style='font-size:0.75rem; color:#7db2ff; margin-top:2px;'>🎯 {c_info['display']} <span style='color:#8b929a;'>({c_info.get('source')})</span></div>"
        orig_val = (it.get("original_title") or (c_info.get("resolved_orig_title") if c_info else "") or "").strip()
        orig_hint = (
            f" <small style='color:#9aa4b2; font-weight:normal;'>[{orig_val}]</small>"
            if orig_val and orig_val.lower() != it["title"].lower()
            else ""
        )

        badge = (
            f'<span class="badge ok">{get_t(cfg, "status_present")}</span>'
            if has_theme
            else f'<span class="badge miss">{get_t(cfg, "status_missing")}</span>'
        )
        player = (
            f'<audio controls preload="none" src="/audio/{iid}?t={int(time.time())}"></audio>'
            if has_theme
            else "-"
        )

        if has_theme:
            v_title = it.get("video_title") or it.get("status") or "theme.mp3"
            if v_title in ("Vorhanden", "Present", "Heruntergeladen", "Downloaded", "Manueller Link"):
                v_title = "theme.mp3"
            sub_info = f"<div style='font-size:0.75rem; color:#5ce69a; margin-top:3px;'>🎵 {v_title}</div>"
        else:
            err_msg = it.get("status") or ""
            if err_msg and err_msg not in ("Fehlt", "Missing", "Vorhanden", "Present"):
                sub_info = f"<div style='font-size:0.75rem; color:#ff8585; margin-top:3px;'>⚠️ {err_msg}</div>"
            else:
                sub_info = ""

        rows += f"""
        <tr id="row_{iid}">
            <td style="width: 50px; padding: 6px;">
                <img src="/poster/{iid}" style="width: 44px; height: 64px; object-fit: cover; border-radius: 4px; display: block;" loading="lazy" alt="Cover">
            </td>
            <td>
                <strong>{it['title']}</strong><span id="orig_wrap_{iid}" data-orig="{html.escape(orig_val, quote=True)}" data-title="{html.escape(it['title'], quote=True)}">{orig_hint}</span><button type="button" onclick="editOrigTitle('{iid}')" title="Originaltitel bearbeiten / Edit original title" style="background:none; border:none; color:#7d8590; cursor:pointer; padding:0 3px; font-size:0.76rem; vertical-align:middle;">✏️</button> <small>({it.get('year') or '-'})</small><br>
                <span class="meta">{it.get('source', 'Jellyfin')} • <code>{it.get('dir') or it.get('path', '')}</code></span>
                {st_hint}
            </td>
            <td style="min-width: 160px;">
                <div id="status_box_{iid}">
                    <div id="status_static_{iid}">
                        {badge}
                        {sub_info}
                    </div>
                    <div id="prog_bar_box_{iid}" style="display:none; margin-top:2px;">
                        <span class="badge" style="background:#2563eb; color:#fff; font-size:0.7rem;">⏳ LÄDT THEME...</span>
                        <div class="mini-bar">
                            <div id="prog_bar_fill_{iid}" class="mini-bar-fill" style="width:0%;"></div>
                        </div>
                        <div id="prog_bar_txt_{iid}" style="color:#7db2ff; font-size:0.72rem; margin-top:3px;">Processing...</div>
                    </div>
                </div>
            </td>
            <td>{player}</td>
            <td style="white-space: nowrap;">
                <div style="display:inline-flex; gap:4px; align-items:center;">
                    <button type="button" class="btn-sm" style="background:#5c3b99;" onclick="openThemeModal('{iid}')" title="{get_t(cfg, 'btn_select_title')}">{get_t(cfg, "btn_select")}</button>
                    <form onsubmit="event.preventDefault(); submitInlineDownload('{iid}', this);" class="inline-form">
                        <input type="text" name="custom_input" placeholder="{get_t(cfg, 'btn_dl_placeholder')}" style="width:115px; font-size:0.8rem; padding:4px 6px;">
                        <button type="submit" class="btn-sm" title="{get_t(cfg, 'btn_dl_title')}">▶️</button>
                    </form>
                    <form method="post" action="/scan-single/{iid}" style="display:inline;" onsubmit="this.querySelector('button').innerText='⏳';">
                        <input type="hidden" name="tab" value="{clean_tab}">
                        <input type="hidden" name="filter_status" value="{filter_status}">
                        <input type="hidden" name="q" value="{q}">
                        <button type="submit" class="btn-sm secondary" title="{get_t(cfg, 'btn_recheck_title')}">🔄</button>
                    </form>
                    <form method="post" action="/delete/{iid}" style="display:inline;" onsubmit="return confirm('{del_confirm_msg}');">
                        <input type="hidden" name="tab" value="{clean_tab}">
                        <input type="hidden" name="filter_status" value="{filter_status}">
                        <input type="hidden" name="q" value="{q}">
                        <button type="submit" class="btn-sm danger" title="{get_t(cfg, 'btn_delete_title')}">✕</button>
                    </form>
                </div>
            </td>
        </tr>
        """

    saved_banner = f'<div class="banner">{get_t(cfg, "settings_saved_banner")}</div>' if settings == "saved" else ""
    folder_list_html = "".join(f"<li style='margin-bottom:6px;'><code>{f}</code></li>" for f in scanned_folders) or "<li>{lib_empty_placeholder}</li>"

    scope_label = "Movies" if current_scope == "Film" else ("TV Shows" if current_scope == "Serie" else "Collections")

    return f"""
    <!doctype html>
    <html lang="de">
    <head>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>Theme Fetcher</title>
        <style>
            :root {{
                --bg: #05070a;
                --card-bg: rgba(10, 14, 22, 0.35);
                --card-hover: rgba(20, 28, 42, 0.55);
                --border: rgba(255, 255, 255, 0.12);
                --text: #ffffff;
                --text-muted: #b4bfce;
                --primary: #3b82f6;
                --primary-hover: #2563eb;
                --danger: #ef4444;
                --danger-hover: #dc2626;
                --success: #10b981;
                --success-bg: rgba(16, 185, 129, 0.28);
                --success-text: #34d399;
                --miss-bg: rgba(239, 68, 68, 0.28);
                --miss-text: #fca5a5;
            }}
            * {{ box-sizing: border-box; }}
            body {{
                font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
                background:
                    linear-gradient(180deg, rgba(5, 7, 10, 0.25) 0%, rgba(5, 7, 10, 0.45) 50%, rgba(5, 7, 10, 0.70) 100%),
                    url('{bg_url}') center center / cover no-repeat fixed;
                background-color: var(--bg);
                color: var(--text);
                margin: 0;
                padding: 24px;
                min-height: 100vh;
                text-shadow: 0 1px 3px rgba(0, 0, 0, 0.85);
            }}
            .header {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; flex-wrap: wrap; gap: 14px; }}
            h1 {{ margin: 0; font-size: 1.6rem; letter-spacing: -0.5px; display: flex; align-items: center; gap: 8px; }}
            .stats {{ color: var(--text-muted); font-size: 0.95rem; margin-top: 4px; }}
            button, .btn {{ background: var(--primary); color: white; border: none; padding: 8px 14px; border-radius: 6px; cursor: pointer; font-weight: 500; font-size: 0.9rem; text-decoration: none; display: inline-flex; align-items: center; gap: 6px; }}
            button:hover, .btn:hover {{ background: var(--primary-hover); }}
            button.secondary, .btn.secondary {{ background: #2a2e36; color: var(--text); }}
            button.secondary:hover, .btn.secondary:hover {{ background: #353b45; }}
            button.success, .btn.success {{ background: var(--success); }}
            button.success:hover, .btn.success:hover {{ background: #218838; }}
            button.danger, .btn.danger {{ background: var(--danger); }}
            button.danger:hover, .btn.danger:hover {{ background: #a82e2e; }}
            .btn-sm {{ padding: 4px 8px; font-size: 0.8rem; border-radius: 4px; }}
            input[type="text"], input[type="number"], select {{ background: #1e2126; border: 1px solid #343840; color: #fff; padding: 7px 10px; border-radius: 6px; font-size: 0.85rem; }}
            input[type="text"]:focus, select:focus {{ outline: none; border-color: var(--primary); }}
            table {{ width: 100%; border-collapse: collapse; background: var(--card-bg); backdrop-filter: blur(6px); -webkit-backdrop-filter: blur(6px); border: 1px solid var(--border); border-radius: 12px; overflow: hidden; margin-top: 14px; box-shadow: 0 12px 40px rgba(0,0,0,0.6); }}
            th, td {{ padding: 10px 14px; border-bottom: 1px solid var(--border); text-align: left; vertical-align: middle; }}
            th {{ background: rgba(10, 14, 20, 0.45); backdrop-filter: blur(8px); -webkit-backdrop-filter: blur(8px); font-size: 0.8rem; text-transform: uppercase; color: var(--text-muted); letter-spacing: 0.5px; }}
            tr:hover td {{ background: var(--card-hover); }}
            .meta {{ font-size: 0.75rem; color: #8b929a; }}
            .badge {{ padding: 3px 8px; border-radius: 4px; font-size: 0.75rem; font-weight: 600; text-transform: uppercase; letter-spacing: 0.5px; display:inline-block; }}
            .badge.ok {{ background: var(--success-bg); color: var(--success-text); }}
            .badge.miss {{ background: var(--miss-bg); color: var(--miss-text); }}
            .inline-form {{ display: inline-flex; gap: 4px; }}
            audio {{ height: 32px; width: 190px; }}
            .banner {{ background: #1d4d32; color: #5ce69a; padding: 10px 16px; border-radius: 6px; margin-bottom: 16px; font-weight: 500; }}
            
            /* HIGH-END PROGRESS & DOWNLOAD BAR */
            @keyframes shimmer {{
                0% {{ background-position: -200% 0; }}
                100% {{ background-position: 200% 0; }}
            }}
            @keyframes pulseBorder {{
                0%, 100% {{ border-color: rgba(59, 130, 246, 0.4); box-shadow: 0 8px 30px rgba(59, 130, 246, 0.25); }}
                50% {{ border-color: rgba(16, 185, 129, 0.6); box-shadow: 0 8px 30px rgba(16, 185, 129, 0.35); }}
            }}
            .progress-card {{
                background: rgba(12, 16, 24, 0.85);
                backdrop-filter: blur(20px);
                -webkit-backdrop-filter: blur(20px);
                border: 1px solid rgba(59, 130, 246, 0.4);
                border-radius: 12px;
                padding: 18px 22px;
                margin-bottom: 20px;
                box-shadow: 0 12px 36px rgba(0,0,0,0.6);
                animation: pulseBorder 4s infinite ease-in-out;
            }}
            .progress-bar-bg {{
                background: #141820;
                height: 14px;
                border-radius: 7px;
                overflow: hidden;
                margin: 12px 0 10px 0;
                border: 1px solid rgba(255, 255, 255, 0.08);
                box-shadow: inset 0 2px 4px rgba(0,0,0,0.5);
            }}
            .progress-bar-fill {{
                background: linear-gradient(90deg, #3b82f6 0%, #06b6d4 50%, #10b981 100%);
                background-size: 200% 100%;
                animation: shimmer 2.5s infinite linear;
                height: 100%;
                width: 0%;
                transition: width 0.4s ease;
                border-radius: 7px;
                box-shadow: 0 0 14px rgba(16, 185, 129, 0.5);
            }}
            .queue-box {{
                background: rgba(10, 14, 20, 0.6);
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 8px;
                padding: 12px;
                margin-top: 14px;
                font-size: 0.85rem;
            }}
            .mini-bar {{
                background: #141820;
                height: 6px;
                border-radius: 3px;
                overflow: hidden;
                margin-top: 6px;
                width: 135px;
                border: 1px solid rgba(255, 255, 255, 0.12);
            }}
            .mini-bar-fill {{
                background: linear-gradient(90deg, #3b82f6, #10b981);
                height: 100%;
                width: 0%;
                transition: width 0.3s;
            }}
            
            /* TABS */
            .tab-nav {{ display: flex; gap: 8px; margin-bottom: 14px; border-bottom: 1px solid var(--border); padding-bottom: 8px; flex-wrap: wrap; }}
            .tab-btn {{ background: transparent; color: var(--text-muted); border: 1px solid transparent; padding: 8px 16px; border-radius: 6px; font-size: 0.95rem; cursor: pointer; text-decoration: none; font-weight: 600; }}
            .tab-btn:hover {{ background: #20242b; color: #fff; }}
            .tab-btn.active {{ background: #2b7de9; color: #fff; }}
            
            /* FILTER PILLS */
            .pill-filter {{ display: flex; gap: 8px; align-items: center; flex-wrap:wrap; }}
            .pill {{ background: #20242b; color: var(--text-muted); border: 1px solid #2d323b; padding: 5px 12px; border-radius: 20px; font-size: 0.85rem; text-decoration: none; font-weight: 500; cursor: pointer; }}
            .pill:hover {{ color: #fff; border-color: #3f4552; }}
            .pill.active {{ background: #2b7de9; color: #fff; border-color: #2b7de9; }}
            .pill.miss.active {{ background: #c93b3b; color: #fff; border-color: #c93b3b; }}
            .pill.ok.active {{ background: #28a745; color: #fff; border-color: #28a745; }}

            /* MODAL DIALOG */
            .modal-backdrop {{ position: fixed; top: 0; left: 0; width: 100%; height: 100%; background: rgba(0, 0, 0, 0.75); display: none; align-items: center; justify-content: center; z-index: 1000; }}
            .modal {{ background: rgba(18, 22, 29, 0.94); backdrop-filter: blur(20px); -webkit-backdrop-filter: blur(20px); border: 1px solid rgba(255, 255, 255, 0.12); border-radius: 12px; width: 92%; max-width: 680px; padding: 24px; box-shadow: 0 16px 40px rgba(0,0,0,0.6); max-height: 90vh; overflow-y: auto; }}
            .modal h2 {{ margin-top: 0; font-size: 1.2rem; border-bottom: 1px solid var(--border); padding-bottom: 10px; display: flex; justify-content: space-between; align-items: center; }}
            .modal-close {{ background: transparent; color: var(--text-muted); border: none; font-size: 1.4rem; cursor: pointer; padding: 0 4px; }}
            .modal-close:hover {{ color: #fff; }}
            .candidate-row {{ background: #121417; border: 1px solid #282d37; border-radius: 6px; padding: 10px 12px; margin-bottom: 10px; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }}
        </style>
    </head>
    <body>
        <div class="header">
            <div>
                <h1>🎵 Theme Fetcher <span style="font-size:0.75rem; background:#2b7de9; color:#fff; padding:2px 8px; border-radius:12px; vertical-align:middle; font-weight:600;">v50</span></h1>
                <div class="stats">{get_t(cfg, "movies")}: {filme_ok}/{total_filme} • {get_t(cfg, "shows")}: {serien_ok}/{total_serien} • {get_t(cfg, "collections")}: {cols_ok}/{total_cols}</div>
            </div>
            <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap;">
                <div style="display:inline-flex; border:1px solid #343840; border-radius:6px; overflow:hidden; margin-right:4px;"><a href="/set-language?lang=en&tab={clean_tab}&filter_status={filter_status}&q={q}" style="padding:6px 10px; font-size:0.8rem; text-decoration:none; font-weight:600; background:{'#2b7de9' if cfg.get('ui_language','en')=='en' else '#1e2126'}; color:#fff;">🇬🇧 EN</a><a href="/set-language?lang=de&tab={clean_tab}&filter_status={filter_status}&q={q}" style="padding:6px 10px; font-size:0.8rem; text-decoration:none; font-weight:600; background:{'#2b7de9' if cfg.get('ui_language','en')=='de' else '#1e2126'}; color:#fff;">🇩🇪 DE</a></div><a href="/settings" class="btn secondary">⚙️ {get_t(cfg, "settings")}</a>

                <form method="post" action="/scan" style="display:inline;">
                    <input type="hidden" name="scope" value="{current_scope}">
                    <input type="hidden" name="tab" value="{clean_tab}">
                    <input type="hidden" name="filter_status" value="{filter_status}">
                    <input type="hidden" name="q" value="{q}">
                    <button type="submit">{get_t(cfg, "scan_only", scope=scope_label)}</button>
                </form>

                <form method="post" action="/scan" style="display:inline;">
                    <input type="hidden" name="scope" value="all">
                    <input type="hidden" name="tab" value="{clean_tab}">
                    <input type="hidden" name="filter_status" value="{filter_status}">
                    <input type="hidden" name="q" value="{q}">
                    <button type="submit" class="secondary">{get_t(cfg, "scan_all")}</button>
                </form>

                <form method="post" action="/download" style="display:inline;">
                    <input type="hidden" name="scope" value="{current_scope}">
                    <input type="hidden" name="tab" value="{clean_tab}">
                    <input type="hidden" name="filter_status" value="{filter_status}">
                    <input type="hidden" name="q" value="{q}">
                    <button type="submit" class="success">{get_t(cfg, "download_missing", scope=scope_label, count=tab_miss)}</button>
                </form>

                <button type="button" id="btnCancel" class="danger" style="display:none;" onclick="cancelRunningAction()">{get_t(cfg, "cancel")}</button>
            </div>
        </div>

        {saved_banner}

        <!-- LIVE FORTSCHRITTS- & WARTESCHLANGEN-KARTE -->
        <div id="progressCard" class="progress-card" style="display:none;">
            <div style="display:flex; justify-content:space-between; align-items:center;">
                <strong id="progStep" style="font-size:1.05rem;">{get_t(cfg, "op_in_progress")}</strong>
                <span id="progCount" style="color:var(--text-muted); font-size:0.95rem; font-weight:600;">0 / 0</span>
            </div>
            <div class="progress-bar-bg">
                <div id="progFill" class="progress-bar-fill"></div>
            </div>
            <div style="display:flex; justify-content:space-between; font-size:0.85rem; color:var(--text-muted);">
                <span id="progItem">{get_t(cfg, "processing")}</span>
                <span>{get_t(cfg, "downloaded_stat")}: <strong id="progDown" style="color:#5ce69a;">0</strong> | {get_t(cfg, "failed_stat")}: <strong id="progFail" style="color:#ff8585;">0</strong></span>
            </div>

            <div id="queueBox" class="queue-box" style="display:none;">
                <div style="font-weight:600; margin-bottom:6px; color:#7db2ff;">{get_t(cfg, "next_in_queue")}</div>
                <div id="queueList" style="color:var(--text-muted); font-size:0.8rem; margin-bottom:10px;">-</div>
                <div style="font-weight:600; margin-bottom:4px; color:#5ce69a;">{get_t(cfg, "recently_finished")}</div>
                <div id="recentList" style="font-size:0.8rem;">-</div>
            </div>
        </div>

        <!-- REITER / TABS -->
        <div class="tab-nav">
            <a href="/?tab=movies&filter_status={filter_status}{f'&q={q}' if q else ''}" class="tab-btn {'active' if clean_tab in ('movies', 'filme') else ''}">🎬 {get_t(cfg, "movies")} ({filme_ok}/{total_filme})</a>
            <a href="/?tab=shows&filter_status={filter_status}{f'&q={q}' if q else ''}" class="tab-btn {'active' if clean_tab in ('shows', 'serien') else ''}">📺 {get_t(cfg, "shows")} ({serien_ok}/{total_serien})</a>
            <a href="/?tab=collections&filter_status={filter_status}{f'&q={q}' if q else ''}" class="tab-btn {'active' if clean_tab=='collections' else ''}">📁 {get_t(cfg, "collections")} ({cols_ok}/{total_cols})</a>
            <a href="/?tab=libraries" class="tab-btn {'active' if clean_tab in ('libraries', 'ordner') else ''}">📂 {get_t(cfg, "libraries")} ({len(scanned_folders)})</a>
        </div>

        {'<!-- ORDNER TAB -->' if clean_tab in ('libraries', 'ordner') else ''}
        <div style="display: {'block' if clean_tab in ('libraries', 'ordner') else 'none'}; background:var(--card-bg); padding:20px; border-radius:8px;">
            <h3 style="margin-top:0;">{get_t(cfg, "lib_title")}</h3>
            <p style="color:var(--text-muted); font-size:0.9rem;">{get_t(cfg, "lib_desc")}</p>
            <ul style="line-height:1.8; font-size:0.95rem;">
                {folder_list_html}
            </ul>
        </div>

        <!-- FILTER-LEISTE & TABELLE -->
        <div style="display: {'none' if clean_tab in ('libraries', 'ordner') else 'block'};">
            <div style="background:var(--card-bg); padding:12px; border-radius:8px; margin-bottom:14px; display:flex; gap:14px; align-items:center; justify-content:space-between; flex-wrap:wrap;">
                
                <div class="pill-filter">
                    <span style="font-size:0.85rem; color:var(--text-muted); margin-right:4px;">{get_t(cfg, "filter_label")}</span>
                    <a href="/?tab={clean_tab}&filter_status=all{f'&q={q}' if q else ''}" class="pill {'active' if filter_status=='all' else ''}">{get_t(cfg, "all_pill", count=tab_total)}</a>
                    <a href="/?tab={clean_tab}&filter_status=missing{f'&q={q}' if q else ''}" class="pill miss {'active' if filter_status=='missing' else ''}">{get_t(cfg, "missing_pill", count=tab_miss)}</a>
                    <a href="/?tab={clean_tab}&filter_status=ok{f'&q={q}' if q else ''}" class="pill ok {'active' if filter_status=='ok' else ''}">{get_t(cfg, "present_pill", count=tab_ok)}</a>
                </div>

                <form method="get" action="/" style="display:flex; gap:6px; align-items:center;">
                    <input type="hidden" name="tab" value="{clean_tab}">
                    <input type="hidden" name="filter_status" value="{filter_status}">
                    <input type="text" name="q" value="{q}" placeholder="{get_t(cfg, 'search_placeholder', scope=scope_label)}" style="width:200px;">
                    <button type="submit" class="btn-sm">{get_t(cfg, "search_btn")}</button>
                    {f'<a href="/?tab={clean_tab}&filter_status={filter_status}" class="btn-sm secondary">✕</a>' if q else ''}
                </form>
            </div>

            <table>
                <thead>
                    <tr>
                        <th style="width:50px;">{get_t(cfg, "th_cover")}</th>
                        <th>{get_t(cfg, "th_title_path")}</th>
                        <th>{get_t(cfg, "th_status")}</th>
                        <th>{get_t(cfg, "th_preview")}</th>
                        <th>{get_t(cfg, "th_actions")}</th>
                    </tr>
                </thead>
                <tbody>{rows or f'<tr><td colspan="5" style="text-align:center; padding:30px; color:var(--text-muted);">{get_t(cfg, "no_entries", scope=scope_label)}</td></tr>'}</tbody>
            </table>
        </div>

        <!-- THEME AUSWAHL-MODAL -->
        <div id="themeModal" class="modal-backdrop">
            <div class="modal">
                <h2>
                    <span id="themeModalTitle">{get_t(cfg, "modal_title", title="")}</span>
                    <button class="modal-close" onclick="closeModal('themeModal')">&times;</button>
                </h2>
                
                <div id="themeMetadataBanner" style="display:none; background:#192636; border:1px solid #2b4566; color:#7db2ff; padding:8px 12px; border-radius:6px; margin: 10px 0; font-size:0.85rem;"></div>

                <div style="display:flex; gap:6px; margin: 12px 0 8px 0; flex-wrap:wrap; align-items:center;">
                    <div style="position:relative; flex:1; min-width:200px; display:flex;">
                        <input type="text" id="themeSearchInput" placeholder="{get_t(cfg, 'modal_search_placeholder')}" style="flex:1; padding-right:28px;" onkeydown="if(event.key==='Enter'){{event.preventDefault(); fetchCandidates(false);}}">
                        <button type="button" onclick="document.getElementById('themeSearchInput').value=''; document.getElementById('themeSearchInput').focus();" title="Eingabefeld leeren" style="position:absolute; right:4px; top:50%; transform:translateY(-50%); background:transparent; border:none; color:#8b929a; cursor:pointer; font-size:0.9rem; padding:2px 6px;">✕</button>
                    </div>
                    <select id="themeSourceSelect" onchange="fetchCandidates(false)" style="padding:7px 10px; font-size:0.85rem; background:#1c2028; color:#e4e6eb; border:1px solid #323846; border-radius:6px;">
                        <option value="all">🌐 Alle (YT + SC + Archive)</option>
                        <option value="youtube">▶ YouTube</option>
                        <option value="soundcloud">☁️ SoundCloud</option>
                        <option value="archive">🏛️ Archive.org</option>
                    </select>
                    <button type="button" class="btn-sm" onclick="fetchCandidates(false)">{get_t(cfg, "modal_search_btn")}</button>
                </div>
                <div id="themeQuickChips" style="display:none; gap:6px; flex-wrap:wrap; margin-bottom:12px;"></div>

                <div id="themeModalLoading" style="padding:25px; text-align:center; color:var(--text-muted);">
                    Suche Soundtrack-Kandidaten auf YouTube, SoundCloud & Archive.org...
                </div>

                <div id="themeModalList" style="display:none;"></div>

                <div style="margin-top:16px; border-top:1px solid #2b2f38; padding-top:12px;">
                    <button type="button" class="btn-sm secondary" onclick="toggleLocalExtractBox()" style="width:100%; text-align:left; display:flex; justify-content:space-between; align-items:center; padding:8px 12px;">
                        <span>🎞️ Aus lokaler Videodatei extrahieren (Fallback)</span>
                        <span id="localExtractChevron">▼</span>
                    </button>
                    <div id="localExtractBox" style="display:none; margin-top:10px; background:#14171c; border:1px solid #2b2f38; border-radius:6px; padding:12px;">
                        <div id="localExtractStatus" style="font-size:0.82rem; color:#8b929a;">Lade Video-Informationen...</div>
                        <div id="localExtractControls" style="display:none; margin-top:10px;">
                            <div id="localExtractPresets" style="display:flex; gap:6px; flex-wrap:wrap; margin-bottom:10px;"></div>
                            <div style="display:flex; gap:8px; flex-wrap:wrap; align-items:flex-end;">
                                <div>
                                    <label style="display:block; font-size:0.75rem; color:#8b929a; margin-bottom:3px;">Startzeit (MM:SS / HH:MM:SS)</label>
                                    <input type="text" id="localStartInput" value="00:00" style="width:120px; padding:5px 8px;" onkeydown="if(event.key==='Enter'){{event.preventDefault(); previewLocalAudio();}}">
                                </div>
                                <div>
                                    <label style="display:block; font-size:0.75rem; color:#8b929a; margin-bottom:3px;">Länge (Sek.)</label>
                                    <input type="number" id="localDurInput" value="60" min="10" max="270" style="width:80px; padding:5px 8px;" onkeydown="if(event.key==='Enter'){{event.preventDefault(); previewLocalAudio();}}">
                                </div>
                                <button type="button" class="btn-sm" id="btnPreviewLocalExtract" onclick="previewLocalAudio()" style="padding:6px 12px;">▶ Vorhören</button>
                                <button type="button" class="btn-sm success" id="btnSaveLocalExtract" onclick="saveLocalAudio()" style="padding:6px 12px;">✓ Als theme.mp3 speichern</button>
                            </div>
                            <div id="localPreviewStatus" style="display:none; font-size:0.78rem; margin-top:8px;"></div>
                            <div id="localAudioWrap" style="display:none; margin-top:8px;">
                                <audio id="localExtractAudio" controls style="width:100%; height:34px;"></audio>
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        </div>

        <script>
            let currentModalItemId = null;

            // Audio-Autostopp & 50% Standard-Lautstärke
            document.addEventListener('play', function(e){{
                e.target.volume = 0.5; // Angenehme Standard-Lautstärke
                var audios = document.getElementsByTagName('audio');
                for(var i = 0, len = audios.length; i < len; i++){{
                    if(audios[i] != e.target){{
                        audios[i].pause();
                    }}
                }}
            }}, true);

            function formatTimeSec(sec) {{
                if (isNaN(sec) || sec < 0) return '00:00';
                const m = Math.floor(sec / 60);
                const s = Math.floor(sec % 60);
                return (m < 10 ? '0' : '') + m + ':' + (s < 10 ? '0' : '') + s;
            }}

            function togglePlay(id) {{
                const audio = document.getElementById('audio_' + id);
                const btn = document.getElementById('btn_play_' + id);
                if (!audio) return;
                if (audio.paused) {{
                    audio.volume = 0.5;
                    document.querySelectorAll('audio').forEach(a => {{ if (a !== audio) a.pause(); }});
                    document.querySelectorAll('[id^="btn_play_"]').forEach(b => {{ b.innerText = '▶'; }});
                    if (btn) btn.innerText = '⏳';
                    audio.play().then(() => {{
                        if (btn) btn.innerText = '⏸';
                    }}).catch(e => {{
                        console.error('Audio Play Error:', e);
                        if (btn) {{
                            btn.innerText = '⚠️';
                            btn.title = 'Audio-Stream nicht verfügbar. Klicke rechts auf "Auf YouTube öffnen" oder wähle einen anderen Treffer!';
                        }}
                    }});
                }} else {{
                    audio.pause();
                    if (btn) btn.innerText = '▶';
                }}
            }}

            function seekMid(id) {{
                const audio = document.getElementById('audio_' + id);
                if (!audio) return;
                if (audio.duration && !isNaN(audio.duration) && audio.duration > 0) {{
                    audio.currentTime = audio.duration / 2;
                }} else {{
                    audio.currentTime = 45;
                }}
                if (audio.paused) {{
                    togglePlay(id);
                }}
            }}

            function onSeekInput(id) {{
                const audio = document.getElementById('audio_' + id);
                const slider = document.getElementById('seek_' + id);
                if (!audio || !slider) return;
                if (audio.duration && !isNaN(audio.duration)) {{
                    audio.currentTime = (slider.value / 100) * audio.duration;
                }}
            }}

            function updateSeek(id) {{
                const audio = document.getElementById('audio_' + id);
                const slider = document.getElementById('seek_' + id);
                const timeSpan = document.getElementById('time_' + id);
                const btn = document.getElementById('btn_play_' + id);
                if (!audio || !slider) return;

                if (audio.paused && btn && btn.innerText !== '▶') {{
                    btn.innerText = '▶';
                }} else if (!audio.paused && btn && btn.innerText !== '⏸') {{
                    btn.innerText = '⏸';
                }}

                if (audio.duration && !isNaN(audio.duration) && audio.duration > 0) {{
                    slider.value = (audio.currentTime / audio.duration) * 100;
                    if (timeSpan) {{
                        timeSpan.innerText = formatTimeSec(audio.currentTime) + ' / ' + formatTimeSec(audio.duration);
                    }}
                }}
            }}

            function initSeek(id) {{
                const audio = document.getElementById('audio_' + id);
                const timeSpan = document.getElementById('time_' + id);
                if (audio && timeSpan && audio.duration && !isNaN(audio.duration)) {{
                    timeSpan.innerText = '00:00 / ' + formatTimeSec(audio.duration);
                }}
            }}

            async function toggleLocalExtractBox() {{
                const box = document.getElementById('localExtractBox');
                const chev = document.getElementById('localExtractChevron');
                if (!box) return;
                if (box.style.display === 'none') {{
                    box.style.display = 'block';
                    if (chev) chev.innerText = '▲';
                    await loadLocalVideoInfo();
                }} else {{
                    box.style.display = 'none';
                    if (chev) chev.innerText = '▼';
                }}
            }}

            async function loadLocalVideoInfo() {{
                const statusEl = document.getElementById('localExtractStatus');
                const ctrlEl = document.getElementById('localExtractControls');
                const presetsEl = document.getElementById('localExtractPresets');
                if (!statusEl || !currentModalItemId) return;
                statusEl.innerText = 'Analysiere lokale Videodatei (Kapitel & Dauer)...';
                ctrlEl.style.display = 'none';
                try {{
                    const resp = await fetch('/api/local-video-info/' + currentModalItemId);
                    const data = await resp.json();
                    if (!data.ok) {{
                        statusEl.innerHTML = '<span style="color:#ff8585;">' + (data.msg || 'Nicht verfügbar') + '</span>';
                        return;
                    }}
                    statusEl.innerHTML = '📄 <strong>' + data.filename + '</strong> <span style="color:#8b929a;">(Dauer: ' + data.duration_str + ')</span>';
                    ctrlEl.style.display = 'block';
                    const chips = [];
                    (data.chapters || []).forEach(ch => {{
                        chips.push({{ label: '📌 ' + ch.title + ' (' + ch.start_str + ')', start_str: ch.start_str, duration: ch.duration }});
                    }});
                    (data.presets || []).forEach(pr => {{
                        chips.push({{ label: '⏱ ' + pr.label, start_str: pr.start_str, duration: pr.duration }});
                    }});
                    presetsEl.innerHTML = chips.map(c =>
                        `<button type="button" class="btn-sm secondary" style="font-size:0.74rem; padding:3px 8px;" onclick="selectLocalPreset('${{c.start_str}}', ${{c.duration}})">${{c.label}}</button>`
                    ).join('');
                    if (chips.length > 0) {{
                        document.getElementById('localStartInput').value = chips[0].start_str;
                        document.getElementById('localDurInput').value = chips[0].duration;
                    }}
                }} catch (e) {{
                    statusEl.innerHTML = '<span style="color:#ff8585;">Fehler: ' + e + '</span>';
                }}
            }}

            function selectLocalPreset(startStr, dur) {{
                document.getElementById('localStartInput').value = startStr;
                document.getElementById('localDurInput').value = dur;
                previewLocalAudio();
            }}

            async function previewLocalAudio() {{
                const startVal = document.getElementById('localStartInput').value.trim() || '00:00';
                const durRaw = parseInt(document.getElementById('localDurInput').value || '60', 10);
                const durVal = isNaN(durRaw) ? 60 : Math.max(10, Math.min(270, durRaw));
                const wrap = document.getElementById('localAudioWrap');
                const audio = document.getElementById('localExtractAudio');
                const btn = document.getElementById('btnPreviewLocalExtract');
                const stEl = document.getElementById('localPreviewStatus');
                if (!wrap || !audio) return;

                if (btn) {{ btn.disabled = true; btn.innerText = '⏳ Lädt...'; }}
                if (stEl) {{
                    stEl.style.display = 'block';
                    stEl.style.color = '#7db2ff';
                    stEl.innerText = '⏳ Extrahiere Vorschau ab ' + startVal + ' (' + durVal + 's)...';
                }}
                audio.pause();
                const previewUrl = '/api/local-audio-preview/' + currentModalItemId + '?start=' + encodeURIComponent(startVal) + '&duration=' + durVal + '&t=' + Date.now();
                try {{
                    const resp = await fetch(previewUrl);
                    if (!resp.ok) {{
                        let errMsg = 'HTTP ' + resp.status;
                        try {{
                            const errJson = await resp.json();
                            if (errJson && errJson.detail) errMsg = errJson.detail;
                        }} catch (ignore) {{}}
                        if (stEl) {{
                            stEl.style.display = 'block';
                            stEl.style.color = '#ff8585';
                            stEl.innerText = '⚠️ ' + errMsg;
                        }}
                        return;
                    }}
                    const blob = await resp.blob();
                    if (audio.dataset.blobUrl) {{
                        try {{ URL.revokeObjectURL(audio.dataset.blobUrl); }} catch (ignore) {{}}
                    }}
                    const objUrl = URL.createObjectURL(blob);
                    audio.dataset.blobUrl = objUrl;
                    wrap.style.display = 'block';
                    audio.src = objUrl;
                    audio.load();
                    audio.volume = 0.5;
                    if (stEl) {{
                        stEl.style.display = 'block';
                        stEl.style.color = '#5ce69a';
                        stEl.innerText = '▶ Vorschau ab ' + startVal + ' (' + durVal + 's)';
                    }}
                    audio.play().catch(e => console.error('Local Preview Error:', e));
                }} catch (e) {{
                    if (stEl) {{
                        stEl.style.display = 'block';
                        stEl.style.color = '#ff8585';
                        stEl.innerText = '⚠️ Vorschau fehlgeschlagen: ' + e;
                    }}
                }} finally {{
                    if (btn) {{ btn.disabled = false; btn.innerText = '▶ Vorhören'; }}
                }}
            }}

            async function saveLocalAudio() {{
                const btn = document.getElementById('btnSaveLocalExtract');
                const startVal = document.getElementById('localStartInput').value.trim() || '00:00';
                const durVal = parseInt(document.getElementById('localDurInput').value || '60', 10);
                if (btn) {{ btn.disabled = true; btn.innerText = '⏳ Extrahiere...'; }}
                try {{
                    const resp = await fetch('/api/extract-local-theme/' + currentModalItemId, {{
                        method: 'POST',
                        headers: {{ 'Content-Type': 'application/json' }},
                        body: JSON.stringify({{ start_sec: startVal, duration_sec: durVal }})
                    }});
                    const data = await resp.json();
                    if (data.ok) {{
                        const itemId = currentModalItemId;
                        closeModal('themeModal');
                        markItemCompleted(itemId, data.video_title || 'Lokal extrahiert', true);
                    }} else {{
                        alert('Fehler: ' + (data.msg || 'Unbekannt'));
                    }}
                }} catch (e) {{
                    alert('Fehler beim Speichern: ' + e);
                }} finally {{
                    if (btn) {{ btn.disabled = false; btn.innerText = '✓ Als theme.mp3 speichern'; }}
                }}
            }}

            function closeModal(id) {{
                const modal = document.getElementById(id);
                if (modal) {{
                    const audios = modal.getElementsByTagName('audio');
                    for (let a of audios) a.pause();
                    document.querySelectorAll('[id^="btn_play_"]').forEach(b => {{ b.innerText = '▶'; }});
                    modal.style.display = 'none';
                }}
            }}

            function quickSearchChip(val) {{
                const inp = document.getElementById('themeSearchInput');
                if (inp) {{
                    inp.value = val;
                    fetchCandidates(false);
                }}
            }}

            async function openThemeModal(itemId) {{
                currentModalItemId = itemId;
                const modal = document.getElementById('themeModal');
                const row = document.getElementById('row_' + itemId);
                const titleStr = row ? row.querySelector('strong').innerText.trim() : 'Titel';
                const origEl = document.getElementById('orig_disp_' + itemId);
                const origStr = origEl ? origEl.innerText.replace(/^\\[|\\]$/g, '').trim() : '';

                document.getElementById('themeModalTitle').innerText = titleStr;
                document.getElementById('themeSearchInput').value = origStr || titleStr;
                const srcSel = document.getElementById('themeSourceSelect');
                if (srcSel) srcSel.value = 'all';
                const banner = document.getElementById('themeMetadataBanner');
                if (banner) banner.style.display = 'none';
                const locBox = document.getElementById('localExtractBox');
                if (locBox) locBox.style.display = 'none';
                const locChev = document.getElementById('localExtractChevron');
                if (locChev) locChev.innerText = '▼';
                const locWrap = document.getElementById('localAudioWrap');
                if (locWrap) locWrap.style.display = 'none';
                const locPrevSt = document.getElementById('localPreviewStatus');
                if (locPrevSt) {{ locPrevSt.style.display = 'none'; locPrevSt.innerText = ''; }}
                const locAudio = document.getElementById('localExtractAudio');
                if (locAudio) {{ locAudio.pause(); locAudio.removeAttribute('src'); }}
                const locWrap = document.getElementById('localAudioWrap');
                if (locWrap) locWrap.style.display = 'none';
                modal.style.display = 'flex';

                await fetchCandidates(true);
            }}

            async function fetchCandidates(isAutoInit = false) {{
                const loading = document.getElementById('themeModalLoading');
                const list = document.getElementById('themeModalList');
                const q = isAutoInit ? '' : document.getElementById('themeSearchInput').value.trim();
                const srcEl = document.getElementById('themeSourceSelect');
                const srcVal = srcEl ? srcEl.value : 'all';

                loading.style.display = 'block';
                list.style.display = 'none';
                list.innerHTML = '';

                try {{
                    const url = '/api/theme-candidates/' + currentModalItemId + '?source=' + encodeURIComponent(srcVal) + (q ? ('&q=' + encodeURIComponent(q)) : '');
                    const resp = await fetch(url);
                    const data = await resp.json();

                    loading.style.display = 'none';
                    list.style.display = 'block';

                    const chipsBox = document.getElementById('themeQuickChips');
                    if (chipsBox) {{
                        const chipList = [];
                        if (data.original_title) chipList.push(data.original_title);
                        if (data.title && data.title.toLowerCase() !== (data.original_title || '').toLowerCase()) chipList.push(data.title);
                        if (data.soundtrack_info && data.soundtrack_info.composer && data.soundtrack_info.title && !['soundtrack', 'theme song', 'titelmusik'].includes(data.soundtrack_info.title.toLowerCase())) chipList.push(data.soundtrack_info.composer + ' ' + data.soundtrack_info.title);
                        if (data.soundtrack_info && data.soundtrack_info.composer) chipList.push(data.soundtrack_info.composer + ' ' + (data.original_title || data.title || ''));
                        if (chipList.length > 0) {{
                            chipsBox.style.display = 'flex';
                            chipsBox.innerHTML = '<span style="font-size:0.75rem; color:#8b929a; align-self:center;">Schnellsuche:</span>' + chipList.map(ch =>
                                `<button type="button" class="btn-sm secondary" style="font-size:0.74rem; padding:3px 8px;" onclick="quickSearchChip(${{JSON.stringify(ch).replace(/"/g, '&quot;')}})">🔍 ${{ch}}</button>`
                            ).join('');
                        }} else {{
                            chipsBox.style.display = 'none';
                        }}
                    }}

                    const banner = document.getElementById('themeMetadataBanner');
                    if (data.soundtrack_info && data.soundtrack_info.display) {{
                        banner.style.display = 'block';
                        banner.innerHTML = '🎯 <strong>Erkannter Soundtrack:</strong> ' + data.soundtrack_info.display + ' <span style="color:#8b929a;">(Quelle: ' + data.soundtrack_info.source + ')</span>';
                    }}

                    if (!data.ok || !data.candidates || data.candidates.length === 0) {{
                        list.innerHTML = '<div style="text-align:center; padding:20px; color:var(--text-muted);">{get_t(cfg, "modal_no_matches")}</div>';
                        return;
                    }}

                    window.modalCandidates = {{}};
                    data.candidates.forEach(c => {{
                        const key = c.dom_id || c.id;
                        window.modalCandidates[key] = c;
                    }});

                    list.innerHTML = data.candidates.map(c => {{
                        const key = c.dom_id || c.id;
                        const srcName = c.source || 'YouTube';
                        const srcBg = srcName === 'SoundCloud' ? '#c2410c' : (srcName === 'Archive.org' ? '#0f766e' : (srcName === 'ThemerrDB' ? '#6d28d9' : '#991b1b'));
                        return `
                        <div class="candidate-row" style="padding:12px; border-bottom:1px solid #2b2f38; display:flex; flex-direction:column; gap:8px;">
                            <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:10px;">
                                <div style="flex:1;">
                                    <div style="font-weight:600; font-size:0.92rem; color:#e4e6eb;">
                                        <span style="display:inline-block; font-size:0.68rem; background:${{srcBg}}; color:#fff; padding:1px 6px; border-radius:4px; margin-right:6px; vertical-align:middle;">${{srcName}}</span>${{c.title}}
                                    </div>
                                    <div style="font-size:0.75rem; color:#8b929a; margin-top:2px;">
                                        ${{c.uploader ? (c.uploader + ' • ') : ''}}{get_t(cfg, "modal_length")}${{c.duration_str}}
                                        • <a href="${{c.url}}" target="_blank" rel="noopener" style="color:#7db2ff; text-decoration:none;">Öffnen ↗</a>
                                    </div>
                                </div>
                                <button type="button" class="btn-sm success" id="btn_apply_${{key}}" style="padding:6px 14px; font-weight:600;" onclick="applyCandidateById('${{key}}')">{get_t(cfg, "modal_apply")}</button>
                            </div>
                            
                            <div style="display:flex; align-items:center; gap:8px; background:#181b20; padding:6px 10px; border-radius:6px; border:1px solid #2d323b;">
                                <audio id="audio_${{key}}" preload="none" src="/api/candidate-stream?v=${{encodeURIComponent(c.url || c.id)}}" ontimeupdate="updateSeek('${{key}}')" onloadedmetadata="initSeek('${{key}}')"></audio>
                                
                                <button type="button" class="btn-sm" id="btn_play_${{key}}" onclick="togglePlay('${{key}}')" style="background:#2b7de9; min-width:32px; padding:4px 8px;" title="Play / Pause">▶</button>
                                <button type="button" class="btn-sm secondary" onclick="seekMid('${{key}}')" style="font-size:0.75rem; padding:4px 8px; white-space:nowrap;" title="{get_t(cfg, 'modal_seek_title')}">{get_t(cfg, "modal_seek_mid")}</button>
                                
                                <input type="range" id="seek_${{key}}" min="0" max="100" value="0" style="flex:1; cursor:pointer; accent-color:#2b7de9;" oninput="onSeekInput('${{key}}')">
                                
                                <span id="time_${{key}}" style="font-size:0.75rem; color:#8b929a; font-family:monospace; min-width:85px; text-align:right;">00:00 / ${{c.duration_str || '--:--'}}</span>
                            </div>
                        </div>
                    `;}}).join('');

                }} catch (e) {{
                    loading.style.display = 'none';
                    list.style.display = 'block';
                    list.innerHTML = '<div style="color:#ff8585; padding:15px;">{get_t(cfg, "modal_search_err")}' + e + '</div>';
                }}
            }}

                        let wasRunning = false;
            let activeActionType = "";
            let reloadTriggered = false;
            window.activeDownloadItemId = null;

            function markItemCompleted(itemId, videoTitle, isOk) {{
                if (!itemId) return;
                const barBox = document.getElementById('prog_bar_box_' + itemId);
                const staticEl = document.getElementById('status_static_' + itemId);
                if (barBox) barBox.style.display = 'none';
                if (staticEl) {{
                    staticEl.style.display = 'block';
                    if (isOk) {{
                        staticEl.innerHTML = '<span class="badge ok">✓ Vorhanden</span>' + 
                            (videoTitle ? ('<div style="font-size:0.75rem; color:#5ce69a; margin-top:3px;">🎵 ' + videoTitle + '</div>') : '');
                    }} else {{
                        staticEl.innerHTML = '<span class="badge miss">✕ Fehlt</span>' + 
                            (videoTitle ? ('<div style="font-size:0.75rem; color:#ff8585; margin-top:3px;">⚠️ ' + videoTitle + '</div>') : '');
                    }}
                }}
                const row = document.getElementById('row_' + itemId);
                if (row && isOk) {{
                    const previewCell = row.cells[3];
                    if (previewCell) {{
                        previewCell.innerHTML = '<audio controls preload="none" style="height:32px; width:190px;" src="/audio/' + itemId + '?t=' + Date.now() + '"></audio>';
                    }}
                }}
            }}

            async function editOrigTitle(itemId) {{
                const wrap = document.getElementById('orig_wrap_' + itemId);
                if (!wrap) return;
                const currentOrig = wrap.getAttribute('data-orig') || '';
                const localTitle = wrap.getAttribute('data-title') || '';
                const nextVal = prompt('Originaltitel eingeben (leer lassen zum Zurücksetzen):', currentOrig);
                if (nextVal === null) return;
                const cleaned = nextVal.trim();
                try {{
                    const resp = await fetch('/api/update-orig-title/' + encodeURIComponent(itemId), {{
                        method: 'POST',
                        headers: {{ 'Content-Type': 'application/json' }},
                        body: JSON.stringify({{ original_title: cleaned }})
                    }});
                    const data = await resp.json();
                    if (data.ok) {{
                        const saved = (data.original_title || '').trim();
                        wrap.setAttribute('data-orig', saved);
                        if (saved && saved.toLowerCase() !== localTitle.toLowerCase()) {{
                            wrap.innerHTML = ' <small style="color:#9aa4b2; font-weight:normal;">[' + saved.replace(/</g, '&lt;').replace(/>/g, '&gt;') + ']</small>';
                        }} else {{
                            wrap.innerHTML = '';
                        }}
                    }} else {{
                        alert(data.msg || 'Fehler beim Speichern');
                    }}
                }} catch (e) {{
                    alert('Request failed: ' + e);
                }}
            }}

            async function applyCandidateById(candidateId) {{
                const c = (window.modalCandidates && window.modalCandidates[candidateId]) || {{}};
                const btn = document.getElementById('btn_apply_' + candidateId);
                if (btn) {{
                    btn.innerText = '⏳';
                    btn.disabled = true;
                }}

                const itemId = currentModalItemId;
                window.activeDownloadItemId = itemId;
                closeModal('themeModal');

                const staticEl = document.getElementById('status_static_' + itemId);
                const barBox = document.getElementById('prog_bar_box_' + itemId);
                const barTxt = document.getElementById('prog_bar_txt_' + itemId);
                if (staticEl) staticEl.style.display = 'none';
                if (barBox) barBox.style.display = 'block';
                if (barTxt) barTxt.innerText = 'Download gestartet...';

                const fd = new FormData();
                fd.append('custom_input', c.url || ('https://www.youtube.com/watch?v=' + candidateId));
                fd.append('custom_title', c.title || '');

                try {{
                    await fetch('/api/download-single/' + itemId, {{
                        method: 'POST',
                        body: fd
                    }});
                    const card = document.getElementById('progressCard');
                    if (card) card.style.display = 'block';
                    pollProgress();
                }} catch (e) {{
                    if (barTxt) barTxt.innerText = 'Fehler: ' + e;
                }}
            }}

            async function submitInlineDownload(itemId, formEl) {{
                const inp = formEl.querySelector('input[name="custom_input"]');
                const val = (inp ? inp.value : '').trim();
                if (!val) return;

                window.activeDownloadItemId = itemId;
                const staticEl = document.getElementById('status_static_' + itemId);
                const barBox = document.getElementById('prog_bar_box_' + itemId);
                const barTxt = document.getElementById('prog_bar_txt_' + itemId);
                if (staticEl) staticEl.style.display = 'none';
                if (barBox) barBox.style.display = 'block';
                if (barTxt) barTxt.innerText = 'Download gestartet...';

                const fd = new FormData();
                fd.append('custom_input', val);

                try {{
                    await fetch('/api/download-single/' + itemId, {{
                        method: 'POST',
                        body: fd
                    }});
                    const card = document.getElementById('progressCard');
                    if (card) card.style.display = 'block';
                    pollProgress();
                }} catch (e) {{
                    if (barTxt) barTxt.innerText = 'Fehler: ' + e;
                }}
            }}

            async function cancelRunningAction() {{
                try {{
                    await fetch('/api/cancel', {{ method: 'POST' }});
                    document.getElementById('progStep').innerText = 'Abbruch angefordert...';
                }} catch (e) {{}}
            }}

            async function pollProgress() {{
                try {{
                    const resp = await fetch('/api/progress');
                    const data = await resp.json();
                    const card = document.getElementById('progressCard');
                    const cancelBtn = document.getElementById('btnCancel');
                    const qBox = document.getElementById('queueBox');

                    if (data.is_running) {{
                        wasRunning = true;
                        activeActionType = data.action_type || "scan";

                        if (card) card.style.display = 'block';
                        if (cancelBtn) cancelBtn.style.display = 'inline-flex';
                        
                        document.getElementById('progStep').innerText = (data.action_type === 'download' ? '⬇️ ' : '🔍 ') + data.current_step;
                        document.getElementById('progCount').innerText = data.processed + ' / ' + data.total + ' (' + data.percent + '%)';
                        document.getElementById('progFill').style.width = data.percent + '%';
                        document.getElementById('progItem').innerText = data.current_item_title || '';
                        document.getElementById('progDown').innerText = data.new_downloaded;
                        document.getElementById('progFail').innerText = data.failed;

                        if (data.action_type === 'download' && data.current_item_id) {{
                            window.activeDownloadItemId = data.current_item_id;
                            const barBox = document.getElementById('prog_bar_box_' + data.current_item_id);
                            const barFill = document.getElementById('prog_bar_fill_' + data.current_item_id);
                            const barTxt = document.getElementById('prog_bar_txt_' + data.current_item_id);
                            const staticEl = document.getElementById('status_static_' + data.current_item_id);
                            
                            if (barBox && barFill && barTxt) {{
                                barBox.style.display = 'block';
                                if (staticEl) staticEl.style.display = 'none';
                                const itemInfo = (data.item_status && data.item_status[data.current_item_id]) || {{}};
                                const pct = itemInfo.percent || 50;
                                barFill.style.width = pct + '%';
                                barTxt.innerText = itemInfo.step || 'Lädt Theme...';
                            }}
                        }}

                        if (data.action_type === 'download') {{
                            if (qBox) qBox.style.display = 'block';
                            if (data.queue && data.queue.length > 0) {{
                                document.getElementById('queueList').innerText = data.queue.slice(0, 6).join(' • ') + (data.queue.length > 6 ? ' ... (+' + (data.queue.length - 6) + ' weitere)' : '');
                            }} else {{
                                document.getElementById('queueList').innerText = '{get_t(cfg, "no_more_queue")}';
                            }}

                            if (data.recent_finished && data.recent_finished.length > 0) {{
                                document.getElementById('recentList').innerHTML = data.recent_finished.slice(0, 4).map(r => 
                                    '<div style="color:' + (r.ok ? '#5ce69a' : '#ff8585') + '; margin-bottom:2px;">' + (r.ok ? '✓ ' : '✕ ') + '<strong>' + r.title + '</strong>: ' + r.msg + '</div>'
                                ).join('');
                            }}
                        }} else {{
                            if (qBox) qBox.style.display = 'none';
                        }}
                    }} else {{
                        if (cancelBtn) cancelBtn.style.display = 'none';

                        if (wasRunning) {{
                            wasRunning = false;
                            const finishedAction = activeActionType;
                            activeActionType = "";

                            if (card) card.style.display = 'block';
                            document.getElementById('progStep').innerText = '✓ ' + (data.current_step || 'Abgeschlossen');
                            document.getElementById('progFill').style.width = '100%';
                            document.getElementById('progDown').innerText = data.new_downloaded;
                            document.getElementById('progFail').innerText = data.failed;

                            if (finishedAction === 'scan' && !reloadTriggered) {{
                                reloadTriggered = true;
                                document.getElementById('progItem').innerText = 'Scan beendet – aktualisiere Tabelle...';
                                setTimeout(() => {{
                                    window.location.href = window.location.href;
                                }}, 1200);
                                return;
                            }}

                            if (finishedAction === 'download') {{
                                document.getElementById('progItem').innerText = 'Download beendet.';
                                const targetId = window.activeDownloadItemId || data.last_completed_id || data.current_item_id;
                                if (targetId) {{
                                    const vTitle = data.last_completed_title || data.current_item_title || "";
                                    markItemCompleted(targetId, vTitle, data.failed === 0);
                                    window.activeDownloadItemId = null;
                                }}
                                setTimeout(() => {{
                                    if (card) card.style.display = 'none';
                                }}, 3500);
                            }}
                        }} else {{
                            if (card && card.style.display !== 'none' && !wasRunning) {{
                                card.style.display = 'none';
                            }}
                        }}
                    }}
                }} catch (e) {{}}
            }}

            setInterval(pollProgress, 1500);
            pollProgress();
        </script>
    </body>
    </html>
    """

@app.post("/settings")
def update_settings(
    jellyfin_url: str = Form(""),
    jellyfin_api_key: str = Form(""),
    plex_url: str = Form(""),
    plex_token: str = Form(""),
    custom_bg_url: str = Form(""),
    min_duration_sec: int = Form(25),
    max_duration_sec: int = Form(270),
    audio_fade: Optional[str] = Form(None),
    ui_language: str = Form("de"),
    scan_interval_hours: int = Form(12)
):
    cfg = load_config()
    cfg["jellyfin_url"] = clean_url_input(jellyfin_url)
    cfg["jellyfin_api_key"] = jellyfin_api_key.strip()
    cfg["plex_url"] = clean_url_input(plex_url)
    cfg["plex_token"] = plex_token.strip()
    if custom_bg_url.strip():
        cfg["custom_bg_url"] = custom_bg_url.strip()
    cfg["min_duration_sec"] = min_duration_sec
    cfg["max_duration_sec"] = max_duration_sec
    cfg["audio_fade"] = bool(audio_fade)
    cfg["ui_language"] = ui_language.strip() or "de"
    cfg["scan_interval_hours"] = scan_interval_hours

    save_config(cfg)
    threading.Thread(target=run_scan, kwargs={"scope": "all"}, daemon=True).start()
    return RedirectResponse("/?settings=saved", status_code=303)

@app.get("/", response_class=HTMLResponse)
def index(q: str = "", filter_status: str = "all", tab: str = "filme", settings: str = ""):
    cfg = load_config()
    bg_url = cfg.get("custom_bg_url") or "https://images.unsplash.com/photo-1536440136628-849c177e76a1?q=80&w=2025&auto=format&fit=crop"
    state = load_state()
    all_items = list(state["items"].values())

    clean_tab = normalize_tab(tab)

    total_filme = sum(1 for i in all_items if i.get("type") == "Film")
    filme_ok = sum(1 for i in all_items if i.get("type") == "Film" and i.get("has_theme"))
    filme_miss = total_filme - filme_ok

    total_serien = sum(1 for i in all_items if i.get("type") == "Serie")
    serien_ok = sum(1 for i in all_items if i.get("type") == "Serie" and i.get("has_theme"))
    serien_miss = total_serien - serien_ok

    total_cols = sum(1 for i in all_items if i.get("type") == "Collection")
    cols_ok = sum(1 for i in all_items if i.get("type") == "Collection" and i.get("has_theme"))
    cols_miss = total_cols - cols_ok

    scanned_folders = state.get("folders", [])

    type_map = {"movies": "Film", "shows": "Serie", "collections": "Collection", "filme": "Film", "serien": "Serie"}
    current_scope = type_map.get(clean_tab, "Film")

    tab_items = [i for i in all_items if i.get("type") == current_scope]
    tab_total = len(tab_items)
    tab_ok = sum(1 for i in tab_items if i.get("has_theme"))
    tab_miss = tab_total - tab_ok

    items = tab_items
    if q:
        items = [
            i for i in items
            if q.lower() in i.get("title", "").lower() or q.lower() in (i.get("original_title") or "").lower() or q.lower() in (st_cache.get(i.get("id", ""), {}).get("resolved_orig_title") or "").lower()
        ]
    if filter_status == "missing":
        items = [i for i in items if not i.get("has_theme")]
    elif filter_status == "ok":
        items = [i for i in items if i.get("has_theme")]

    items.sort(key=lambda x: (x.get("has_theme", False), x.get("title", "").lower()))
    st_cache = state.get("soundtrack_cache", {})

    del_confirm_msg = get_t(cfg, "btn_delete_confirm")
    rows = ""
    for it in items:
        iid = it["id"]
        has_theme = bool(it.get("has_theme"))
        st_hint = ""
        c_info = st_cache.get(iid)
        if c_info and c_info.get("display"):
            st_hint = f"<div style='font-size:0.75rem; color:#7db2ff; margin-top:2px;'>🎯 {c_info['display']} <span style='color:#8b929a;'>({c_info.get('source')})</span></div>"
        orig_val = (it.get("original_title") or (c_info.get("resolved_orig_title") if c_info else "") or "").strip()
        orig_hint = (
            f" <small style='color:#9aa4b2; font-weight:normal;'>[{orig_val}]</small>"
            if orig_val and orig_val.lower() != it["title"].lower()
            else ""
        )

        badge = (
            f'<span class="badge ok">{get_t(cfg, "status_present")}</span>'
            if has_theme
            else f'<span class="badge miss">{get_t(cfg, "status_missing")}</span>'
        )
        player = (
            f'<audio controls preload="none" src="/audio/{iid}?t={int(time.time())}"></audio>'
            if has_theme
            else "-"
        )

        if has_theme:
            v_title = it.get("video_title") or it.get("status") or "theme.mp3"
            if v_title in ("Vorhanden", "Present", "Heruntergeladen", "Downloaded", "Manueller Link"):
                v_title = "theme.mp3"
            sub_info = f"<div style='font-size:0.75rem; color:#5ce69a; margin-top:3px;'>🎵 {v_title}</div>"
        else:
            err_msg = it.get("status") or ""
            if err_msg and err_msg not in ("Fehlt", "Missing", "Vorhanden", "Present"):
                sub_info = f"<div style='font-size:0.75rem; color:#ff8585; margin-top:3px;'>⚠️ {err_msg}</div>"
            else:
                sub_info = ""

        rows += f"""
        <tr id="row_{iid}">
            <td style="width: 50px; padding: 6px;">
                <img src="/poster/{iid}" style="width: 44px; height: 64px; object-fit: cover; border-radius: 4px; display: block;" loading="lazy" alt="Cover">
            </td>
            <td>
                <strong>{it['title']}</strong><span id="orig_wrap_{iid}" data-orig="{html.escape(orig_val, quote=True)}" data-title="{html.escape(it['title'], quote=True)}">{orig_hint}</span><button type="button" onclick="editOrigTitle('{iid}')" title="Originaltitel bearbeiten / Edit original title" style="background:none; border:none; color:#7d8590; cursor:pointer; padding:0 3px; font-size:0.76rem; vertical-align:middle;">✏️</button> <small>({it.get('year') or '-'})</small><br>
                <span class="meta">{it.get('source', 'Jellyfin')} • <code>{it.get('dir') or it.get('path', '')}</code></span>
                {st_hint}
            </td>
            <td style="min-width: 160px;">
                <div id="status_box_{iid}">
                    <div id="status_static_{iid}">
                        {badge}
                        {sub_info}
                    </div>
                    <div id="prog_bar_box_{iid}" style="display:none; margin-top:2px;">
                        <span class="badge" style="background:#2563eb; color:#fff; font-size:0.7rem;">⏳ LÄDT THEME...</span>
                        <div class="mini-bar">
                            <div id="prog_bar_fill_{iid}" class="mini-bar-fill" style="width:0%;"></div>
                        </div>
                        <div id="prog_bar_txt_{iid}" style="color:#7db2ff; font-size:0.72rem; margin-top:3px;">Processing...</div>
                    </div>
                </div>
            </td>
            <td>{player}</td>
            <td style="white-space: nowrap;">
                <div style="display:inline-flex; gap:4px; align-items:center;">
                    <button type="button" class="btn-sm" style="background:#5c3b99;" onclick="openThemeModal('{iid}')" title="{get_t(cfg, 'btn_select_title')}">{get_t(cfg, "btn_select")}</button>
                    <form onsubmit="event.preventDefault(); submitInlineDownload('{iid}', this);" class="inline-form">
                        <input type="text" name="custom_input" placeholder="{get_t(cfg, 'btn_dl_placeholder')}" style="width:115px; font-size:0.8rem; padding:4px 6px;">
                        <button type="submit" class="btn-sm" title="{get_t(cfg, 'btn_dl_title')}">▶️</button>
                    </form>
                    <form method="post" action="/scan-single/{iid}" style="display:inline;" onsubmit="this.querySelector('button').innerText='⏳';">
                        <input type="hidden" name="tab" value="{clean_tab}">
                        <input type="hidden" name="filter_status" value="{filter_status}">
                        <input type="hidden" name="q" value="{q}">
                        <button type="submit" class="btn-sm secondary" title="{get_t(cfg, 'btn_recheck_title')}">🔄</button>
                    </form>
                    <form method="post" action="/delete/{iid}" style="display:inline;" onsubmit="return confirm('{del_confirm_msg}');">
                        <input type="hidden" name="tab" value="{clean_tab}">
                        <input type="hidden" name="filter_status" value="{filter_status}">
                        <input type="hidden" name="q" value="{q}">
                        <button type="submit" class="btn-sm danger" title="{get_t(cfg, 'btn_delete_title')}">✕</button>
                    </form>
                </div>
            </td>
        </tr>
        """

    saved_banner = f'<div class="banner">{get_t(cfg, "settings_saved_banner")}</div>' if settings == "saved" else ""
    folder_list_html = "".join(f"<li style='margin-bottom:6px;'><code>{f}</code></li>" for f in scanned_folders) or "<li>{lib_empty_placeholder}</li>"

    scope_label = "Movies" if current_scope == "Film" else ("TV Shows" if current_scope == "Serie" else "Collections")

    return f"""
    <!doctype html>
    <html lang="de">
    <head>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>Theme Fetcher</title>
        <style>
            :root {{
                --bg: #05070a;
                --card-bg: rgba(10, 14, 22, 0.35);
                --card-hover: rgba(20, 28, 42, 0.55);
                --border: rgba(255, 255, 255, 0.12);
                --text: #ffffff;
                --text-muted: #b4bfce;
                --primary: #3b82f6;
                --primary-hover: #2563eb;
                --danger: #ef4444;
                --danger-hover: #dc2626;
                --success: #10b981;
                --success-bg: rgba(16, 185, 129, 0.28);
                --success-text: #34d399;
                --miss-bg: rgba(239, 68, 68, 0.28);
                --miss-text: #fca5a5;
            }}
            * {{ box-sizing: border-box; }}
            body {{
                font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
                background:
                    linear-gradient(180deg, rgba(5, 7, 10, 0.25) 0%, rgba(5, 7, 10, 0.45) 50%, rgba(5, 7, 10, 0.70) 100%),
                    url('{bg_url}') center center / cover no-repeat fixed;
                background-color: var(--bg);
                color: var(--text);
                margin: 0;
                padding: 24px;
                min-height: 100vh;
                text-shadow: 0 1px 3px rgba(0, 0, 0, 0.85);
            }}
            .header {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; flex-wrap: wrap; gap: 14px; }}
            h1 {{ margin: 0; font-size: 1.6rem; letter-spacing: -0.5px; display: flex; align-items: center; gap: 8px; }}
            .stats {{ color: var(--text-muted); font-size: 0.95rem; margin-top: 4px; }}
            button, .btn {{ background: var(--primary); color: white; border: none; padding: 8px 14px; border-radius: 6px; cursor: pointer; font-weight: 500; font-size: 0.9rem; text-decoration: none; display: inline-flex; align-items: center; gap: 6px; }}
            button:hover, .btn:hover {{ background: var(--primary-hover); }}
            button.secondary, .btn.secondary {{ background: #2a2e36; color: var(--text); }}
            button.secondary:hover, .btn.secondary:hover {{ background: #353b45; }}
            button.success, .btn.success {{ background: var(--success); }}
            button.success:hover, .btn.success:hover {{ background: #218838; }}
            button.danger, .btn.danger {{ background: var(--danger); }}
            button.danger:hover, .btn.danger:hover {{ background: #a82e2e; }}
            .btn-sm {{ padding: 4px 8px; font-size: 0.8rem; border-radius: 4px; }}
            input[type="text"], input[type="number"], select {{ background: #1e2126; border: 1px solid #343840; color: #fff; padding: 7px 10px; border-radius: 6px; font-size: 0.85rem; }}
            input[type="text"]:focus, select:focus {{ outline: none; border-color: var(--primary); }}
            table {{ width: 100%; border-collapse: collapse; background: var(--card-bg); backdrop-filter: blur(6px); -webkit-backdrop-filter: blur(6px); border: 1px solid var(--border); border-radius: 12px; overflow: hidden; margin-top: 14px; box-shadow: 0 12px 40px rgba(0,0,0,0.6); }}
            th, td {{ padding: 10px 14px; border-bottom: 1px solid var(--border); text-align: left; vertical-align: middle; }}
            th {{ background: rgba(10, 14, 20, 0.45); backdrop-filter: blur(8px); -webkit-backdrop-filter: blur(8px); font-size: 0.8rem; text-transform: uppercase; color: var(--text-muted); letter-spacing: 0.5px; }}
            tr:hover td {{ background: var(--card-hover); }}
            .meta {{ font-size: 0.75rem; color: #8b929a; }}
            .badge {{ padding: 3px 8px; border-radius: 4px; font-size: 0.75rem; font-weight: 600; text-transform: uppercase; letter-spacing: 0.5px; display:inline-block; }}
            .badge.ok {{ background: var(--success-bg); color: var(--success-text); }}
            .badge.miss {{ background: var(--miss-bg); color: var(--miss-text); }}
            .inline-form {{ display: inline-flex; gap: 4px; }}
            audio {{ height: 32px; width: 190px; }}
            .banner {{ background: #1d4d32; color: #5ce69a; padding: 10px 16px; border-radius: 6px; margin-bottom: 16px; font-weight: 500; }}
            
            /* HIGH-END PROGRESS & DOWNLOAD BAR */
            @keyframes shimmer {{
                0% {{ background-position: -200% 0; }}
                100% {{ background-position: 200% 0; }}
            }}
            @keyframes pulseBorder {{
                0%, 100% {{ border-color: rgba(59, 130, 246, 0.4); box-shadow: 0 8px 30px rgba(59, 130, 246, 0.25); }}
                50% {{ border-color: rgba(16, 185, 129, 0.6); box-shadow: 0 8px 30px rgba(16, 185, 129, 0.35); }}
            }}
            .progress-card {{
                background: rgba(12, 16, 24, 0.85);
                backdrop-filter: blur(20px);
                -webkit-backdrop-filter: blur(20px);
                border: 1px solid rgba(59, 130, 246, 0.4);
                border-radius: 12px;
                padding: 18px 22px;
                margin-bottom: 20px;
                box-shadow: 0 12px 36px rgba(0,0,0,0.6);
                animation: pulseBorder 4s infinite ease-in-out;
            }}
            .progress-bar-bg {{
                background: #141820;
                height: 14px;
                border-radius: 7px;
                overflow: hidden;
                margin: 12px 0 10px 0;
                border: 1px solid rgba(255, 255, 255, 0.08);
                box-shadow: inset 0 2px 4px rgba(0,0,0,0.5);
            }}
            .progress-bar-fill {{
                background: linear-gradient(90deg, #3b82f6 0%, #06b6d4 50%, #10b981 100%);
                background-size: 200% 100%;
                animation: shimmer 2.5s infinite linear;
                height: 100%;
                width: 0%;
                transition: width 0.4s ease;
                border-radius: 7px;
                box-shadow: 0 0 14px rgba(16, 185, 129, 0.5);
            }}
            .queue-box {{
                background: rgba(10, 14, 20, 0.6);
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 8px;
                padding: 12px;
                margin-top: 14px;
                font-size: 0.85rem;
            }}
            .mini-bar {{
                background: #141820;
                height: 6px;
                border-radius: 3px;
                overflow: hidden;
                margin-top: 6px;
                width: 135px;
                border: 1px solid rgba(255, 255, 255, 0.12);
            }}
            .mini-bar-fill {{
                background: linear-gradient(90deg, #3b82f6, #10b981);
                height: 100%;
                width: 0%;
                transition: width 0.3s;
            }}
            
            /* TABS */
            .tab-nav {{ display: flex; gap: 8px; margin-bottom: 14px; border-bottom: 1px solid var(--border); padding-bottom: 8px; flex-wrap: wrap; }}
            .tab-btn {{ background: transparent; color: var(--text-muted); border: 1px solid transparent; padding: 8px 16px; border-radius: 6px; font-size: 0.95rem; cursor: pointer; text-decoration: none; font-weight: 600; }}
            .tab-btn:hover {{ background: #20242b; color: #fff; }}
            .tab-btn.active {{ background: #2b7de9; color: #fff; }}
            
            /* FILTER PILLS */
            .pill-filter {{ display: flex; gap: 8px; align-items: center; flex-wrap:wrap; }}
            .pill {{ background: #20242b; color: var(--text-muted); border: 1px solid #2d323b; padding: 5px 12px; border-radius: 20px; font-size: 0.85rem; text-decoration: none; font-weight: 500; cursor: pointer; }}
            .pill:hover {{ color: #fff; border-color: #3f4552; }}
            .pill.active {{ background: #2b7de9; color: #fff; border-color: #2b7de9; }}
            .pill.miss.active {{ background: #c93b3b; color: #fff; border-color: #c93b3b; }}
            .pill.ok.active {{ background: #28a745; color: #fff; border-color: #28a745; }}

            /* MODAL DIALOG */
            .modal-backdrop {{ position: fixed; top: 0; left: 0; width: 100%; height: 100%; background: rgba(0, 0, 0, 0.75); display: none; align-items: center; justify-content: center; z-index: 1000; }}
            .modal {{ background: rgba(18, 22, 29, 0.94); backdrop-filter: blur(20px); -webkit-backdrop-filter: blur(20px); border: 1px solid rgba(255, 255, 255, 0.12); border-radius: 12px; width: 92%; max-width: 680px; padding: 24px; box-shadow: 0 16px 40px rgba(0,0,0,0.6); max-height: 90vh; overflow-y: auto; }}
            .modal h2 {{ margin-top: 0; font-size: 1.2rem; border-bottom: 1px solid var(--border); padding-bottom: 10px; display: flex; justify-content: space-between; align-items: center; }}
            .modal-close {{ background: transparent; color: var(--text-muted); border: none; font-size: 1.4rem; cursor: pointer; padding: 0 4px; }}
            .modal-close:hover {{ color: #fff; }}
            .candidate-row {{ background: #121417; border: 1px solid #282d37; border-radius: 6px; padding: 10px 12px; margin-bottom: 10px; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }}
        </style>
    </head>
    <body>
        <div class="header">
            <div>
                <h1>🎵 Theme Fetcher <span style="font-size:0.75rem; background:#2b7de9; color:#fff; padding:2px 8px; border-radius:12px; vertical-align:middle; font-weight:600;">v50</span></h1>
                <div class="stats">{get_t(cfg, "movies")}: {filme_ok}/{total_filme} • {get_t(cfg, "shows")}: {serien_ok}/{total_serien} • {get_t(cfg, "collections")}: {cols_ok}/{total_cols}</div>
            </div>
            <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap;">
                <div style="display:inline-flex; border:1px solid #343840; border-radius:6px; overflow:hidden; margin-right:4px;"><a href="/set-language?lang=en&tab={clean_tab}&filter_status={filter_status}&q={q}" style="padding:6px 10px; font-size:0.8rem; text-decoration:none; font-weight:600; background:{'#2b7de9' if cfg.get('ui_language','en')=='en' else '#1e2126'}; color:#fff;">🇬🇧 EN</a><a href="/set-language?lang=de&tab={clean_tab}&filter_status={filter_status}&q={q}" style="padding:6px 10px; font-size:0.8rem; text-decoration:none; font-weight:600; background:{'#2b7de9' if cfg.get('ui_language','en')=='de' else '#1e2126'}; color:#fff;">🇩🇪 DE</a></div><a href="/settings" class="btn secondary">⚙️ {get_t(cfg, "settings")}</a>

                <form method="post" action="/scan" style="display:inline;">
                    <input type="hidden" name="scope" value="{current_scope}">
                    <input type="hidden" name="tab" value="{clean_tab}">
                    <input type="hidden" name="filter_status" value="{filter_status}">
                    <input type="hidden" name="q" value="{q}">
                    <button type="submit">{get_t(cfg, "scan_only", scope=scope_label)}</button>
                </form>

                <form method="post" action="/scan" style="display:inline;">
                    <input type="hidden" name="scope" value="all">
                    <input type="hidden" name="tab" value="{clean_tab}">
                    <input type="hidden" name="filter_status" value="{filter_status}">
                    <input type="hidden" name="q" value="{q}">
                    <button type="submit" class="secondary">{get_t(cfg, "scan_all")}</button>
                </form>

                <form method="post" action="/download" style="display:inline;">
                    <input type="hidden" name="scope" value="{current_scope}">
                    <input type="hidden" name="tab" value="{clean_tab}">
                    <input type="hidden" name="filter_status" value="{filter_status}">
                    <input type="hidden" name="q" value="{q}">
                    <button type="submit" class="success">{get_t(cfg, "download_missing", scope=scope_label, count=tab_miss)}</button>
                </form>

                <button type="button" id="btnCancel" class="danger" style="display:none;" onclick="cancelRunningAction()">{get_t(cfg, "cancel")}</button>
            </div>
        </div>

        {saved_banner}

        <!-- LIVE FORTSCHRITTS- & WARTESCHLANGEN-KARTE -->
        <div id="progressCard" class="progress-card" style="display:none;">
            <div style="display:flex; justify-content:space-between; align-items:center;">
                <strong id="progStep" style="font-size:1.05rem;">{get_t(cfg, "op_in_progress")}</strong>
                <span id="progCount" style="color:var(--text-muted); font-size:0.95rem; font-weight:600;">0 / 0</span>
            </div>
            <div class="progress-bar-bg">
                <div id="progFill" class="progress-bar-fill"></div>
            </div>
            <div style="display:flex; justify-content:space-between; font-size:0.85rem; color:var(--text-muted);">
                <span id="progItem">{get_t(cfg, "processing")}</span>
                <span>{get_t(cfg, "downloaded_stat")}: <strong id="progDown" style="color:#5ce69a;">0</strong> | {get_t(cfg, "failed_stat")}: <strong id="progFail" style="color:#ff8585;">0</strong></span>
            </div>

            <div id="queueBox" class="queue-box" style="display:none;">
                <div style="font-weight:600; margin-bottom:6px; color:#7db2ff;">{get_t(cfg, "next_in_queue")}</div>
                <div id="queueList" style="color:var(--text-muted); font-size:0.8rem; margin-bottom:10px;">-</div>
                <div style="font-weight:600; margin-bottom:4px; color:#5ce69a;">{get_t(cfg, "recently_finished")}</div>
                <div id="recentList" style="font-size:0.8rem;">-</div>
            </div>
        </div>

        <!-- REITER / TABS -->
        <div class="tab-nav">
            <a href="/?tab=movies&filter_status={filter_status}{f'&q={q}' if q else ''}" class="tab-btn {'active' if clean_tab in ('movies', 'filme') else ''}">🎬 {get_t(cfg, "movies")} ({filme_ok}/{total_filme})</a>
            <a href="/?tab=shows&filter_status={filter_status}{f'&q={q}' if q else ''}" class="tab-btn {'active' if clean_tab in ('shows', 'serien') else ''}">📺 {get_t(cfg, "shows")} ({serien_ok}/{total_serien})</a>
            <a href="/?tab=collections&filter_status={filter_status}{f'&q={q}' if q else ''}" class="tab-btn {'active' if clean_tab=='collections' else ''}">📁 {get_t(cfg, "collections")} ({cols_ok}/{total_cols})</a>
            <a href="/?tab=libraries" class="tab-btn {'active' if clean_tab in ('libraries', 'ordner') else ''}">📂 {get_t(cfg, "libraries")} ({len(scanned_folders)})</a>
        </div>

        {'<!-- ORDNER TAB -->' if clean_tab in ('libraries', 'ordner') else ''}
        <div style="display: {'block' if clean_tab in ('libraries', 'ordner') else 'none'}; background:var(--card-bg); padding:20px; border-radius:8px;">
            <h3 style="margin-top:0;">{get_t(cfg, "lib_title")}</h3>
            <p style="color:var(--text-muted); font-size:0.9rem;">{get_t(cfg, "lib_desc")}</p>
            <ul style="line-height:1.8; font-size:0.95rem;">
                {folder_list_html}
            </ul>
        </div>

        <!-- FILTER-LEISTE & TABELLE -->
        <div style="display: {'none' if clean_tab in ('libraries', 'ordner') else 'block'};">
            <div style="background:var(--card-bg); padding:12px; border-radius:8px; margin-bottom:14px; display:flex; gap:14px; align-items:center; justify-content:space-between; flex-wrap:wrap;">
                
                <div class="pill-filter">
                    <span style="font-size:0.85rem; color:var(--text-muted); margin-right:4px;">{get_t(cfg, "filter_label")}</span>
                    <a href="/?tab={clean_tab}&filter_status=all{f'&q={q}' if q else ''}" class="pill {'active' if filter_status=='all' else ''}">{get_t(cfg, "all_pill", count=tab_total)}</a>
                    <a href="/?tab={clean_tab}&filter_status=missing{f'&q={q}' if q else ''}" class="pill miss {'active' if filter_status=='missing' else ''}">{get_t(cfg, "missing_pill", count=tab_miss)}</a>
                    <a href="/?tab={clean_tab}&filter_status=ok{f'&q={q}' if q else ''}" class="pill ok {'active' if filter_status=='ok' else ''}">{get_t(cfg, "present_pill", count=tab_ok)}</a>
                </div>

                <form method="get" action="/" style="display:flex; gap:6px; align-items:center;">
                    <input type="hidden" name="tab" value="{clean_tab}">
                    <input type="hidden" name="filter_status" value="{filter_status}">
                    <input type="text" name="q" value="{q}" placeholder="{get_t(cfg, 'search_placeholder', scope=scope_label)}" style="width:200px;">
                    <button type="submit" class="btn-sm">{get_t(cfg, "search_btn")}</button>
                    {f'<a href="/?tab={clean_tab}&filter_status={filter_status}" class="btn-sm secondary">✕</a>' if q else ''}
                </form>
            </div>

            <table>
                <thead>
                    <tr>
                        <th style="width:50px;">{get_t(cfg, "th_cover")}</th>
                        <th>{get_t(cfg, "th_title_path")}</th>
                        <th>{get_t(cfg, "th_status")}</th>
                        <th>{get_t(cfg, "th_preview")}</th>
                        <th>{get_t(cfg, "th_actions")}</th>
                    </tr>
                </thead>
                <tbody>{rows or f'<tr><td colspan="5" style="text-align:center; padding:30px; color:var(--text-muted);">{get_t(cfg, "no_entries", scope=scope_label)}</td></tr>'}</tbody>
            </table>
        </div>

        <!-- THEME AUSWAHL-MODAL -->
        <div id="themeModal" class="modal-backdrop">
            <div class="modal">
                <h2>
                    <span id="themeModalTitle">{get_t(cfg, "modal_title", title="")}</span>
                    <button class="modal-close" onclick="closeModal('themeModal')">&times;</button>
                </h2>
                
                <div id="themeMetadataBanner" style="display:none; background:#192636; border:1px solid #2b4566; color:#7db2ff; padding:8px 12px; border-radius:6px; margin: 10px 0; font-size:0.85rem;"></div>

                <div style="display:flex; gap:6px; margin: 12px 0 8px 0; flex-wrap:wrap; align-items:center;">
                    <div style="position:relative; flex:1; min-width:200px; display:flex;">
                        <input type="text" id="themeSearchInput" placeholder="{get_t(cfg, 'modal_search_placeholder')}" style="flex:1; padding-right:28px;" onkeydown="if(event.key==='Enter'){{event.preventDefault(); fetchCandidates(false);}}">
                        <button type="button" onclick="document.getElementById('themeSearchInput').value=''; document.getElementById('themeSearchInput').focus();" title="Eingabefeld leeren" style="position:absolute; right:4px; top:50%; transform:translateY(-50%); background:transparent; border:none; color:#8b929a; cursor:pointer; font-size:0.9rem; padding:2px 6px;">✕</button>
                    </div>
                    <select id="themeSourceSelect" onchange="fetchCandidates(false)" style="padding:7px 10px; font-size:0.85rem; background:#1c2028; color:#e4e6eb; border:1px solid #323846; border-radius:6px;">
                        <option value="all">🌐 Alle (YT + SC + Archive)</option>
                        <option value="youtube">▶ YouTube</option>
                        <option value="soundcloud">☁️ SoundCloud</option>
                        <option value="archive">🏛️ Archive.org</option>
                    </select>
                    <button type="button" class="btn-sm" onclick="fetchCandidates(false)">{get_t(cfg, "modal_search_btn")}</button>
                </div>
                <div id="themeQuickChips" style="display:none; gap:6px; flex-wrap:wrap; margin-bottom:12px;"></div>

                <div id="themeModalLoading" style="padding:25px; text-align:center; color:var(--text-muted);">
                    Suche Soundtrack-Kandidaten auf YouTube, SoundCloud & Archive.org...
                </div>

                <div id="themeModalList" style="display:none;"></div>

                <div style="margin-top:16px; border-top:1px solid #2b2f38; padding-top:12px;">
                    <button type="button" class="btn-sm secondary" onclick="toggleLocalExtractBox()" style="width:100%; text-align:left; display:flex; justify-content:space-between; align-items:center; padding:8px 12px;">
                        <span>🎞️ Aus lokaler Videodatei extrahieren (Fallback)</span>
                        <span id="localExtractChevron">▼</span>
                    </button>
                    <div id="localExtractBox" style="display:none; margin-top:10px; background:#14171c; border:1px solid #2b2f38; border-radius:6px; padding:12px;">
                        <div id="localExtractStatus" style="font-size:0.82rem; color:#8b929a;">Lade Video-Informationen...</div>
                        <div id="localExtractControls" style="display:none; margin-top:10px;">
                            <div id="localExtractPresets" style="display:flex; gap:6px; flex-wrap:wrap; margin-bottom:10px;"></div>
                            <div style="display:flex; gap:8px; flex-wrap:wrap; align-items:flex-end;">
                                <div>
                                    <label style="display:block; font-size:0.75rem; color:#8b929a; margin-bottom:3px;">Startzeit (MM:SS / HH:MM:SS)</label>
                                    <input type="text" id="localStartInput" value="00:00" style="width:120px; padding:5px 8px;" onkeydown="if(event.key==='Enter'){{event.preventDefault(); previewLocalAudio();}}">
                                </div>
                                <div>
                                    <label style="display:block; font-size:0.75rem; color:#8b929a; margin-bottom:3px;">Länge (Sek.)</label>
                                    <input type="number" id="localDurInput" value="60" min="10" max="270" style="width:80px; padding:5px 8px;" onkeydown="if(event.key==='Enter'){{event.preventDefault(); previewLocalAudio();}}">
                                </div>
                                <button type="button" class="btn-sm" id="btnPreviewLocalExtract" onclick="previewLocalAudio()" style="padding:6px 12px;">▶ Vorhören</button>
                                <button type="button" class="btn-sm success" id="btnSaveLocalExtract" onclick="saveLocalAudio()" style="padding:6px 12px;">✓ Als theme.mp3 speichern</button>
                            </div>
                            <div id="localPreviewStatus" style="display:none; font-size:0.78rem; margin-top:8px;"></div>
                            <div id="localAudioWrap" style="display:none; margin-top:8px;">
                                <audio id="localExtractAudio" controls style="width:100%; height:34px;"></audio>
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        </div>

        <script>
            let currentModalItemId = null;

            // Audio-Autostopp & 50% Standard-Lautstärke
            document.addEventListener('play', function(e){{
                e.target.volume = 0.5; // Angenehme Standard-Lautstärke
                var audios = document.getElementsByTagName('audio');
                for(var i = 0, len = audios.length; i < len; i++){{
                    if(audios[i] != e.target){{
                        audios[i].pause();
                    }}
                }}
            }}, true);

            function formatTimeSec(sec) {{
                if (isNaN(sec) || sec < 0) return '00:00';
                const m = Math.floor(sec / 60);
                const s = Math.floor(sec % 60);
                return (m < 10 ? '0' : '') + m + ':' + (s < 10 ? '0' : '') + s;
            }}

            function togglePlay(id) {{
                const audio = document.getElementById('audio_' + id);
                const btn = document.getElementById('btn_play_' + id);
                if (!audio) return;
                if (audio.paused) {{
                    audio.volume = 0.5;
                    document.querySelectorAll('audio').forEach(a => {{ if (a !== audio) a.pause(); }});
                    document.querySelectorAll('[id^="btn_play_"]').forEach(b => {{ b.innerText = '▶'; }});
                    if (btn) btn.innerText = '⏳';
                    audio.play().then(() => {{
                        if (btn) btn.innerText = '⏸';
                    }}).catch(e => {{
                        console.error('Audio Play Error:', e);
                        if (btn) {{
                            btn.innerText = '⚠️';
                            btn.title = 'Audio-Stream nicht verfügbar. Klicke rechts auf "Auf YouTube öffnen" oder wähle einen anderen Treffer!';
                        }}
                    }});
                }} else {{
                    audio.pause();
                    if (btn) btn.innerText = '▶';
                }}
            }}

            function seekMid(id) {{
                const audio = document.getElementById('audio_' + id);
                if (!audio) return;
                if (audio.duration && !isNaN(audio.duration) && audio.duration > 0) {{
                    audio.currentTime = audio.duration / 2;
                }} else {{
                    audio.currentTime = 45;
                }}
                if (audio.paused) {{
                    togglePlay(id);
                }}
            }}

            function onSeekInput(id) {{
                const audio = document.getElementById('audio_' + id);
                const slider = document.getElementById('seek_' + id);
                if (!audio || !slider) return;
                if (audio.duration && !isNaN(audio.duration)) {{
                    audio.currentTime = (slider.value / 100) * audio.duration;
                }}
            }}

            function updateSeek(id) {{
                const audio = document.getElementById('audio_' + id);
                const slider = document.getElementById('seek_' + id);
                const timeSpan = document.getElementById('time_' + id);
                const btn = document.getElementById('btn_play_' + id);
                if (!audio || !slider) return;

                if (audio.paused && btn && btn.innerText !== '▶') {{
                    btn.innerText = '▶';
                }} else if (!audio.paused && btn && btn.innerText !== '⏸') {{
                    btn.innerText = '⏸';
                }}

                if (audio.duration && !isNaN(audio.duration) && audio.duration > 0) {{
                    slider.value = (audio.currentTime / audio.duration) * 100;
                    if (timeSpan) {{
                        timeSpan.innerText = formatTimeSec(audio.currentTime) + ' / ' + formatTimeSec(audio.duration);
                    }}
                }}
            }}

            function initSeek(id) {{
                const audio = document.getElementById('audio_' + id);
                const timeSpan = document.getElementById('time_' + id);
                if (audio && timeSpan && audio.duration && !isNaN(audio.duration)) {{
                    timeSpan.innerText = '00:00 / ' + formatTimeSec(audio.duration);
                }}
            }}

            async function toggleLocalExtractBox() {{
                const box = document.getElementById('localExtractBox');
                const chev = document.getElementById('localExtractChevron');
                if (!box) return;
                if (box.style.display === 'none') {{
                    box.style.display = 'block';
                    if (chev) chev.innerText = '▲';
                    await loadLocalVideoInfo();
                }} else {{
                    box.style.display = 'none';
                    if (chev) chev.innerText = '▼';
                }}
            }}

            async function loadLocalVideoInfo() {{
                const statusEl = document.getElementById('localExtractStatus');
                const ctrlEl = document.getElementById('localExtractControls');
                const presetsEl = document.getElementById('localExtractPresets');
                if (!statusEl || !currentModalItemId) return;
                statusEl.innerText = 'Analysiere lokale Videodatei (Kapitel & Dauer)...';
                ctrlEl.style.display = 'none';
                try {{
                    const resp = await fetch('/api/local-video-info/' + currentModalItemId);
                    const data = await resp.json();
                    if (!data.ok) {{
                        statusEl.innerHTML = '<span style="color:#ff8585;">' + (data.msg || 'Nicht verfügbar') + '</span>';
                        return;
                    }}
                    statusEl.innerHTML = '📄 <strong>' + data.filename + '</strong> <span style="color:#8b929a;">(Dauer: ' + data.duration_str + ')</span>';
                    ctrlEl.style.display = 'block';
                    const chips = [];
                    (data.chapters || []).forEach(ch => {{
                        chips.push({{ label: '📌 ' + ch.title + ' (' + ch.start_str + ')', start_str: ch.start_str, duration: ch.duration }});
                    }});
                    (data.presets || []).forEach(pr => {{
                        chips.push({{ label: '⏱ ' + pr.label, start_str: pr.start_str, duration: pr.duration }});
                    }});
                    presetsEl.innerHTML = chips.map(c =>
                        `<button type="button" class="btn-sm secondary" style="font-size:0.74rem; padding:3px 8px;" onclick="selectLocalPreset('${{c.start_str}}', ${{c.duration}})">${{c.label}}</button>`
                    ).join('');
                    if (chips.length > 0) {{
                        document.getElementById('localStartInput').value = chips[0].start_str;
                        document.getElementById('localDurInput').value = chips[0].duration;
                    }}
                }} catch (e) {{
                    statusEl.innerHTML = '<span style="color:#ff8585;">Fehler: ' + e + '</span>';
                }}
            }}

            function selectLocalPreset(startStr, dur) {{
                document.getElementById('localStartInput').value = startStr;
                document.getElementById('localDurInput').value = dur;
                previewLocalAudio();
            }}

            async function previewLocalAudio() {{
                const startVal = document.getElementById('localStartInput').value.trim() || '00:00';
                const durRaw = parseInt(document.getElementById('localDurInput').value || '60', 10);
                const durVal = isNaN(durRaw) ? 60 : Math.max(10, Math.min(270, durRaw));
                const wrap = document.getElementById('localAudioWrap');
                const audio = document.getElementById('localExtractAudio');
                const btn = document.getElementById('btnPreviewLocalExtract');
                const stEl = document.getElementById('localPreviewStatus');
                if (!wrap || !audio) return;

                if (btn) {{ btn.disabled = true; btn.innerText = '⏳ Lädt...'; }}
                if (stEl) {{
                    stEl.style.display = 'block';
                    stEl.style.color = '#7db2ff';
                    stEl.innerText = '⏳ Extrahiere Vorschau ab ' + startVal + ' (' + durVal + 's)...';
                }}
                audio.pause();
                const previewUrl = '/api/local-audio-preview/' + currentModalItemId + '?start=' + encodeURIComponent(startVal) + '&duration=' + durVal + '&t=' + Date.now();
                try {{
                    const resp = await fetch(previewUrl);
                    if (!resp.ok) {{
                        let errMsg = 'HTTP ' + resp.status;
                        try {{
                            const errJson = await resp.json();
                            if (errJson && errJson.detail) errMsg = errJson.detail;
                        }} catch (ignore) {{}}
                        if (stEl) {{
                            stEl.style.display = 'block';
                            stEl.style.color = '#ff8585';
                            stEl.innerText = '⚠️ ' + errMsg;
                        }}
                        return;
                    }}
                    const blob = await resp.blob();
                    if (audio.dataset.blobUrl) {{
                        try {{ URL.revokeObjectURL(audio.dataset.blobUrl); }} catch (ignore) {{}}
                    }}
                    const objUrl = URL.createObjectURL(blob);
                    audio.dataset.blobUrl = objUrl;
                    wrap.style.display = 'block';
                    audio.src = objUrl;
                    audio.load();
                    audio.volume = 0.5;
                    if (stEl) {{
                        stEl.style.display = 'block';
                        stEl.style.color = '#5ce69a';
                        stEl.innerText = '▶ Vorschau ab ' + startVal + ' (' + durVal + 's)';
                    }}
                    audio.play().catch(e => console.error('Local Preview Error:', e));
                }} catch (e) {{
                    if (stEl) {{
                        stEl.style.display = 'block';
                        stEl.style.color = '#ff8585';
                        stEl.innerText = '⚠️ Vorschau fehlgeschlagen: ' + e;
                    }}
                }} finally {{
                    if (btn) {{ btn.disabled = false; btn.innerText = '▶ Vorhören'; }}
                }}
            }}

            async function saveLocalAudio() {{
                const btn = document.getElementById('btnSaveLocalExtract');
                const startVal = document.getElementById('localStartInput').value.trim() || '00:00';
                const durVal = parseInt(document.getElementById('localDurInput').value || '60', 10);
                if (btn) {{ btn.disabled = true; btn.innerText = '⏳ Extrahiere...'; }}
                try {{
                    const resp = await fetch('/api/extract-local-theme/' + currentModalItemId, {{
                        method: 'POST',
                        headers: {{ 'Content-Type': 'application/json' }},
                        body: JSON.stringify({{ start_sec: startVal, duration_sec: durVal }})
                    }});
                    const data = await resp.json();
                    if (data.ok) {{
                        const itemId = currentModalItemId;
                        closeModal('themeModal');
                        markItemCompleted(itemId, data.video_title || 'Lokal extrahiert', true);
                    }} else {{
                        alert('Fehler: ' + (data.msg || 'Unbekannt'));
                    }}
                }} catch (e) {{
                    alert('Fehler beim Speichern: ' + e);
                }} finally {{
                    if (btn) {{ btn.disabled = false; btn.innerText = '✓ Als theme.mp3 speichern'; }}
                }}
            }}

            function closeModal(id) {{
                const modal = document.getElementById(id);
                if (modal) {{
                    const audios = modal.getElementsByTagName('audio');
                    for (let a of audios) a.pause();
                    document.querySelectorAll('[id^="btn_play_"]').forEach(b => {{ b.innerText = '▶'; }});
                    modal.style.display = 'none';
                }}
            }}

            function quickSearchChip(val) {{
                const inp = document.getElementById('themeSearchInput');
                if (inp) {{
                    inp.value = val;
                    fetchCandidates(false);
                }}
            }}

            async function openThemeModal(itemId) {{
                currentModalItemId = itemId;
                const modal = document.getElementById('themeModal');
                const row = document.getElementById('row_' + itemId);
                const titleStr = row ? row.querySelector('strong').innerText.trim() : 'Titel';
                const origEl = document.getElementById('orig_disp_' + itemId);
                const origStr = origEl ? origEl.innerText.replace(/^\\[|\\]$/g, '').trim() : '';

                document.getElementById('themeModalTitle').innerText = titleStr;
                document.getElementById('themeSearchInput').value = origStr || titleStr;
                const srcSel = document.getElementById('themeSourceSelect');
                if (srcSel) srcSel.value = 'all';
                const banner = document.getElementById('themeMetadataBanner');
                if (banner) banner.style.display = 'none';
                const locBox = document.getElementById('localExtractBox');
                if (locBox) locBox.style.display = 'none';
                const locChev = document.getElementById('localExtractChevron');
                if (locChev) locChev.innerText = '▼';
                const locWrap = document.getElementById('localAudioWrap');
                if (locWrap) locWrap.style.display = 'none';
                const locPrevSt = document.getElementById('localPreviewStatus');
                if (locPrevSt) {{ locPrevSt.style.display = 'none'; locPrevSt.innerText = ''; }}
                const locAudio = document.getElementById('localExtractAudio');
                if (locAudio) {{ locAudio.pause(); locAudio.removeAttribute('src'); }}
                const locWrap = document.getElementById('localAudioWrap');
                if (locWrap) locWrap.style.display = 'none';
                modal.style.display = 'flex';

                await fetchCandidates(true);
            }}

            async function fetchCandidates(isAutoInit = false) {{
                const loading = document.getElementById('themeModalLoading');
                const list = document.getElementById('themeModalList');
                const q = isAutoInit ? '' : document.getElementById('themeSearchInput').value.trim();
                const srcEl = document.getElementById('themeSourceSelect');
                const srcVal = srcEl ? srcEl.value : 'all';

                loading.style.display = 'block';
                list.style.display = 'none';
                list.innerHTML = '';

                try {{
                    const url = '/api/theme-candidates/' + currentModalItemId + '?source=' + encodeURIComponent(srcVal) + (q ? ('&q=' + encodeURIComponent(q)) : '');
                    const resp = await fetch(url);
                    const data = await resp.json();

                    loading.style.display = 'none';
                    list.style.display = 'block';

                    const chipsBox = document.getElementById('themeQuickChips');
                    if (chipsBox) {{
                        const chipList = [];
                        if (data.original_title) chipList.push(data.original_title);
                        if (data.title && data.title.toLowerCase() !== (data.original_title || '').toLowerCase()) chipList.push(data.title);
                        if (data.soundtrack_info && data.soundtrack_info.composer && data.soundtrack_info.title && !['soundtrack', 'theme song', 'titelmusik'].includes(data.soundtrack_info.title.toLowerCase())) chipList.push(data.soundtrack_info.composer + ' ' + data.soundtrack_info.title);
                        if (data.soundtrack_info && data.soundtrack_info.composer) chipList.push(data.soundtrack_info.composer + ' ' + (data.original_title || data.title || ''));
                        if (chipList.length > 0) {{
                            chipsBox.style.display = 'flex';
                            chipsBox.innerHTML = '<span style="font-size:0.75rem; color:#8b929a; align-self:center;">Schnellsuche:</span>' + chipList.map(ch =>
                                `<button type="button" class="btn-sm secondary" style="font-size:0.74rem; padding:3px 8px;" onclick="quickSearchChip(${{JSON.stringify(ch).replace(/"/g, '&quot;')}})">🔍 ${{ch}}</button>`
                            ).join('');
                        }} else {{
                            chipsBox.style.display = 'none';
                        }}
                    }}

                    const banner = document.getElementById('themeMetadataBanner');
                    if (data.soundtrack_info && data.soundtrack_info.display) {{
                        banner.style.display = 'block';
                        banner.innerHTML = '🎯 <strong>Erkannter Soundtrack:</strong> ' + data.soundtrack_info.display + ' <span style="color:#8b929a;">(Quelle: ' + data.soundtrack_info.source + ')</span>';
                    }}

                    if (!data.ok || !data.candidates || data.candidates.length === 0) {{
                        list.innerHTML = '<div style="text-align:center; padding:20px; color:var(--text-muted);">{get_t(cfg, "modal_no_matches")}</div>';
                        return;
                    }}

                    window.modalCandidates = {{}};
                    data.candidates.forEach(c => {{
                        const key = c.dom_id || c.id;
                        window.modalCandidates[key] = c;
                    }});

                    list.innerHTML = data.candidates.map(c => {{
                        const key = c.dom_id || c.id;
                        const srcName = c.source || 'YouTube';
                        const srcBg = srcName === 'SoundCloud' ? '#c2410c' : (srcName === 'Archive.org' ? '#0f766e' : (srcName === 'ThemerrDB' ? '#6d28d9' : '#991b1b'));
                        return `
                        <div class="candidate-row" style="padding:12px; border-bottom:1px solid #2b2f38; display:flex; flex-direction:column; gap:8px;">
                            <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:10px;">
                                <div style="flex:1;">
                                    <div style="font-weight:600; font-size:0.92rem; color:#e4e6eb;">
                                        <span style="display:inline-block; font-size:0.68rem; background:${{srcBg}}; color:#fff; padding:1px 6px; border-radius:4px; margin-right:6px; vertical-align:middle;">${{srcName}}</span>${{c.title}}
                                    </div>
                                    <div style="font-size:0.75rem; color:#8b929a; margin-top:2px;">
                                        ${{c.uploader ? (c.uploader + ' • ') : ''}}{get_t(cfg, "modal_length")}${{c.duration_str}}
                                        • <a href="${{c.url}}" target="_blank" rel="noopener" style="color:#7db2ff; text-decoration:none;">Öffnen ↗</a>
                                    </div>
                                </div>
                                <button type="button" class="btn-sm success" id="btn_apply_${{key}}" style="padding:6px 14px; font-weight:600;" onclick="applyCandidateById('${{key}}')">{get_t(cfg, "modal_apply")}</button>
                            </div>
                            
                            <div style="display:flex; align-items:center; gap:8px; background:#181b20; padding:6px 10px; border-radius:6px; border:1px solid #2d323b;">
                                <audio id="audio_${{key}}" preload="none" src="/api/candidate-stream?v=${{encodeURIComponent(c.url || c.id)}}" ontimeupdate="updateSeek('${{key}}')" onloadedmetadata="initSeek('${{key}}')"></audio>
                                
                                <button type="button" class="btn-sm" id="btn_play_${{key}}" onclick="togglePlay('${{key}}')" style="background:#2b7de9; min-width:32px; padding:4px 8px;" title="Play / Pause">▶</button>
                                <button type="button" class="btn-sm secondary" onclick="seekMid('${{key}}')" style="font-size:0.75rem; padding:4px 8px; white-space:nowrap;" title="{get_t(cfg, 'modal_seek_title')}">{get_t(cfg, "modal_seek_mid")}</button>
                                
                                <input type="range" id="seek_${{key}}" min="0" max="100" value="0" style="flex:1; cursor:pointer; accent-color:#2b7de9;" oninput="onSeekInput('${{key}}')">
                                
                                <span id="time_${{key}}" style="font-size:0.75rem; color:#8b929a; font-family:monospace; min-width:85px; text-align:right;">00:00 / ${{c.duration_str || '--:--'}}</span>
                            </div>
                        </div>
                    `;}}).join('');

                }} catch (e) {{
                    loading.style.display = 'none';
                    list.style.display = 'block';
                    list.innerHTML = '<div style="color:#ff8585; padding:15px;">{get_t(cfg, "modal_search_err")}' + e + '</div>';
                }}
            }}

            async function editOrigTitle(itemId) {{
                const wrap = document.getElementById('orig_wrap_' + itemId);
                if (!wrap) return;
                const currentOrig = wrap.getAttribute('data-orig') || '';
                const localTitle = wrap.getAttribute('data-title') || '';
                const nextVal = prompt('Originaltitel eingeben (leer lassen zum Zurücksetzen):', currentOrig);
                if (nextVal === null) return;
                const cleaned = nextVal.trim();
                try {{
                    const resp = await fetch('/api/update-orig-title/' + encodeURIComponent(itemId), {{
                        method: 'POST',
                        headers: {{ 'Content-Type': 'application/json' }},
                        body: JSON.stringify({{ original_title: cleaned }})
                    }});
                    const data = await resp.json();
                    if (data.ok) {{
                        const saved = (data.original_title || '').trim();
                        wrap.setAttribute('data-orig', saved);
                        if (saved && saved.toLowerCase() !== localTitle.toLowerCase()) {{
                            wrap.innerHTML = ' <small style="color:#9aa4b2; font-weight:normal;">[' + saved.replace(/</g, '&lt;').replace(/>/g, '&gt;') + ']</small>';
                        }} else {{
                            wrap.innerHTML = '';
                        }}
                    }} else {{
                        alert(data.msg || 'Fehler beim Speichern');
                    }}
                }} catch (e) {{
                    alert('Request failed: ' + e);
                }}
            }}

            async function applyCandidateById(candidateId) {{
                const c = (window.modalCandidates && window.modalCandidates[candidateId]) || {{}};
                const btn = document.getElementById('btn_apply_' + candidateId);
                if (btn) {{
                    btn.innerText = '⏳';
                    btn.disabled = true;
                }}

                const itemId = currentModalItemId;
                closeModal('themeModal');

                const staticEl = document.getElementById('status_static_' + itemId);
                const barBox = document.getElementById('prog_bar_box_' + itemId);
                const barTxt = document.getElementById('prog_bar_txt_' + itemId);
                if (staticEl) staticEl.style.display = 'none';
                if (barBox) barBox.style.display = 'block';
                if (barTxt) barTxt.innerText = 'Download gestartet...';

                const fd = new FormData();
                fd.append('custom_input', c.url || ('https://www.youtube.com/watch?v=' + candidateId));
                fd.append('custom_title', c.title || '');

                try {{
                    const resp = await fetch('/api/download-single/' + itemId, {{
                        method: 'POST',
                        body: fd
                    }});
                    const card = document.getElementById('progressCard');
                    if (card) card.style.display = 'block';
                    pollProgress();
                }} catch (e) {{
                    if (barTxt) barTxt.innerText = 'Fehler: ' + e;
                }}
            }}

            async function submitInlineDownload(itemId, formEl) {{
                const inp = formEl.querySelector('input[name="custom_input"]');
                const val = (inp ? inp.value : '').trim();
                if (!val) return;

                const staticEl = document.getElementById('status_static_' + itemId);
                const barBox = document.getElementById('prog_bar_box_' + itemId);
                const barTxt = document.getElementById('prog_bar_txt_' + itemId);
                if (staticEl) staticEl.style.display = 'none';
                if (barBox) barBox.style.display = 'block';
                if (barTxt) barTxt.innerText = 'Download gestartet...';

                const fd = new FormData();
                fd.append('custom_input', val);

                try {{
                    const resp = await fetch('/api/download-single/' + itemId, {{
                        method: 'POST',
                        body: fd
                    }});
                    const card = document.getElementById('progressCard');
                    if (card) card.style.display = 'block';
                    pollProgress();
                }} catch (e) {{
                    if (barTxt) barTxt.innerText = 'Fehler: ' + e;
                }}
            }}

            async function cancelRunningAction() {{
                try {{
                    await fetch('/api/cancel', {{ method: 'POST' }});
                    document.getElementById('progStep').innerText = 'Abbruch angefordert...';
                }} catch (e) {{}}
            }}

            let wasRunning = false;
            let activeActionType = "";
            let reloadTriggered = false;

            async function pollProgress() {{
                try {{
                    const resp = await fetch('/api/progress');
                    const data = await resp.json();
                    const card = document.getElementById('progressCard');
                    const cancelBtn = document.getElementById('btnCancel');
                    const qBox = document.getElementById('queueBox');

                    if (data.is_running) {{
                        wasRunning = true;
                        activeActionType = data.action_type || "scan";

                        if (card) card.style.display = 'block';
                        if (cancelBtn) cancelBtn.style.display = 'inline-flex';
                        
                        document.getElementById('progStep').innerText = (data.action_type === 'download' ? '⬇️ ' : '🔍 ') + data.current_step;
                        document.getElementById('progCount').innerText = data.processed + ' / ' + data.total + ' (' + data.percent + '%)';
                        document.getElementById('progFill').style.width = data.percent + '%';
                        document.getElementById('progItem').innerText = data.current_item_title || '';
                        document.getElementById('progDown').innerText = data.new_downloaded;
                        document.getElementById('progFail').innerText = data.failed;

                        // Zeige Zeilen-Balken nur bei Downloads
                        if (data.action_type === 'download' && data.current_item_id) {{
                            const barBox = document.getElementById('prog_bar_box_' + data.current_item_id);
                            const barFill = document.getElementById('prog_bar_fill_' + data.current_item_id);
                            const barTxt = document.getElementById('prog_bar_txt_' + data.current_item_id);
                            const staticEl = document.getElementById('status_static_' + data.current_item_id);
                            
                            if (barBox && barFill && barTxt) {{
                                barBox.style.display = 'block';
                                if (staticEl) staticEl.style.display = 'none';
                                const itemInfo = (data.item_status && data.item_status[data.current_item_id]) || {{}};
                                const pct = itemInfo.percent || 50;
                                barFill.style.width = pct + '%';
                                barTxt.innerText = itemInfo.step || 'Lädt Theme...';
                            }}
                        }}

                        if (data.action_type === 'download') {{
                            if (qBox) qBox.style.display = 'block';
                            if (data.queue && data.queue.length > 0) {{
                                document.getElementById('queueList').innerText = data.queue.slice(0, 6).join(' • ') + (data.queue.length > 6 ? ' ... (+' + (data.queue.length - 6) + ' weitere)' : '');
                            }} else {{
                                document.getElementById('queueList').innerText = '{get_t(cfg, "no_more_queue")}';
                            }}

                            if (data.recent_finished && data.recent_finished.length > 0) {{
                                document.getElementById('recentList').innerHTML = data.recent_finished.slice(0, 4).map(r => 
                                    '<div style="color:' + (r.ok ? '#5ce69a' : '#ff8585') + '; margin-bottom:2px;">' + (r.ok ? '✓ ' : '✕ ') + '<strong>' + r.title + '</strong>: ' + r.msg + '</div>'
                                ).join('');
                            }}
                        }} else {{
                            if (qBox) qBox.style.display = 'none';
                        }}
                    }} else {{
                        if (cancelBtn) cancelBtn.style.display = 'none';

                        // Ein laufender Vorgang wurde gerade abgeschlossen!
                        if (wasRunning) {{
                            wasRunning = false;
                            const finishedAction = activeActionType;
                            activeActionType = "";

                            if (card) card.style.display = 'block';
                            document.getElementById('progStep').innerText = '✓ ' + (data.current_step || 'Abgeschlossen');
                            document.getElementById('progFill').style.width = '100%';
                            document.getElementById('progDown').innerText = data.new_downloaded;
                            document.getElementById('progFail').innerText = data.failed;

                            // Bei SCAN: Genau 1x die Seite neu laden, damit die frisch erfasste Bibliothek sichtbar wird!
                            if (finishedAction === 'scan' && !reloadTriggered) {{
                                reloadTriggered = true;
                                document.getElementById('progItem').innerText = 'Scan beendet – aktualisiere Tabelle...';
                                setTimeout(() => {{
                                    window.location.href = window.location.href;
                                }}, 1200);
                                return;
                            }}

                            // Bei DOWNLOAD: KEIN Reload!
                            if (finishedAction === 'download') {{
                                document.getElementById('progItem').innerText = 'Download beendet.';
                                setTimeout(() => {{
                                    if (card) card.style.display = 'none';
                                }}, 3500);
                            }}
                        }} else {{
                            // Wenn nichts läuft und nichts gerade abgeschlossen wurde:
                            // Fortschrittskarte bleibt ausgeblendet! Kein Geflacker, kein Reload!
                            if (card && card.style.display !== 'none' && !wasRunning) {{
                                card.style.display = 'none';
                            }}
                        }}
                    }}
                }} catch (e) {{}}
            }}

            setInterval(pollProgress, 1500);
            pollProgress();
        </script>
    </body>
    </html>
    """

@app.post("/settings")
def update_settings(
    jellyfin_url: str = Form(""),
    jellyfin_api_key: str = Form(""),
    plex_url: str = Form(""),
    plex_token: str = Form(""),
    custom_bg_url: str = Form(""),
    min_duration_sec: int = Form(25),
    max_duration_sec: int = Form(270),
    audio_fade: Optional[str] = Form(None),
    ui_language: str = Form("de"),
    scan_interval_hours: int = Form(12)
):
    cfg = load_config()
    cfg["jellyfin_url"] = clean_url_input(jellyfin_url)
    cfg["jellyfin_api_key"] = jellyfin_api_key.strip()
    cfg["plex_url"] = clean_url_input(plex_url)
    cfg["plex_token"] = plex_token.strip()
    if custom_bg_url.strip():
        cfg["custom_bg_url"] = custom_bg_url.strip()
    cfg["min_duration_sec"] = min_duration_sec
    cfg["max_duration_sec"] = max_duration_sec
    cfg["audio_fade"] = bool(audio_fade)
    cfg["ui_language"] = ui_language.strip() or "de"
    cfg["scan_interval_hours"] = scan_interval_hours

    save_config(cfg)
    threading.Thread(target=run_scan, kwargs={"scope": "all"}, daemon=True).start()
    return RedirectResponse("/?settings=saved", status_code=303)

@app.get("/", response_class=HTMLResponse)
def index(q: str = "", filter_status: str = "all", tab: str = "filme", settings: str = ""):
    cfg = load_config()
    bg_url = cfg.get("custom_bg_url") or "https://images.unsplash.com/photo-1536440136628-849c177e76a1?q=80&w=2025&auto=format&fit=crop"
    state = load_state()
    all_items = list(state["items"].values())

    clean_tab = normalize_tab(tab)

    total_filme = sum(1 for i in all_items if i.get("type") == "Film")
    filme_ok = sum(1 for i in all_items if i.get("type") == "Film" and i.get("has_theme"))
    filme_miss = total_filme - filme_ok

    total_serien = sum(1 for i in all_items if i.get("type") == "Serie")
    serien_ok = sum(1 for i in all_items if i.get("type") == "Serie" and i.get("has_theme"))
    serien_miss = total_serien - serien_ok

    total_cols = sum(1 for i in all_items if i.get("type") == "Collection")
    cols_ok = sum(1 for i in all_items if i.get("type") == "Collection" and i.get("has_theme"))
    cols_miss = total_cols - cols_ok

    scanned_folders = state.get("folders", [])

    type_map = {"movies": "Film", "shows": "Serie", "collections": "Collection", "filme": "Film", "serien": "Serie"}
    current_scope = type_map.get(clean_tab, "Film")

    tab_items = [i for i in all_items if i.get("type") == current_scope]
    tab_total = len(tab_items)
    tab_ok = sum(1 for i in tab_items if i.get("has_theme"))
    tab_miss = tab_total - tab_ok

    items = tab_items
    if q:
        items = [
            i for i in items
            if q.lower() in i.get("title", "").lower() or q.lower() in (i.get("original_title") or "").lower() or q.lower() in (st_cache.get(i.get("id", ""), {}).get("resolved_orig_title") or "").lower()
        ]
    if filter_status == "missing":
        items = [i for i in items if not i.get("has_theme")]
    elif filter_status == "ok":
        items = [i for i in items if i.get("has_theme")]

    items.sort(key=lambda x: (x.get("has_theme", False), x.get("title", "").lower()))
    st_cache = state.get("soundtrack_cache", {})

    del_confirm_msg = get_t(cfg, "btn_delete_confirm")
    rows = ""
    for it in items:
        iid = it["id"]
        has_theme = bool(it.get("has_theme"))
        st_hint = ""
        c_info = st_cache.get(iid)
        if c_info and c_info.get("display"):
            st_hint = f"<div style='font-size:0.75rem; color:#7db2ff; margin-top:2px;'>🎯 {c_info['display']} <span style='color:#8b929a;'>({c_info.get('source')})</span></div>"
        orig_val = (it.get("original_title") or (c_info.get("resolved_orig_title") if c_info else "") or "").strip()
        orig_hint = (
            f" <small style='color:#9aa4b2; font-weight:normal;'>[{orig_val}]</small>"
            if orig_val and orig_val.lower() != it["title"].lower()
            else ""
        )

        badge = (
            f'<span class="badge ok">{get_t(cfg, "status_present")}</span>'
            if has_theme
            else f'<span class="badge miss">{get_t(cfg, "status_missing")}</span>'
        )
        player = (
            f'<audio controls preload="none" src="/audio/{iid}?t={int(time.time())}"></audio>'
            if has_theme
            else "-"
        )

        if has_theme:
            v_title = it.get("video_title") or it.get("status") or "theme.mp3"
            if v_title in ("Vorhanden", "Present", "Heruntergeladen", "Downloaded", "Manueller Link"):
                v_title = "theme.mp3"
            sub_info = f"<div style='font-size:0.75rem; color:#5ce69a; margin-top:3px;'>🎵 {v_title}</div>"
        else:
            err_msg = it.get("status") or ""
            if err_msg and err_msg not in ("Fehlt", "Missing", "Vorhanden", "Present"):
                sub_info = f"<div style='font-size:0.75rem; color:#ff8585; margin-top:3px;'>⚠️ {err_msg}</div>"
            else:
                sub_info = ""

        rows += f"""
        <tr id="row_{iid}">
            <td style="width: 50px; padding: 6px;">
                <img src="/poster/{iid}" style="width: 44px; height: 64px; object-fit: cover; border-radius: 4px; display: block;" loading="lazy" alt="Cover">
            </td>
            <td>
                <strong>{it['title']}</strong><span id="orig_wrap_{iid}" data-orig="{html.escape(orig_val, quote=True)}" data-title="{html.escape(it['title'], quote=True)}">{orig_hint}</span><button type="button" onclick="editOrigTitle('{iid}')" title="Originaltitel bearbeiten / Edit original title" style="background:none; border:none; color:#7d8590; cursor:pointer; padding:0 3px; font-size:0.76rem; vertical-align:middle;">✏️</button> <small>({it.get('year') or '-'})</small><br>
                <span class="meta">{it.get('source', 'Jellyfin')} • <code>{it.get('dir') or it.get('path', '')}</code></span>
                {st_hint}
            </td>
            <td style="min-width: 160px;">
                <div id="status_box_{iid}">
                    <div id="status_static_{iid}">
                        {badge}
                        {sub_info}
                    </div>
                    <div id="prog_bar_box_{iid}" style="display:none; margin-top:2px;">
                        <span class="badge" style="background:#2563eb; color:#fff; font-size:0.7rem;">⏳ LÄDT THEME...</span>
                        <div class="mini-bar">
                            <div id="prog_bar_fill_{iid}" class="mini-bar-fill" style="width:0%;"></div>
                        </div>
                        <div id="prog_bar_txt_{iid}" style="color:#7db2ff; font-size:0.72rem; margin-top:3px;">Processing...</div>
                    </div>
                </div>
            </td>
            <td>{player}</td>
            <td style="white-space: nowrap;">
                <div style="display:inline-flex; gap:4px; align-items:center;">
                    <button type="button" class="btn-sm" style="background:#5c3b99;" onclick="openThemeModal('{iid}')" title="{get_t(cfg, 'btn_select_title')}">{get_t(cfg, "btn_select")}</button>
                    <form onsubmit="event.preventDefault(); submitInlineDownload('{iid}', this);" class="inline-form">
                        <input type="text" name="custom_input" placeholder="{get_t(cfg, 'btn_dl_placeholder')}" style="width:115px; font-size:0.8rem; padding:4px 6px;">
                        <button type="submit" class="btn-sm" title="{get_t(cfg, 'btn_dl_title')}">▶️</button>
                    </form>
                    <form method="post" action="/scan-single/{iid}" style="display:inline;" onsubmit="this.querySelector('button').innerText='⏳';">
                        <input type="hidden" name="tab" value="{clean_tab}">
                        <input type="hidden" name="filter_status" value="{filter_status}">
                        <input type="hidden" name="q" value="{q}">
                        <button type="submit" class="btn-sm secondary" title="{get_t(cfg, 'btn_recheck_title')}">🔄</button>
                    </form>
                    <form method="post" action="/delete/{iid}" style="display:inline;" onsubmit="return confirm('{del_confirm_msg}');">
                        <input type="hidden" name="tab" value="{clean_tab}">
                        <input type="hidden" name="filter_status" value="{filter_status}">
                        <input type="hidden" name="q" value="{q}">
                        <button type="submit" class="btn-sm danger" title="{get_t(cfg, 'btn_delete_title')}">✕</button>
                    </form>
                </div>
            </td>
        </tr>
        """

    saved_banner = f'<div class="banner">{get_t(cfg, "settings_saved_banner")}</div>' if settings == "saved" else ""
    folder_list_html = "".join(f"<li style='margin-bottom:6px;'><code>{f}</code></li>" for f in scanned_folders) or "<li>{lib_empty_placeholder}</li>"

    scope_label = "Movies" if current_scope == "Film" else ("TV Shows" if current_scope == "Serie" else "Collections")

    return f"""
    <!doctype html>
    <html lang="de">
    <head>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>Theme Fetcher</title>
        <style>
            :root {{
                --bg: #05070a;
                --card-bg: rgba(10, 14, 22, 0.35);
                --card-hover: rgba(20, 28, 42, 0.55);
                --border: rgba(255, 255, 255, 0.12);
                --text: #ffffff;
                --text-muted: #b4bfce;
                --primary: #3b82f6;
                --primary-hover: #2563eb;
                --danger: #ef4444;
                --danger-hover: #dc2626;
                --success: #10b981;
                --success-bg: rgba(16, 185, 129, 0.28);
                --success-text: #34d399;
                --miss-bg: rgba(239, 68, 68, 0.28);
                --miss-text: #fca5a5;
            }}
            * {{ box-sizing: border-box; }}
            body {{
                font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
                background:
                    linear-gradient(180deg, rgba(5, 7, 10, 0.25) 0%, rgba(5, 7, 10, 0.45) 50%, rgba(5, 7, 10, 0.70) 100%),
                    url('{bg_url}') center center / cover no-repeat fixed;
                background-color: var(--bg);
                color: var(--text);
                margin: 0;
                padding: 24px;
                min-height: 100vh;
                text-shadow: 0 1px 3px rgba(0, 0, 0, 0.85);
            }}
            .header {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; flex-wrap: wrap; gap: 14px; }}
            h1 {{ margin: 0; font-size: 1.6rem; letter-spacing: -0.5px; display: flex; align-items: center; gap: 8px; }}
            .stats {{ color: var(--text-muted); font-size: 0.95rem; margin-top: 4px; }}
            button, .btn {{ background: var(--primary); color: white; border: none; padding: 8px 14px; border-radius: 6px; cursor: pointer; font-weight: 500; font-size: 0.9rem; text-decoration: none; display: inline-flex; align-items: center; gap: 6px; }}
            button:hover, .btn:hover {{ background: var(--primary-hover); }}
            button.secondary, .btn.secondary {{ background: #2a2e36; color: var(--text); }}
            button.secondary:hover, .btn.secondary:hover {{ background: #353b45; }}
            button.success, .btn.success {{ background: var(--success); }}
            button.success:hover, .btn.success:hover {{ background: #218838; }}
            button.danger, .btn.danger {{ background: var(--danger); }}
            button.danger:hover, .btn.danger:hover {{ background: #a82e2e; }}
            .btn-sm {{ padding: 4px 8px; font-size: 0.8rem; border-radius: 4px; }}
            input[type="text"], input[type="number"], select {{ background: #1e2126; border: 1px solid #343840; color: #fff; padding: 7px 10px; border-radius: 6px; font-size: 0.85rem; }}
            input[type="text"]:focus, select:focus {{ outline: none; border-color: var(--primary); }}
            table {{ width: 100%; border-collapse: collapse; background: var(--card-bg); backdrop-filter: blur(6px); -webkit-backdrop-filter: blur(6px); border: 1px solid var(--border); border-radius: 12px; overflow: hidden; margin-top: 14px; box-shadow: 0 12px 40px rgba(0,0,0,0.6); }}
            th, td {{ padding: 10px 14px; border-bottom: 1px solid var(--border); text-align: left; vertical-align: middle; }}
            th {{ background: rgba(10, 14, 20, 0.45); backdrop-filter: blur(8px); -webkit-backdrop-filter: blur(8px); font-size: 0.8rem; text-transform: uppercase; color: var(--text-muted); letter-spacing: 0.5px; }}
            tr:hover td {{ background: var(--card-hover); }}
            .meta {{ font-size: 0.75rem; color: #8b929a; }}
            .badge {{ padding: 3px 8px; border-radius: 4px; font-size: 0.75rem; font-weight: 600; text-transform: uppercase; letter-spacing: 0.5px; display:inline-block; }}
            .badge.ok {{ background: var(--success-bg); color: var(--success-text); }}
            .badge.miss {{ background: var(--miss-bg); color: var(--miss-text); }}
            .inline-form {{ display: inline-flex; gap: 4px; }}
            audio {{ height: 32px; width: 190px; }}
            .banner {{ background: #1d4d32; color: #5ce69a; padding: 10px 16px; border-radius: 6px; margin-bottom: 16px; font-weight: 500; }}
            
            /* HIGH-END PROGRESS & DOWNLOAD BAR */
            @keyframes shimmer {{
                0% {{ background-position: -200% 0; }}
                100% {{ background-position: 200% 0; }}
            }}
            @keyframes pulseBorder {{
                0%, 100% {{ border-color: rgba(59, 130, 246, 0.4); box-shadow: 0 8px 30px rgba(59, 130, 246, 0.25); }}
                50% {{ border-color: rgba(16, 185, 129, 0.6); box-shadow: 0 8px 30px rgba(16, 185, 129, 0.35); }}
            }}
            .progress-card {{
                background: rgba(12, 16, 24, 0.85);
                backdrop-filter: blur(20px);
                -webkit-backdrop-filter: blur(20px);
                border: 1px solid rgba(59, 130, 246, 0.4);
                border-radius: 12px;
                padding: 18px 22px;
                margin-bottom: 20px;
                box-shadow: 0 12px 36px rgba(0,0,0,0.6);
                animation: pulseBorder 4s infinite ease-in-out;
            }}
            .progress-bar-bg {{
                background: #141820;
                height: 14px;
                border-radius: 7px;
                overflow: hidden;
                margin: 12px 0 10px 0;
                border: 1px solid rgba(255, 255, 255, 0.08);
                box-shadow: inset 0 2px 4px rgba(0,0,0,0.5);
            }}
            .progress-bar-fill {{
                background: linear-gradient(90deg, #3b82f6 0%, #06b6d4 50%, #10b981 100%);
                background-size: 200% 100%;
                animation: shimmer 2.5s infinite linear;
                height: 100%;
                width: 0%;
                transition: width 0.4s ease;
                border-radius: 7px;
                box-shadow: 0 0 14px rgba(16, 185, 129, 0.5);
            }}
            .queue-box {{
                background: rgba(10, 14, 20, 0.6);
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 8px;
                padding: 12px;
                margin-top: 14px;
                font-size: 0.85rem;
            }}
            .mini-bar {{
                background: #141820;
                height: 6px;
                border-radius: 3px;
                overflow: hidden;
                margin-top: 6px;
                width: 135px;
                border: 1px solid rgba(255, 255, 255, 0.12);
            }}
            .mini-bar-fill {{
                background: linear-gradient(90deg, #3b82f6, #10b981);
                height: 100%;
                width: 0%;
                transition: width 0.3s;
            }}
            
            /* TABS */
            .tab-nav {{ display: flex; gap: 8px; margin-bottom: 14px; border-bottom: 1px solid var(--border); padding-bottom: 8px; flex-wrap: wrap; }}
            .tab-btn {{ background: transparent; color: var(--text-muted); border: 1px solid transparent; padding: 8px 16px; border-radius: 6px; font-size: 0.95rem; cursor: pointer; text-decoration: none; font-weight: 600; }}
            .tab-btn:hover {{ background: #20242b; color: #fff; }}
            .tab-btn.active {{ background: #2b7de9; color: #fff; }}
            
            /* FILTER PILLS */
            .pill-filter {{ display: flex; gap: 8px; align-items: center; flex-wrap:wrap; }}
            .pill {{ background: #20242b; color: var(--text-muted); border: 1px solid #2d323b; padding: 5px 12px; border-radius: 20px; font-size: 0.85rem; text-decoration: none; font-weight: 500; cursor: pointer; }}
            .pill:hover {{ color: #fff; border-color: #3f4552; }}
            .pill.active {{ background: #2b7de9; color: #fff; border-color: #2b7de9; }}
            .pill.miss.active {{ background: #c93b3b; color: #fff; border-color: #c93b3b; }}
            .pill.ok.active {{ background: #28a745; color: #fff; border-color: #28a745; }}

            /* MODAL DIALOG */
            .modal-backdrop {{ position: fixed; top: 0; left: 0; width: 100%; height: 100%; background: rgba(0, 0, 0, 0.75); display: none; align-items: center; justify-content: center; z-index: 1000; }}
            .modal {{ background: rgba(18, 22, 29, 0.94); backdrop-filter: blur(20px); -webkit-backdrop-filter: blur(20px); border: 1px solid rgba(255, 255, 255, 0.12); border-radius: 12px; width: 92%; max-width: 680px; padding: 24px; box-shadow: 0 16px 40px rgba(0,0,0,0.6); max-height: 90vh; overflow-y: auto; }}
            .modal h2 {{ margin-top: 0; font-size: 1.2rem; border-bottom: 1px solid var(--border); padding-bottom: 10px; display: flex; justify-content: space-between; align-items: center; }}
            .modal-close {{ background: transparent; color: var(--text-muted); border: none; font-size: 1.4rem; cursor: pointer; padding: 0 4px; }}
            .modal-close:hover {{ color: #fff; }}
            .candidate-row {{ background: #121417; border: 1px solid #282d37; border-radius: 6px; padding: 10px 12px; margin-bottom: 10px; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }}
        </style>
    </head>
    <body>
        <div class="header">
            <div>
                <h1>🎵 Theme Fetcher <span style="font-size:0.75rem; background:#2b7de9; color:#fff; padding:2px 8px; border-radius:12px; vertical-align:middle; font-weight:600;">v50</span></h1>
                <div class="stats">{get_t(cfg, "movies")}: {filme_ok}/{total_filme} • {get_t(cfg, "shows")}: {serien_ok}/{total_serien} • {get_t(cfg, "collections")}: {cols_ok}/{total_cols}</div>
            </div>
            <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap;">
                <div style="display:inline-flex; border:1px solid #343840; border-radius:6px; overflow:hidden; margin-right:4px;"><a href="/set-language?lang=en&tab={clean_tab}&filter_status={filter_status}&q={q}" style="padding:6px 10px; font-size:0.8rem; text-decoration:none; font-weight:600; background:{'#2b7de9' if cfg.get('ui_language','en')=='en' else '#1e2126'}; color:#fff;">🇬🇧 EN</a><a href="/set-language?lang=de&tab={clean_tab}&filter_status={filter_status}&q={q}" style="padding:6px 10px; font-size:0.8rem; text-decoration:none; font-weight:600; background:{'#2b7de9' if cfg.get('ui_language','en')=='de' else '#1e2126'}; color:#fff;">🇩🇪 DE</a></div><a href="/settings" class="btn secondary">⚙️ {get_t(cfg, "settings")}</a>

                <form method="post" action="/scan" style="display:inline;">
                    <input type="hidden" name="scope" value="{current_scope}">
                    <input type="hidden" name="tab" value="{clean_tab}">
                    <input type="hidden" name="filter_status" value="{filter_status}">
                    <input type="hidden" name="q" value="{q}">
                    <button type="submit">{get_t(cfg, "scan_only", scope=scope_label)}</button>
                </form>

                <form method="post" action="/scan" style="display:inline;">
                    <input type="hidden" name="scope" value="all">
                    <input type="hidden" name="tab" value="{clean_tab}">
                    <input type="hidden" name="filter_status" value="{filter_status}">
                    <input type="hidden" name="q" value="{q}">
                    <button type="submit" class="secondary">{get_t(cfg, "scan_all")}</button>
                </form>

                <form method="post" action="/download" style="display:inline;">
                    <input type="hidden" name="scope" value="{current_scope}">
                    <input type="hidden" name="tab" value="{clean_tab}">
                    <input type="hidden" name="filter_status" value="{filter_status}">
                    <input type="hidden" name="q" value="{q}">
                    <button type="submit" class="success">{get_t(cfg, "download_missing", scope=scope_label, count=tab_miss)}</button>
                </form>

                <button type="button" id="btnCancel" class="danger" style="display:none;" onclick="cancelRunningAction()">{get_t(cfg, "cancel")}</button>
            </div>
        </div>

        {saved_banner}

        <!-- LIVE FORTSCHRITTS- & WARTESCHLANGEN-KARTE -->
        <div id="progressCard" class="progress-card" style="display:none;">
            <div style="display:flex; justify-content:space-between; align-items:center;">
                <strong id="progStep" style="font-size:1.05rem;">{get_t(cfg, "op_in_progress")}</strong>
                <span id="progCount" style="color:var(--text-muted); font-size:0.95rem; font-weight:600;">0 / 0</span>
            </div>
            <div class="progress-bar-bg">
                <div id="progFill" class="progress-bar-fill"></div>
            </div>
            <div style="display:flex; justify-content:space-between; font-size:0.85rem; color:var(--text-muted);">
                <span id="progItem">{get_t(cfg, "processing")}</span>
                <span>{get_t(cfg, "downloaded_stat")}: <strong id="progDown" style="color:#5ce69a;">0</strong> | {get_t(cfg, "failed_stat")}: <strong id="progFail" style="color:#ff8585;">0</strong></span>
            </div>

            <div id="queueBox" class="queue-box" style="display:none;">
                <div style="font-weight:600; margin-bottom:6px; color:#7db2ff;">{get_t(cfg, "next_in_queue")}</div>
                <div id="queueList" style="color:var(--text-muted); font-size:0.8rem; margin-bottom:10px;">-</div>
                <div style="font-weight:600; margin-bottom:4px; color:#5ce69a;">{get_t(cfg, "recently_finished")}</div>
                <div id="recentList" style="font-size:0.8rem;">-</div>
            </div>
        </div>

        <!-- REITER / TABS -->
        <div class="tab-nav">
            <a href="/?tab=movies&filter_status={filter_status}{f'&q={q}' if q else ''}" class="tab-btn {'active' if clean_tab in ('movies', 'filme') else ''}">🎬 {get_t(cfg, "movies")} ({filme_ok}/{total_filme})</a>
            <a href="/?tab=shows&filter_status={filter_status}{f'&q={q}' if q else ''}" class="tab-btn {'active' if clean_tab in ('shows', 'serien') else ''}">📺 {get_t(cfg, "shows")} ({serien_ok}/{total_serien})</a>
            <a href="/?tab=collections&filter_status={filter_status}{f'&q={q}' if q else ''}" class="tab-btn {'active' if clean_tab=='collections' else ''}">📁 {get_t(cfg, "collections")} ({cols_ok}/{total_cols})</a>
            <a href="/?tab=libraries" class="tab-btn {'active' if clean_tab in ('libraries', 'ordner') else ''}">📂 {get_t(cfg, "libraries")} ({len(scanned_folders)})</a>
        </div>

        {'<!-- ORDNER TAB -->' if clean_tab in ('libraries', 'ordner') else ''}
        <div style="display: {'block' if clean_tab in ('libraries', 'ordner') else 'none'}; background:var(--card-bg); padding:20px; border-radius:8px;">
            <h3 style="margin-top:0;">{get_t(cfg, "lib_title")}</h3>
            <p style="color:var(--text-muted); font-size:0.9rem;">{get_t(cfg, "lib_desc")}</p>
            <ul style="line-height:1.8; font-size:0.95rem;">
                {folder_list_html}
            </ul>
        </div>

        <!-- FILTER-LEISTE & TABELLE -->
        <div style="display: {'none' if clean_tab in ('libraries', 'ordner') else 'block'};">
            <div style="background:var(--card-bg); padding:12px; border-radius:8px; margin-bottom:14px; display:flex; gap:14px; align-items:center; justify-content:space-between; flex-wrap:wrap;">
                
                <div class="pill-filter">
                    <span style="font-size:0.85rem; color:var(--text-muted); margin-right:4px;">{get_t(cfg, "filter_label")}</span>
                    <a href="/?tab={clean_tab}&filter_status=all{f'&q={q}' if q else ''}" class="pill {'active' if filter_status=='all' else ''}">{get_t(cfg, "all_pill", count=tab_total)}</a>
                    <a href="/?tab={clean_tab}&filter_status=missing{f'&q={q}' if q else ''}" class="pill miss {'active' if filter_status=='missing' else ''}">{get_t(cfg, "missing_pill", count=tab_miss)}</a>
                    <a href="/?tab={clean_tab}&filter_status=ok{f'&q={q}' if q else ''}" class="pill ok {'active' if filter_status=='ok' else ''}">{get_t(cfg, "present_pill", count=tab_ok)}</a>
                </div>

                <form method="get" action="/" style="display:flex; gap:6px; align-items:center;">
                    <input type="hidden" name="tab" value="{clean_tab}">
                    <input type="hidden" name="filter_status" value="{filter_status}">
                    <input type="text" name="q" value="{q}" placeholder="{get_t(cfg, 'search_placeholder', scope=scope_label)}" style="width:200px;">
                    <button type="submit" class="btn-sm">{get_t(cfg, "search_btn")}</button>
                    {f'<a href="/?tab={clean_tab}&filter_status={filter_status}" class="btn-sm secondary">✕</a>' if q else ''}
                </form>
            </div>

            <table>
                <thead>
                    <tr>
                        <th style="width:50px;">{get_t(cfg, "th_cover")}</th>
                        <th>{get_t(cfg, "th_title_path")}</th>
                        <th>{get_t(cfg, "th_status")}</th>
                        <th>{get_t(cfg, "th_preview")}</th>
                        <th>{get_t(cfg, "th_actions")}</th>
                    </tr>
                </thead>
                <tbody>{rows or f'<tr><td colspan="5" style="text-align:center; padding:30px; color:var(--text-muted);">{get_t(cfg, "no_entries", scope=scope_label)}</td></tr>'}</tbody>
            </table>
        </div>

        <!-- THEME AUSWAHL-MODAL -->
        <div id="themeModal" class="modal-backdrop">
            <div class="modal">
                <h2>
                    <span id="themeModalTitle">{get_t(cfg, "modal_title", title="")}</span>
                    <button class="modal-close" onclick="closeModal('themeModal')">&times;</button>
                </h2>
                
                <div id="themeMetadataBanner" style="display:none; background:#192636; border:1px solid #2b4566; color:#7db2ff; padding:8px 12px; border-radius:6px; margin: 10px 0; font-size:0.85rem;"></div>

                <div style="display:flex; gap:6px; margin: 12px 0 8px 0; flex-wrap:wrap; align-items:center;">
                    <div style="position:relative; flex:1; min-width:200px; display:flex;">
                        <input type="text" id="themeSearchInput" placeholder="{get_t(cfg, 'modal_search_placeholder')}" style="flex:1; padding-right:28px;" onkeydown="if(event.key==='Enter'){{event.preventDefault(); fetchCandidates(false);}}">
                        <button type="button" onclick="document.getElementById('themeSearchInput').value=''; document.getElementById('themeSearchInput').focus();" title="Eingabefeld leeren" style="position:absolute; right:4px; top:50%; transform:translateY(-50%); background:transparent; border:none; color:#8b929a; cursor:pointer; font-size:0.9rem; padding:2px 6px;">✕</button>
                    </div>
                    <select id="themeSourceSelect" onchange="fetchCandidates(false)" style="padding:7px 10px; font-size:0.85rem; background:#1c2028; color:#e4e6eb; border:1px solid #323846; border-radius:6px;">
                        <option value="all">🌐 Alle (YT + SC + Archive)</option>
                        <option value="youtube">▶ YouTube</option>
                        <option value="soundcloud">☁️ SoundCloud</option>
                        <option value="archive">🏛️ Archive.org</option>
                    </select>
                    <button type="button" class="btn-sm" onclick="fetchCandidates(false)">{get_t(cfg, "modal_search_btn")}</button>
                </div>
                <div id="themeQuickChips" style="display:none; gap:6px; flex-wrap:wrap; margin-bottom:12px;"></div>

                <div id="themeModalLoading" style="padding:25px; text-align:center; color:var(--text-muted);">
                    Suche Soundtrack-Kandidaten auf YouTube, SoundCloud & Archive.org...
                </div>

                <div id="themeModalList" style="display:none;"></div>

                <div style="margin-top:16px; border-top:1px solid #2b2f38; padding-top:12px;">
                    <button type="button" class="btn-sm secondary" onclick="toggleLocalExtractBox()" style="width:100%; text-align:left; display:flex; justify-content:space-between; align-items:center; padding:8px 12px;">
                        <span>🎞️ Aus lokaler Videodatei extrahieren (Fallback)</span>
                        <span id="localExtractChevron">▼</span>
                    </button>
                    <div id="localExtractBox" style="display:none; margin-top:10px; background:#14171c; border:1px solid #2b2f38; border-radius:6px; padding:12px;">
                        <div id="localExtractStatus" style="font-size:0.82rem; color:#8b929a;">Lade Video-Informationen...</div>
                        <div id="localExtractControls" style="display:none; margin-top:10px;">
                            <div id="localExtractPresets" style="display:flex; gap:6px; flex-wrap:wrap; margin-bottom:10px;"></div>
                            <div style="display:flex; gap:8px; flex-wrap:wrap; align-items:flex-end;">
                                <div>
                                    <label style="display:block; font-size:0.75rem; color:#8b929a; margin-bottom:3px;">Startzeit (MM:SS / HH:MM:SS)</label>
                                    <input type="text" id="localStartInput" value="00:00" style="width:120px; padding:5px 8px;" onkeydown="if(event.key==='Enter'){{event.preventDefault(); previewLocalAudio();}}">
                                </div>
                                <div>
                                    <label style="display:block; font-size:0.75rem; color:#8b929a; margin-bottom:3px;">Länge (Sek.)</label>
                                    <input type="number" id="localDurInput" value="60" min="10" max="270" style="width:80px; padding:5px 8px;" onkeydown="if(event.key==='Enter'){{event.preventDefault(); previewLocalAudio();}}">
                                </div>
                                <button type="button" class="btn-sm" id="btnPreviewLocalExtract" onclick="previewLocalAudio()" style="padding:6px 12px;">▶ Vorhören</button>
                                <button type="button" class="btn-sm success" id="btnSaveLocalExtract" onclick="saveLocalAudio()" style="padding:6px 12px;">✓ Als theme.mp3 speichern</button>
                            </div>
                            <div id="localPreviewStatus" style="display:none; font-size:0.78rem; margin-top:8px;"></div>
                            <div id="localAudioWrap" style="display:none; margin-top:8px;">
                                <audio id="localExtractAudio" controls style="width:100%; height:34px;"></audio>
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        </div>

        <script>
            let currentModalItemId = null;

            // Audio-Autostopp & 50% Standard-Lautstärke
            document.addEventListener('play', function(e){{
                e.target.volume = 0.5; // Angenehme Standard-Lautstärke
                var audios = document.getElementsByTagName('audio');
                for(var i = 0, len = audios.length; i < len; i++){{
                    if(audios[i] != e.target){{
                        audios[i].pause();
                    }}
                }}
            }}, true);

            function formatTimeSec(sec) {{
                if (isNaN(sec) || sec < 0) return '00:00';
                const m = Math.floor(sec / 60);
                const s = Math.floor(sec % 60);
                return (m < 10 ? '0' : '') + m + ':' + (s < 10 ? '0' : '') + s;
            }}

            function togglePlay(id) {{
                const audio = document.getElementById('audio_' + id);
                const btn = document.getElementById('btn_play_' + id);
                if (!audio) return;
                if (audio.paused) {{
                    audio.volume = 0.5;
                    document.querySelectorAll('audio').forEach(a => {{ if (a !== audio) a.pause(); }});
                    document.querySelectorAll('[id^="btn_play_"]').forEach(b => {{ b.innerText = '▶'; }});
                    if (btn) btn.innerText = '⏳';
                    audio.play().then(() => {{
                        if (btn) btn.innerText = '⏸';
                    }}).catch(e => {{
                        console.error('Audio Play Error:', e);
                        if (btn) {{
                            btn.innerText = '⚠️';
                            btn.title = 'Audio-Stream nicht verfügbar. Klicke rechts auf "Auf YouTube öffnen" oder wähle einen anderen Treffer!';
                        }}
                    }});
                }} else {{
                    audio.pause();
                    if (btn) btn.innerText = '▶';
                }}
            }}

            function seekMid(id) {{
                const audio = document.getElementById('audio_' + id);
                if (!audio) return;
                if (audio.duration && !isNaN(audio.duration) && audio.duration > 0) {{
                    audio.currentTime = audio.duration / 2;
                }} else {{
                    audio.currentTime = 45;
                }}
                if (audio.paused) {{
                    togglePlay(id);
                }}
            }}

            function onSeekInput(id) {{
                const audio = document.getElementById('audio_' + id);
                const slider = document.getElementById('seek_' + id);
                if (!audio || !slider) return;
                if (audio.duration && !isNaN(audio.duration)) {{
                    audio.currentTime = (slider.value / 100) * audio.duration;
                }}
            }}

            function updateSeek(id) {{
                const audio = document.getElementById('audio_' + id);
                const slider = document.getElementById('seek_' + id);
                const timeSpan = document.getElementById('time_' + id);
                const btn = document.getElementById('btn_play_' + id);
                if (!audio || !slider) return;

                if (audio.paused && btn && btn.innerText !== '▶') {{
                    btn.innerText = '▶';
                }} else if (!audio.paused && btn && btn.innerText !== '⏸') {{
                    btn.innerText = '⏸';
                }}

                if (audio.duration && !isNaN(audio.duration) && audio.duration > 0) {{
                    slider.value = (audio.currentTime / audio.duration) * 100;
                    if (timeSpan) {{
                        timeSpan.innerText = formatTimeSec(audio.currentTime) + ' / ' + formatTimeSec(audio.duration);
                    }}
                }}
            }}

            function initSeek(id) {{
                const audio = document.getElementById('audio_' + id);
                const timeSpan = document.getElementById('time_' + id);
                if (audio && timeSpan && audio.duration && !isNaN(audio.duration)) {{
                    timeSpan.innerText = '00:00 / ' + formatTimeSec(audio.duration);
                }}
            }}

            async function toggleLocalExtractBox() {{
                const box = document.getElementById('localExtractBox');
                const chev = document.getElementById('localExtractChevron');
                if (!box) return;
                if (box.style.display === 'none') {{
                    box.style.display = 'block';
                    if (chev) chev.innerText = '▲';
                    await loadLocalVideoInfo();
                }} else {{
                    box.style.display = 'none';
                    if (chev) chev.innerText = '▼';
                }}
            }}

            async function loadLocalVideoInfo() {{
                const statusEl = document.getElementById('localExtractStatus');
                const ctrlEl = document.getElementById('localExtractControls');
                const presetsEl = document.getElementById('localExtractPresets');
                if (!statusEl || !currentModalItemId) return;
                statusEl.innerText = 'Analysiere lokale Videodatei (Kapitel & Dauer)...';
                ctrlEl.style.display = 'none';
                try {{
                    const resp = await fetch('/api/local-video-info/' + currentModalItemId);
                    const data = await resp.json();
                    if (!data.ok) {{
                        statusEl.innerHTML = '<span style="color:#ff8585;">' + (data.msg || 'Nicht verfügbar') + '</span>';
                        return;
                    }}
                    statusEl.innerHTML = '📄 <strong>' + data.filename + '</strong> <span style="color:#8b929a;">(Dauer: ' + data.duration_str + ')</span>';
                    ctrlEl.style.display = 'block';
                    const chips = [];
                    (data.chapters || []).forEach(ch => {{
                        chips.push({{ label: '📌 ' + ch.title + ' (' + ch.start_str + ')', start_str: ch.start_str, duration: ch.duration }});
                    }});
                    (data.presets || []).forEach(pr => {{
                        chips.push({{ label: '⏱ ' + pr.label, start_str: pr.start_str, duration: pr.duration }});
                    }});
                    presetsEl.innerHTML = chips.map(c =>
                        `<button type="button" class="btn-sm secondary" style="font-size:0.74rem; padding:3px 8px;" onclick="selectLocalPreset('${{c.start_str}}', ${{c.duration}})">${{c.label}}</button>`
                    ).join('');
                    if (chips.length > 0) {{
                        document.getElementById('localStartInput').value = chips[0].start_str;
                        document.getElementById('localDurInput').value = chips[0].duration;
                    }}
                }} catch (e) {{
                    statusEl.innerHTML = '<span style="color:#ff8585;">Fehler: ' + e + '</span>';
                }}
            }}

            function selectLocalPreset(startStr, dur) {{
                document.getElementById('localStartInput').value = startStr;
                document.getElementById('localDurInput').value = dur;
                previewLocalAudio();
            }}

            async function previewLocalAudio() {{
                const startVal = document.getElementById('localStartInput').value.trim() || '00:00';
                const durRaw = parseInt(document.getElementById('localDurInput').value || '60', 10);
                const durVal = isNaN(durRaw) ? 60 : Math.max(10, Math.min(270, durRaw));
                const wrap = document.getElementById('localAudioWrap');
                const audio = document.getElementById('localExtractAudio');
                const btn = document.getElementById('btnPreviewLocalExtract');
                const stEl = document.getElementById('localPreviewStatus');
                if (!wrap || !audio) return;

                if (btn) {{ btn.disabled = true; btn.innerText = '⏳ Lädt...'; }}
                if (stEl) {{
                    stEl.style.display = 'block';
                    stEl.style.color = '#7db2ff';
                    stEl.innerText = '⏳ Extrahiere Vorschau ab ' + startVal + ' (' + durVal + 's)...';
                }}
                audio.pause();
                const previewUrl = '/api/local-audio-preview/' + currentModalItemId + '?start=' + encodeURIComponent(startVal) + '&duration=' + durVal + '&t=' + Date.now();
                try {{
                    const resp = await fetch(previewUrl);
                    if (!resp.ok) {{
                        let errMsg = 'HTTP ' + resp.status;
                        try {{
                            const errJson = await resp.json();
                            if (errJson && errJson.detail) errMsg = errJson.detail;
                        }} catch (ignore) {{}}
                        if (stEl) {{
                            stEl.style.display = 'block';
                            stEl.style.color = '#ff8585';
                            stEl.innerText = '⚠️ ' + errMsg;
                        }}
                        return;
                    }}
                    const blob = await resp.blob();
                    if (audio.dataset.blobUrl) {{
                        try {{ URL.revokeObjectURL(audio.dataset.blobUrl); }} catch (ignore) {{}}
                    }}
                    const objUrl = URL.createObjectURL(blob);
                    audio.dataset.blobUrl = objUrl;
                    wrap.style.display = 'block';
                    audio.src = objUrl;
                    audio.load();
                    audio.volume = 0.5;
                    if (stEl) {{
                        stEl.style.display = 'block';
                        stEl.style.color = '#5ce69a';
                        stEl.innerText = '▶ Vorschau ab ' + startVal + ' (' + durVal + 's)';
                    }}
                    audio.play().catch(e => console.error('Local Preview Error:', e));
                }} catch (e) {{
                    if (stEl) {{
                        stEl.style.display = 'block';
                        stEl.style.color = '#ff8585';
                        stEl.innerText = '⚠️ Vorschau fehlgeschlagen: ' + e;
                    }}
                }} finally {{
                    if (btn) {{ btn.disabled = false; btn.innerText = '▶ Vorhören'; }}
                }}
            }}

            async function saveLocalAudio() {{
                const btn = document.getElementById('btnSaveLocalExtract');
                const startVal = document.getElementById('localStartInput').value.trim() || '00:00';
                const durVal = parseInt(document.getElementById('localDurInput').value || '60', 10);
                if (btn) {{ btn.disabled = true; btn.innerText = '⏳ Extrahiere...'; }}
                try {{
                    const resp = await fetch('/api/extract-local-theme/' + currentModalItemId, {{
                        method: 'POST',
                        headers: {{ 'Content-Type': 'application/json' }},
                        body: JSON.stringify({{ start_sec: startVal, duration_sec: durVal }})
                    }});
                    const data = await resp.json();
                    if (data.ok) {{
                        const itemId = currentModalItemId;
                        closeModal('themeModal');
                        markItemCompleted(itemId, data.video_title || 'Lokal extrahiert', true);
                    }} else {{
                        alert('Fehler: ' + (data.msg || 'Unbekannt'));
                    }}
                }} catch (e) {{
                    alert('Fehler beim Speichern: ' + e);
                }} finally {{
                    if (btn) {{ btn.disabled = false; btn.innerText = '✓ Als theme.mp3 speichern'; }}
                }}
            }}

            function closeModal(id) {{
                const modal = document.getElementById(id);
                if (modal) {{
                    const audios = modal.getElementsByTagName('audio');
                    for (let a of audios) a.pause();
                    document.querySelectorAll('[id^="btn_play_"]').forEach(b => {{ b.innerText = '▶'; }});
                    modal.style.display = 'none';
                }}
            }}

            function quickSearchChip(val) {{
                const inp = document.getElementById('themeSearchInput');
                if (inp) {{
                    inp.value = val;
                    fetchCandidates(false);
                }}
            }}

            async function openThemeModal(itemId) {{
                currentModalItemId = itemId;
                const modal = document.getElementById('themeModal');
                const row = document.getElementById('row_' + itemId);
                const titleStr = row ? row.querySelector('strong').innerText.trim() : 'Titel';
                const origEl = document.getElementById('orig_disp_' + itemId);
                const origStr = origEl ? origEl.innerText.replace(/^\\[|\\]$/g, '').trim() : '';

                document.getElementById('themeModalTitle').innerText = titleStr;
                document.getElementById('themeSearchInput').value = origStr || titleStr;
                const srcSel = document.getElementById('themeSourceSelect');
                if (srcSel) srcSel.value = 'all';
                const banner = document.getElementById('themeMetadataBanner');
                if (banner) banner.style.display = 'none';
                const locBox = document.getElementById('localExtractBox');
                if (locBox) locBox.style.display = 'none';
                const locChev = document.getElementById('localExtractChevron');
                if (locChev) locChev.innerText = '▼';
                const locWrap = document.getElementById('localAudioWrap');
                if (locWrap) locWrap.style.display = 'none';
                const locPrevSt = document.getElementById('localPreviewStatus');
                if (locPrevSt) {{ locPrevSt.style.display = 'none'; locPrevSt.innerText = ''; }}
                const locAudio = document.getElementById('localExtractAudio');
                if (locAudio) {{ locAudio.pause(); locAudio.removeAttribute('src'); }}
                const locWrap = document.getElementById('localAudioWrap');
                if (locWrap) locWrap.style.display = 'none';
                modal.style.display = 'flex';

                await fetchCandidates(true);
            }}

            async function fetchCandidates(isAutoInit = false) {{
                const loading = document.getElementById('themeModalLoading');
                const list = document.getElementById('themeModalList');
                const q = isAutoInit ? '' : document.getElementById('themeSearchInput').value.trim();
                const srcEl = document.getElementById('themeSourceSelect');
                const srcVal = srcEl ? srcEl.value : 'all';

                loading.style.display = 'block';
                list.style.display = 'none';
                list.innerHTML = '';

                try {{
                    const url = '/api/theme-candidates/' + currentModalItemId + '?source=' + encodeURIComponent(srcVal) + (q ? ('&q=' + encodeURIComponent(q)) : '');
                    const resp = await fetch(url);
                    const data = await resp.json();

                    loading.style.display = 'none';
                    list.style.display = 'block';

                    const chipsBox = document.getElementById('themeQuickChips');
                    if (chipsBox) {{
                        const chipList = [];
                        if (data.original_title) chipList.push(data.original_title);
                        if (data.title && data.title.toLowerCase() !== (data.original_title || '').toLowerCase()) chipList.push(data.title);
                        if (data.soundtrack_info && data.soundtrack_info.composer && data.soundtrack_info.title && !['soundtrack', 'theme song', 'titelmusik'].includes(data.soundtrack_info.title.toLowerCase())) chipList.push(data.soundtrack_info.composer + ' ' + data.soundtrack_info.title);
                        if (data.soundtrack_info && data.soundtrack_info.composer) chipList.push(data.soundtrack_info.composer + ' ' + (data.original_title || data.title || ''));
                        if (chipList.length > 0) {{
                            chipsBox.style.display = 'flex';
                            chipsBox.innerHTML = '<span style="font-size:0.75rem; color:#8b929a; align-self:center;">Schnellsuche:</span>' + chipList.map(ch =>
                                `<button type="button" class="btn-sm secondary" style="font-size:0.74rem; padding:3px 8px;" onclick="quickSearchChip(${{JSON.stringify(ch).replace(/"/g, '&quot;')}})">🔍 ${{ch}}</button>`
                            ).join('');
                        }} else {{
                            chipsBox.style.display = 'none';
                        }}
                    }}

                    const banner = document.getElementById('themeMetadataBanner');
                    if (data.soundtrack_info && data.soundtrack_info.display) {{
                        banner.style.display = 'block';
                        banner.innerHTML = '🎯 <strong>Erkannter Soundtrack:</strong> ' + data.soundtrack_info.display + ' <span style="color:#8b929a;">(Quelle: ' + data.soundtrack_info.source + ')</span>';
                    }}

                    if (!data.ok || !data.candidates || data.candidates.length === 0) {{
                        list.innerHTML = '<div style="text-align:center; padding:20px; color:var(--text-muted);">{get_t(cfg, "modal_no_matches")}</div>';
                        return;
                    }}

                    window.modalCandidates = {{}};
                    data.candidates.forEach(c => {{
                        const key = c.dom_id || c.id;
                        window.modalCandidates[key] = c;
                    }});

                    list.innerHTML = data.candidates.map(c => {{
                        const key = c.dom_id || c.id;
                        const srcName = c.source || 'YouTube';
                        const srcBg = srcName === 'SoundCloud' ? '#c2410c' : (srcName === 'Archive.org' ? '#0f766e' : (srcName === 'ThemerrDB' ? '#6d28d9' : '#991b1b'));
                        return `
                        <div class="candidate-row" style="padding:12px; border-bottom:1px solid #2b2f38; display:flex; flex-direction:column; gap:8px;">
                            <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:10px;">
                                <div style="flex:1;">
                                    <div style="font-weight:600; font-size:0.92rem; color:#e4e6eb;">
                                        <span style="display:inline-block; font-size:0.68rem; background:${{srcBg}}; color:#fff; padding:1px 6px; border-radius:4px; margin-right:6px; vertical-align:middle;">${{srcName}}</span>${{c.title}}
                                    </div>
                                    <div style="font-size:0.75rem; color:#8b929a; margin-top:2px;">
                                        ${{c.uploader ? (c.uploader + ' • ') : ''}}{get_t(cfg, "modal_length")}${{c.duration_str}}
                                        • <a href="${{c.url}}" target="_blank" rel="noopener" style="color:#7db2ff; text-decoration:none;">Öffnen ↗</a>
                                    </div>
                                </div>
                                <button type="button" class="btn-sm success" id="btn_apply_${{key}}" style="padding:6px 14px; font-weight:600;" onclick="applyCandidateById('${{key}}')">{get_t(cfg, "modal_apply")}</button>
                            </div>
                            
                            <div style="display:flex; align-items:center; gap:8px; background:#181b20; padding:6px 10px; border-radius:6px; border:1px solid #2d323b;">
                                <audio id="audio_${{key}}" preload="none" src="/api/candidate-stream?v=${{encodeURIComponent(c.url || c.id)}}" ontimeupdate="updateSeek('${{key}}')" onloadedmetadata="initSeek('${{key}}')"></audio>
                                
                                <button type="button" class="btn-sm" id="btn_play_${{key}}" onclick="togglePlay('${{key}}')" style="background:#2b7de9; min-width:32px; padding:4px 8px;" title="Play / Pause">▶</button>
                                <button type="button" class="btn-sm secondary" onclick="seekMid('${{key}}')" style="font-size:0.75rem; padding:4px 8px; white-space:nowrap;" title="{get_t(cfg, 'modal_seek_title')}">{get_t(cfg, "modal_seek_mid")}</button>
                                
                                <input type="range" id="seek_${{key}}" min="0" max="100" value="0" style="flex:1; cursor:pointer; accent-color:#2b7de9;" oninput="onSeekInput('${{key}}')">
                                
                                <span id="time_${{key}}" style="font-size:0.75rem; color:#8b929a; font-family:monospace; min-width:85px; text-align:right;">00:00 / ${{c.duration_str || '--:--'}}</span>
                            </div>
                        </div>
                    `;}}).join('');

                }} catch (e) {{
                    loading.style.display = 'none';
                    list.style.display = 'block';
                    list.innerHTML = '<div style="color:#ff8585; padding:15px;">{get_t(cfg, "modal_search_err")}' + e + '</div>';
                }}
            }}

            async function editOrigTitle(itemId) {{
                const wrap = document.getElementById('orig_wrap_' + itemId);
                if (!wrap) return;
                const currentOrig = wrap.getAttribute('data-orig') || '';
                const localTitle = wrap.getAttribute('data-title') || '';
                const nextVal = prompt('Originaltitel eingeben (leer lassen zum Zurücksetzen):', currentOrig);
                if (nextVal === null) return;
                const cleaned = nextVal.trim();
                try {{
                    const resp = await fetch('/api/update-orig-title/' + encodeURIComponent(itemId), {{
                        method: 'POST',
                        headers: {{ 'Content-Type': 'application/json' }},
                        body: JSON.stringify({{ original_title: cleaned }})
                    }});
                    const data = await resp.json();
                    if (data.ok) {{
                        const saved = (data.original_title || '').trim();
                        wrap.setAttribute('data-orig', saved);
                        if (saved && saved.toLowerCase() !== localTitle.toLowerCase()) {{
                            wrap.innerHTML = ' <small style="color:#9aa4b2; font-weight:normal;">[' + saved.replace(/</g, '&lt;').replace(/>/g, '&gt;') + ']</small>';
                        }} else {{
                            wrap.innerHTML = '';
                        }}
                    }} else {{
                        alert(data.msg || 'Fehler beim Speichern');
                    }}
                }} catch (e) {{
                    alert('Request failed: ' + e);
                }}
            }}

            async function applyCandidateById(candidateId) {{
                const c = (window.modalCandidates && window.modalCandidates[candidateId]) || {{}};
                const btn = document.getElementById('btn_apply_' + candidateId);
                if (btn) {{
                    btn.innerText = '⏳';
                    btn.disabled = true;
                }}

                const itemId = currentModalItemId;
                closeModal('themeModal');

                const staticEl = document.getElementById('status_static_' + itemId);
                const barBox = document.getElementById('prog_bar_box_' + itemId);
                const barTxt = document.getElementById('prog_bar_txt_' + itemId);
                if (staticEl) staticEl.style.display = 'none';
                if (barBox) barBox.style.display = 'block';
                if (barTxt) barTxt.innerText = 'Download gestartet...';

                const fd = new FormData();
                fd.append('custom_input', c.url || ('https://www.youtube.com/watch?v=' + candidateId));
                fd.append('custom_title', c.title || '');

                try {{
                    const resp = await fetch('/api/download-single/' + itemId, {{
                        method: 'POST',
                        body: fd
                    }});
                    const card = document.getElementById('progressCard');
                    if (card) card.style.display = 'block';
                    pollProgress();
                }} catch (e) {{
                    if (barTxt) barTxt.innerText = 'Fehler: ' + e;
                }}
            }}

            async function submitInlineDownload(itemId, formEl) {{
                const inp = formEl.querySelector('input[name="custom_input"]');
                const val = (inp ? inp.value : '').trim();
                if (!val) return;

                const staticEl = document.getElementById('status_static_' + itemId);
                const barBox = document.getElementById('prog_bar_box_' + itemId);
                const barTxt = document.getElementById('prog_bar_txt_' + itemId);
                if (staticEl) staticEl.style.display = 'none';
                if (barBox) barBox.style.display = 'block';
                if (barTxt) barTxt.innerText = 'Download gestartet...';

                const fd = new FormData();
                fd.append('custom_input', val);

                try {{
                    const resp = await fetch('/api/download-single/' + itemId, {{
                        method: 'POST',
                        body: fd
                    }});
                    const card = document.getElementById('progressCard');
                    if (card) card.style.display = 'block';
                    pollProgress();
                }} catch (e) {{
                    if (barTxt) barTxt.innerText = 'Fehler: ' + e;
                }}
            }}

            async function cancelRunningAction() {{
                try {{
                    await fetch('/api/cancel', {{ method: 'POST' }});
                    document.getElementById('progStep').innerText = 'Abbruch angefordert...';
                }} catch (e) {{}}
            }}

            async function pollProgress() {{
                try {{
                    const resp = await fetch('/api/progress');
                    const data = await resp.json();
                    const card = document.getElementById('progressCard');
                    const cancelBtn = document.getElementById('btnCancel');
                    const qBox = document.getElementById('queueBox');
                    
                    if (data.is_running) {{
                        card.style.display = 'block';
                        cancelBtn.style.display = 'inline-flex';
                        document.getElementById('progStep').innerText = (data.action_type === 'download' ? '⬇️ ' : '🔍 ') + data.current_step;
                        document.getElementById('progCount').innerText = data.processed + ' / ' + data.total + ' (' + data.percent + '%)';
                        document.getElementById('progFill').style.width = data.percent + '%';
                        document.getElementById('progItem').innerText = data.current_item_title || '';
                        document.getElementById('progDown').innerText = data.new_downloaded;
                        document.getElementById('progFail').innerText = data.failed;

                        // Tabellen-Fortschrittsbalken pro Zeile
                        if (data.current_item_id) {{
                            const barBox = document.getElementById('prog_bar_box_' + data.current_item_id);
                            const barFill = document.getElementById('prog_bar_fill_' + data.current_item_id);
                            const barTxt = document.getElementById('prog_bar_txt_' + data.current_item_id);
                            const staticEl = document.getElementById('status_static_' + data.current_item_id);
                            
                            if (barBox && barFill && barTxt) {{
                                barBox.style.display = 'block';
                                if (staticEl) staticEl.style.display = 'none';
                                const itemInfo = (data.item_status && data.item_status[data.current_item_id]) || {{}};
                                const pct = itemInfo.percent || 50;
                                barFill.style.width = pct + '%';
                                barTxt.innerText = itemInfo.step || 'Lädt Theme...';
                            }}
                        }}

                        if (data.action_type === 'download') {{
                            qBox.style.display = 'block';
                            if (data.queue && data.queue.length > 0) {{
                                document.getElementById('queueList').innerText = data.queue.slice(0, 6).join(' • ') + (data.queue.length > 6 ? ' ... (+' + (data.queue.length - 6) + ' weitere)' : '');
                            }} else {{
                                document.getElementById('queueList').innerText = '{get_t(cfg, "no_more_queue")}';
                            }}

                            if (data.recent_finished && data.recent_finished.length > 0) {{
                                document.getElementById('recentList').innerHTML = data.recent_finished.slice(0, 4).map(r => 
                                    '<div style=\"color:' + (r.ok ? '#5ce69a' : '#ff8585') + '; margin-bottom:2px;\">' + (r.ok ? '✓ ' : '✕ ') + '<strong>' + r.title + '</strong>: ' + r.msg + '</div>'
                                ).join('');
                            }}
                        }} else {{
                            qBox.style.display = 'none';
                        }}
                    }} else {{
                        cancelBtn.style.display = 'none';
                        if (data.total > 0 && data.processed >= data.total) {{
                            card.style.display = 'block';
                            document.getElementById('progStep').innerText = '✓ ' + data.current_step;
                            document.getElementById('progFill').style.width = '100%';
                            document.getElementById('progDown').innerText = data.new_downloaded;
                            document.getElementById('progFail').innerText = data.failed;

                            // Statusanzeige nach Fertigstellung
                            if (data.current_item_id) {{
                                const barBox = document.getElementById('prog_bar_box_' + data.current_item_id);
                                const staticEl = document.getElementById('status_static_' + data.current_item_id);
                                if (barBox) barBox.style.display = 'none';
                                if (staticEl) {{
                                    staticEl.style.display = 'block';
                                    staticEl.innerHTML = '<span class="badge ok">✓ Vorhanden</span>' + 
                                        (data.current_item_title ? ('<br><span class="meta" style="color:#5ce69a;">' + data.current_item_title + '</span>') : '');
                                }}
                                const row = document.getElementById('row_' + data.current_item_id);
                                if (row) {{
                                    const previewCell = row.cells[3];
                                    if (previewCell && (!previewCell.querySelector('audio') || previewCell.innerText.includes('-'))) {{
                                        previewCell.innerHTML = '<audio controls preload="none" style="height:32px; width:190px;"><source src="/audio/' + data.current_item_id + '" type="audio/mpeg"></audio>';
                                    }}
                                }}
                            }}

                            // Fortschrittskarte nach kurzer Verweildauer ausblenden (kein Seiten-Reload!)
                            if (!window.hideProgressTimeout) {{
                                window.hideProgressTimeout = setTimeout(() => {{
                                    const cardEl = document.getElementById('progressCard');
                                    if (cardEl) cardEl.style.display = 'none';
                                    window.hideProgressTimeout = null;
                                }}, 3500);
                            }}
                        }}
                    }}
                }} catch (e) {{}}
            }}

            setInterval(pollProgress, 1200);
            pollProgress();
        </script>
    </body>
    </html>
    """
