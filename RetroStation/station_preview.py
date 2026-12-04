"""Read public gameplay snapshots and short game descriptions for Store previews."""

import re
from urllib.parse import quote

import requests

SYSTEMS = {
    "NES": ("Nintendo_-_Nintendo_Entertainment_System", "NES"),
    "SNES": ("Nintendo_-_Super_Nintendo_Entertainment_System", "Super Nintendo"),
    "N64": ("Nintendo_-_Nintendo_64", "Nintendo 64"),
    "GB": ("Nintendo_-_Game_Boy", "Game Boy"),
    "GBC": ("Nintendo_-_Game_Boy_Color", "Game Boy Color"),
    "GBA": ("Nintendo_-_Game_Boy_Advance", "Game Boy Advance"),
    "DS": ("Nintendo_-_Nintendo_DS", "Nintendo DS"),
    "GameCube": ("Nintendo_-_GameCube", "GameCube"),
    "Genesis": ("Sega_-_Mega_Drive_-_Genesis", "Sega Genesis"),
    "PS1": ("Sony_-_PlayStation", "PlayStation"),
    "Atari 2600": ("Atari_-_2600", "Atari 2600"),
}


def simple_title(title):
    return re.sub(r"(?:\s*\([^)]*\))+$", "", title.strip()).strip()


def description(session, title, console):
    name = simple_title(title)
    query = f'intitle:"{name}" video game {console}'
    try:
        with session.get("https://en.wikipedia.org/w/api.php", params={
            "action": "query", "generator": "search", "gsrsearch": query, "gsrlimit": 3,
            "prop": "extracts", "exlimit": 3, "exintro": 1, "explaintext": 1, "exchars": 430, "format": "json",
        }, timeout=(4, 6)) as response:
            response.raise_for_status()
            pages = response.json().get("query", {}).get("pages", {}).values()
        canonical = re.sub(r"\W+", "", name).casefold()
        for page in sorted(pages, key=lambda row: row.get("index", 99)):
            heading = re.sub(r"\W+", "", simple_title(page.get("title", ""))).casefold()
            extract = " ".join(page.get("extract", "").split())
            if heading == canonical and "game" in extract.casefold():
                return extract
    except (requests.RequestException, ValueError, AttributeError):
        pass
    return ""


def screenshot(session, repo, title):
    filename = re.sub(r'[&*/:`<>?\\|"]', "_", title) + ".png"
    url = f"https://raw.githubusercontent.com/libretro-thumbnails/{repo}/master/Named_Snaps/{quote(filename)}"
    try:
        with session.get(url, timeout=(4, 6), stream=True, allow_redirects=False) as response:
            if response.status_code != 200:
                return None
            data = bytearray()
            for block in response.iter_content(65536):
                data.extend(block)
                if len(data) > 2 * 1024 * 1024:
                    return None
            if data.startswith(b"\x89PNG\r\n\x1a\n"):
                return bytes(data)
    except requests.RequestException:
        pass
    return None


def fetch_preview(entry):
    repo, console = SYSTEMS.get(entry.console, ("", entry.console))
    try:
        with requests.Session() as session:
            session.headers["User-Agent"] = "RetroStation/1.0 (desktop game library preview)"
            image = screenshot(session, repo, entry.title) if repo else None
            return description(session, entry.title, console), image
    except (TypeError, ValueError, OSError):
        return "", None
