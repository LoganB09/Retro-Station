"""Read public file metadata from Internet Archive collections linked by r/ROMs."""

from dataclasses import dataclass
from html.parser import HTMLParser
import json
from pathlib import PurePosixPath
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit

BASE = "https://archive.org/"
DIRECTORIES = {
    "NES": (("NES_Test_Collection_3",), {".nes"}),
    "SNES": (("No-Intro_SNES_Collection",), {".sfc", ".smc"}),
    "N64": (("No-Intro_N64_Collection",), {".n64", ".z64"}),
    "GB": (("No-Intro_GameBoy_Collection",), {".gb"}),
    "GBC": (("No-Intro_GameBoy_Color_Collection",), {".gbc"}),
    "GBA": (("No-Intro_GameBoy_Advance_Collection",), {".gba"}),
    "DS": (("DS-No-Intro-2024-Myrient-Zipped",), {".nds"}),
    "GameCube": (("GameCube-Redump-2024-Individual-Games-Part1",), {".gcm", ".rvz"}),
    "Genesis": (("nointro.md",), {".md", ".gen"}),
    "PS1": (("chd_psx",), {".chd"}),
    "Atari 2600": (("nointro.atari-2600",), {".a26"}),
}
BULK_ARCHIVE_LIMIT = 128 * 1024 * 1024
ZIP_COLLECTIONS = {"NES", "SNES", "GB", "GBC", "GBA", "DS"}


@dataclass(frozen=True)
class Release:
    title: str
    console: str
    url: str
    extension: str
    filename: str
    sha1: str = ""


def restricted(document):
    metadata = document.get("metadata") or {}
    return any(str(metadata.get(key, "")).lower() in {"true", "1", "yes"}
               for key in ("access-restricted-item", "is_dark"))


def is_private(file):
    return str(file.get("private", "")).lower() in {"true", "1", "yes"}


def public_releases(item, console, document):
    if restricted(document):
        return []
    result = {}
    for file in document.get("files") or []:
        if is_private(file):
            continue
        name = file.get("name") or ""
        path = PurePosixPath(name)
        extension = path.suffix.lower()
        if path.is_absolute() or ".." in path.parts or "\\" in name:
            continue
        if extension not in DIRECTORIES[console][1] | {".zip", ".7z"}:
            continue
        if path.name.startswith("["):
            continue
        # Cartridge archives should be individually named releases, not complete sets.
        if extension in {".zip", ".7z"} and console not in {"GameCube", "PS1"}:
            size = str(file.get("size", ""))
            if "(" not in path.stem or (size.isdigit() and int(size) > BULK_ARCHIVE_LIMIT):
                continue
        url = BASE + "download/" + quote(item, safe="") + "/" + quote(name)
        result[path.name] = Release(path.stem, console, url, extension, path.name,
                                    str(file.get("sha1") or "").lower())
    return sorted(result.values(), key=lambda game: game.title.casefold())


class ArchiveMembers(HTMLParser):
    def __init__(self, item, container, console, listing_url):
        super().__init__()
        self.prefix = "/download/" + item + "/" + container
        self.archive_suffix = "/items/" + item + "/" + container
        self.console = console
        self.listing_url = listing_url
        self.releases = {}

    def handle_starttag(self, tag, attrs):
        href = dict(attrs).get("href")
        if tag != "a" or not href:
            return
        target = urlsplit(urljoin(self.listing_url, href))
        host = target.hostname or ""
        if target.scheme != "https" or not (host == "archive.org" or host.endswith(".archive.org")):
            return
        path = unquote(target.path)
        if path.startswith(self.prefix + "/"):
            member = path[len(self.prefix) + 1:]
        elif path in {"/view_archive.php", "/view-archive.php"}:
            query = parse_qs(target.query)
            if not query.get("archive", [""])[0].endswith(self.archive_suffix):
                return
            member = query.get("file", [""])[0]
        else:
            return
        filename = PurePosixPath(member)
        extension = filename.suffix.lower()
        if (member.startswith("/") or ".." in filename.parts or "\\" in member
                or filename.name.startswith(("[", "."))
                or extension not in DIRECTORIES[self.console][1] | {".zip", ".7z"}):
            return
        url = BASE.rstrip("/") + quote(self.prefix + "/" + member)
        self.releases[member] = Release(filename.stem, self.console, url, extension, filename.name)


def collection_members(session, item, console, document):
    if restricted(document):
        return []
    containers = [file["name"] for file in document.get("files", [])
                  if not is_private(file) and str(file.get("name", "")).lower().endswith(".zip")]
    releases = []
    for container in containers:
        path = PurePosixPath(container)
        if path.is_absolute() or ".." in path.parts or "\\" in container:
            continue
        listing = BASE + "download/" + quote(item) + "/" + quote(container) + "/"
        with public_download(session, listing) as response:
            response.raise_for_status()
            parser = ArchiveMembers(item, container, console, response.url)
            data = bytearray()
            for chunk in response.iter_content(65536):
                data.extend(chunk)
                if len(data) > 16 * 1024 * 1024:
                    raise ValueError("Internet Archive’s ZIP listing is too large.")
            parser.feed(data.decode("utf-8", errors="replace"))
            parser.close()
            releases.extend(parser.releases.values())
    return sorted(releases, key=lambda game: game.title.casefold())


def catalog(session, console):
    releases = []
    for item in DIRECTORIES[console][0]:
        with session.get(BASE + "metadata/" + item, timeout=(8, 20), stream=True,
                         allow_redirects=False) as response:
            response.raise_for_status()
            if response.status_code != 200:
                raise ValueError("Internet Archive returned an unexpected catalog response.")
            data = bytearray()
            for chunk in response.iter_content(65536):
                data.extend(chunk)
                if len(data) > 16 * 1024 * 1024:
                    raise ValueError("Internet Archive metadata is too large.")
        document = json.loads(data)
        individual = public_releases(item, console, document)
        if not individual and console in ZIP_COLLECTIONS:
            individual = collection_members(session, item, console, document)
        releases.extend(individual)
    return releases


def public_download(session, url):
    for _ in range(6):
        parts = urlsplit(url)
        host = parts.hostname or ""
        if (parts.scheme != "https" or parts.username or parts.password or parts.port not in (None, 443)
                or not (host == "archive.org" or host.endswith(".archive.org"))):
            raise ValueError("The download redirected outside Internet Archive.")
        response = session.get(url, timeout=(8, 45), stream=True, allow_redirects=False)
        if response.status_code in (401, 403):
            response.close()
            raise ValueError("Internet Archive requires access to this file.")
        if response.status_code not in (301, 302, 303, 307, 308):
            return response
        location = response.headers.get("Location")
        response.close()
        if not location:
            raise ValueError("Internet Archive returned an empty redirect.")
        url = urljoin(url, location)
    raise ValueError("Internet Archive returned too many redirects.")
