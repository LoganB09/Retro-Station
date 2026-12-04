"""RetroStation's downloadable homebrew catalog and ROM importer."""

from concurrent.futures import Future
from io import BytesIO
from pathlib import Path, PurePosixPath
from queue import Empty, Queue
import hashlib
import json
import os
import re
import subprocess
from tempfile import NamedTemporaryFile
from threading import Lock, Thread
from zipfile import ZipFile

import pygame
import requests
from station_controls import controller_prompt, prompt
from station_feedback import ButtonFeedback
from station_notifications import notify
from station_arcade import GOLD, MINT, MUTED, TEXT, arcade_font, cabinet_button
from station_preview import fetch_preview
from station_text import TextEdit, draw_input, marquee
from megathread_catalog import DIRECTORIES, catalog, public_download

IMPORT_LIMIT = 10 * 1024 ** 3
CATALOG_LIMIT = 8 * 1024 ** 3
TABS = ("All", *DIRECTORIES)


AMBIGUOUS = {
    ".iso": (("GameCube", "gc"), ("Original Xbox", "xbox")),
    ".bin": (("Genesis / Mega Drive", "megadrive"), ("Atari 2600", "atari2600")),
}


def release_name(filename):
    """Normalize article order while preserving region, revision and edition tags."""
    name = Path(filename).stem
    title = re.split(r"\s*(?=[(\[])", name, maxsplit=1)[0]
    tags = name[len(title):]
    match = re.fullmatch(r"(.+),\s*(the|a|an)", title, re.IGNORECASE)
    if match:
        title = f"{match[2]} {match[1]}"
    return (" ".join(title.casefold().split()), re.sub(r"\s+", "", tags.casefold()))


def rom_files(root, extensions):
    return (path for path in root.rglob("*") if path.suffix.lower() in extensions and path.is_file())


def hash_rom(path):
    sha256, sha1 = hashlib.sha256(), hashlib.sha1()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            sha256.update(chunk)
            sha1.update(chunk)
    return sha256.hexdigest(), sha1.hexdigest()


def install_file(stream, target, limit, duplicates=None):
    """Publish a complete file atomically, without replacing existing ROMs."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and duplicates is None:
        return False
    temporary = None
    try:
        with NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as output:
            temporary = Path(output.name)
            total = 0
            digest = hashlib.sha256()
            while chunk := stream.read(1024 * 1024):
                total += len(chunk)
                if total > limit:
                    raise ValueError("ROM exceeds the size limit.")
                output.write(chunk)
                digest.update(chunk)
            if total == 0:
                raise ValueError("ROM file is empty.")
        fingerprint = digest.hexdigest()
        if duplicates is not None:
            if duplicates(fingerprint, total):
                return False, fingerprint
            if target.exists():
                target = target.with_stem(f"{target.stem} [{fingerprint[:12]}]")
        try:
            if os.name == "nt":
                temporary.rename(target)
            else:
                os.link(temporary, target)
        except FileExistsError:
            if duplicates is not None:
                raise ValueError("A different file already uses the destination name.")
            return False
        return (True, fingerprint) if duplicates is not None else True
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def single_rom(archive, extensions):
    entries = [
        item for item in archive.infolist()
        if not item.is_dir()
        and not any(part.startswith((".", "__MACOSX"))
                    for part in PurePosixPath(item.filename.replace("\\", "/")).parts)
        and Path(item.filename).suffix.lower() in extensions
    ]
    if len(entries) != 1:
        raise ValueError("Choose a ZIP containing one supported ROM.")
    return entries[0]


def valid_filename(name):
    return (
        bool(name) and not any(ord(char) < 32 or char in '<>:"/\\|?*' for char in name)
        and name.rstrip(" .") == name and not Path(name).is_reserved()
    )


class CheckedStream:
    def __init__(self, process):
        self.process = process

    def read(self, size):
        block = self.process.stdout.read(size)
        if not block and self.process.wait(timeout=10):
            raise ValueError("The archive could not be decoded.")
        return block


class RomStore:
    def __init__(self, roms_dir, system_map, template_names, rescan):
        self.root = Path(roms_dir)
        folders = {"Nintendo (NES)": "nes", "Arcade (FBNeo)": "mame", **template_names}
        self.routes = {
            ext: folders[system]
            for ext, (system, _) in system_map.items()
            if ext not in (".zip", ".cue") and system in folders
        }
        self.routes.update({".chd": "ps1", ".pbp": "ps1"})
        self.rescan = rescan
        self.receipt_file = self.root.parent / "store-releases.json"
        try:
            receipts = json.loads(self.receipt_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            receipts = {}
        self.receipts = receipts if isinstance(receipts, dict) else {}
        self.installed_hashes = set()
        self.installed_names = set()
        self.index_results = Queue()
        self.index_running = False
        self.index_pending = False
        self.hash_cache = {}
        self.install_lock = Lock()
        self.status = ""
        self.results = Queue()
        self.busy = False
        self.detail = pygame.font.SysFont("arial", 18)
        self.large = arcade_font(34)
        self.console = "All"
        self.query = ""
        self.page = 0
        self.selected_result = 0
        self.catalog_results = Queue()
        self.preview = None
        self.preview_cache = {}
        self.preview_image = None
        self.preview_loaded = False
        self.preview_focus = 0

    def refresh_installed(self):
        if self.index_running:
            self.index_pending = True
            return
        self.index_running = True

        def worker():
            hashes, names, cache = set(), set(), {}
            extensions = self.routes.keys() | AMBIGUOUS.keys()
            try:
                for path in rom_files(self.root, extensions):
                    try:
                        stat = path.stat()
                        key = (path, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
                        fingerprint = self.hash_cache.get(key)
                        if fingerprint is None:
                            fingerprint = hash_rom(path)
                        cache[key] = fingerprint
                        hashes.update((path.suffix.lower(), value) for value in fingerprint)
                        names.add((path.suffix.lower(), release_name(path.name)))
                    except OSError:
                        continue
            finally:
                self.index_results.put((hashes, names, cache))

        Thread(target=worker, daemon=True).start()

    def installed_status(self, entry):
        formats = DIRECTORIES[entry.console][1]
        fingerprint = self.receipts.get(entry.url)
        if not fingerprint and entry.extension in formats:
            fingerprint = entry.sha1
        if fingerprint and any((ext, fingerprint) in self.installed_hashes for ext in formats):
            return "Installed"
        if any((ext, release_name(entry.filename)) in self.installed_names for ext in formats):
            return "Installed"
        return ""

    def install_checked(self, stream, target, extensions):
        def duplicate(fingerprint, size):
            for path in rom_files(self.root, extensions):
                try:
                    if path.stat().st_size == size and hash_rom(path)[0] == fingerprint:
                        return True
                except OSError:
                    continue
            return False

        with self.install_lock:
            return install_file(stream, target, IMPORT_LIMIT, duplicate)

    def open(self):
        self.refresh_installed()
        self.scroll_drag_offset = None
        self.search_edit = TextEdit()
        self.feedback = ButtonFeedback()
        self.old_repeat = pygame.key.get_repeat()
        pygame.key.set_repeat(350, 45)
        pygame.key.start_text_input()
        if not hasattr(self, "releases"):
            self.refresh_catalog()

    def set_search(self, console, query):
        self.console = console
        self.query = query
        self.page = self.selected_result = 0

    def ensure_catalog(self):
        if not hasattr(self, "releases") or not self.releases:
            self.refresh_catalog()

    def refresh_catalog(self):
        if self.busy:
            return
        self.busy = True
        self.status = "Loading Internet Archive catalog..."

        def worker():
            releases = []
            failed = []
            with requests.Session() as session:
                for console in DIRECTORIES:
                    try:
                        releases.extend(catalog(session, console))
                    except (requests.RequestException, ValueError):
                        failed.append(console)
            self.catalog_results.put((releases, failed))

        Thread(target=worker, daemon=True).start()

    def download_release(self, game):
        installed, fingerprint = self.fetch_release(game)
        self.save_receipts({**self.receipts, game.url: fingerprint})
        return installed

    def installed_receipt(self, rom):
        if self.receipts:
            fingerprint, _ = hash_rom(Path(rom))
            return fingerprint if fingerprint in self.receipts.values() else None
        return None

    def forget_receipt(self, fingerprint):
        if fingerprint:
            self.save_receipts({url: digest for url, digest in self.receipts.items() if digest != fingerprint})

    def save_receipts(self, receipts):
        temporary = self.receipt_file.with_suffix(".tmp")
        try:
            temporary.write_text(json.dumps(receipts, indent=2), encoding="utf-8")
            temporary.replace(self.receipt_file)
        except OSError as error:
            print("Could not save Store receipt:", error)
        self.receipts = receipts

    def fetch_release(self, game):
        with requests.Session() as session, public_download(session, game.url) as response:
            response.raise_for_status()
            if response.status_code != 200 or "text/html" in response.headers.get("Content-Type", ""):
                raise ValueError("Internet Archive did not return a ROM download.")
            with NamedTemporaryFile(suffix=".archive", delete=False) as output:
                archive_path = Path(output.name)
                try:
                    total = 0
                    for block in response.iter_content(1024 * 1024):
                        total += len(block)
                        if total > CATALOG_LIMIT:
                            raise ValueError("Catalog download exceeds the size limit.")
                        output.write(block)
                    output.close()
                    if game.extension == ".7z":
                        return self.unpack_archive(archive_path, b"7z", game)
                    with archive_path.open("rb") as stream:
                        if game.extension == ".zip":
                            with ZipFile(stream) as archive:
                                member = single_rom(archive, DIRECTORIES[game.console][1] & self.routes.keys())
                                with archive.open(member) as rom:
                                    return self.install_rom_member(member.filename, rom, game)
                        return self.install_rom_member(game.filename, stream, game)
                finally:
                    output.close()
                    archive_path.unlink(missing_ok=True)

    def unpack_archive(self, archive_path, signature, game=None):
        extensions = DIRECTORIES[game.console][1] & self.routes.keys() if game else self.routes.keys() - {".chd"}
        if signature.startswith(b"PK"):
            with ZipFile(archive_path) as archive:
                member = single_rom(archive, extensions)
                with archive.open(member) as stream:
                    return self.install_rom_member(member.filename, stream, game)

        # Windows tar uses libarchive and can stream an individual 7z member.
        listing = subprocess.run(
            ["tar", "-tf", str(archive_path)], capture_output=True, check=True,
            text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        names = [name for name in listing.stdout.splitlines()
                 if Path(name).suffix.lower() in extensions]
        if len(names) != 1 or names[0].startswith("-"):
            raise ValueError("This archive needs a supported single-file ROM.")
        with subprocess.Popen(
            ["tar", "-xOf", str(archive_path), "--", names[0]],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ) as decoder:
            try:
                return self.install_rom_member(names[0], CheckedStream(decoder), game)
            finally:
                if decoder.poll() is None:
                    decoder.kill()

    def install_rom_member(self, member_name, stream, game=None):
        name = PurePosixPath(member_name.replace("\\", "/")).name
        if not valid_filename(name):
            raise ValueError("ROM filename contains unsupported characters.")
        extension = Path(name).suffix.lower()
        target = self.root / self.routes[extension] / name
        extensions = DIRECTORIES[game.console][1] if game else {extension}
        result = self.install_checked(stream, target, extensions)
        return result if game else result[0]

    def entries(self):
        query = self.query.strip().casefold()
        return [game for game in getattr(self, "releases", ())
                if (self.console == "All" or self.console == game.console)
                and query in game.title.casefold()]

    def visible_entries(self):
        return self.entries()[6 * self.page:6 * (self.page + 1)]

    def page_count(self):
        return max(1, (len(self.entries()) + 5) // 6)

    def change_page(self, direction):
        self.page = (self.page + direction) % self.page_count()
        self.selected_result = 0

    def scrollbar(self, track, pages):
        thumb_height = min(track.height, max(24, track.height // pages))
        travel = track.height - thumb_height
        top = track.top + round(travel * self.page / max(1, pages - 1))
        return pygame.Rect(track.x + 3, top, track.width - 6, thumb_height)

    def jump_to_page(self, track, mouse_y, pages, offset=None):
        thumb = self.scrollbar(track, pages)
        travel = max(1, track.height - thumb.height)
        grab_offset = thumb.height / 2 if offset is None else offset
        fraction = (mouse_y - track.top - grab_offset) / travel
        self.page = min(pages - 1, max(0, round(fraction * (pages - 1))))
        self.selected_result = 0

    def change_console(self, direction):
        console = TABS[(TABS.index(self.console) + direction) % len(TABS)]
        self.set_search(console, self.query)
        self.ensure_catalog()

    def activate_result(self):
        if self.busy:
            return
        if self.selected_result == 0:
            self.ensure_catalog()
            return
        entry = self.visible_entries()[self.selected_result - 1]
        self.preview = entry
        self.preview_focus = 0
        self.preview_image = None
        self.preview_loaded = False
        if entry.url not in self.preview_cache:
            future = Future()
            self.preview_cache[entry.url] = future

            def worker():
                try:
                    future.set_result(fetch_preview(entry))
                except Exception:
                    future.set_result(("", None))

            Thread(target=worker, daemon=True).start()


    def layout(self, width, height):
        span = min(width - 40, 1060)
        left = (width - span) // 2
        gap = 6
        tab_width = (span - gap * 5) // 6
        tabs = [
            pygame.Rect(left + (tab_width + gap) * (i % 6), 126 + 34 * (i // 6), tab_width, 29)
            for i in range(len(TABS))
        ]
        row = min(46, max(20, (height - 385) // 6 - gap))
        search = pygame.Rect(left, 200, span, 35)
        track = pygame.Rect(left + span - 18, 267, 18, 6 * row + 5 * gap)
        result_width = span - 26 if self.page_count() > 1 else span
        boxes = [pygame.Rect(left, 267 + i * (row + gap), result_width, row)
                 for i in range(len(self.visible_entries()))]
        import_button = pygame.Rect(left + span - 135, 82, 135, 32)
        return tabs, search, boxes, import_button, track

    def navigation(self, search, height, pages):
        top = height - 108
        buttons = [(pygame.Rect(search.right - 120, top, 120, 34), "Back to menu", "back")]
        if pages > 1:
            buttons.extend([
                (pygame.Rect(search.x, top, 106, 34), "Previous", -1),
                (pygame.Rect(search.x + 114, top, 106, 34), "Next page", 1),
            ])
        return buttons

    def preview_buttons(self, width, height):
        label = "Installed" if self.installed_status(self.preview) == "Installed" else "Download"
        return [
            (pygame.Rect(width // 2 - 183, height - 102, 172, 42), "Back to Store"),
            (pygame.Rect(width // 2 + 11, height - 102, 172, 42), label),
        ]

    def handle_preview(self, event, width, height):
        action = None
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            for index, (rect, _) in enumerate(self.preview_buttons(width, height)):
                if rect.collidepoint(event.pos):
                    if index == 1 and self.installed_status(self.preview) == "Installed":
                        return
                    self.feedback.click(("preview", index))
                    action = index
                    break
        elif event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                action = 0
            elif event.key in (pygame.K_F6, pygame.K_F7):
                self.preview_focus = 0 if event.key == pygame.K_F6 else 1
            elif event.key in (pygame.K_LEFT, pygame.K_RIGHT, pygame.K_TAB):
                self.preview_focus = 1 - self.preview_focus
            elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                action = self.preview_focus
        elif event.type == pygame.JOYHATMOTION and event.value[0]:
            self.preview_focus = 0 if event.value[0] < 0 else 1
        elif event.type == pygame.JOYBUTTONDOWN:
            if event.button == 1:
                action = 0
            elif event.button == 0:
                action = self.preview_focus
        if action == 0:
            self.preview = None
        elif action == 1 and not self.busy:
            entry = self.preview
            if self.installed_status(entry) == "Installed":
                return
            self.preview = None
            self.run(lambda: self.download_release(entry), f"Downloading {entry.title}")

    def draw_preview(self, screen):
        width, height = screen.get_size()
        span = min(1040, width - 52)
        left = (width - span) // 2
        area = pygame.Rect(left, 92, span, max(120, height - 214))
        cabinet_button(screen, area, GOLD, selected=True)
        marquee(screen, self.large, self.preview.title, GOLD,
                pygame.Rect(area.x + 20, area.y + 10, area.width - 40, 43))
        status = self.installed_status(self.preview)
        label = self.preview.console
        if status == "Installed":
            label += "  |  Installed in this profile"
        marquee(screen, self.detail, label, MINT,
                pygame.Rect(area.x + 20, area.y + 52, area.width - 40, 25))

        future = self.preview_cache[self.preview.url]
        summary, png = future.result() if future.done() else ("", None)
        if future.done() and not self.preview_loaded:
            self.preview_loaded = True
            if png:
                try:
                    self.preview_image = pygame.image.load(BytesIO(png), "preview.png").convert()
                except pygame.error:
                    pass

        shot = pygame.Rect(area.x + 20, area.y + 85, max(1, span * 48 // 100 - 25), max(1, area.height - 105))
        pygame.draw.rect(screen, (12, 8, 25), shot, border_radius=4)
        pygame.draw.rect(screen, (90, 67, 119), shot, 1, border_radius=4)
        if self.preview_image:
            target = self.preview_image.get_rect().fit(shot.inflate(-12, -12))
            screen.blit(pygame.transform.scale(self.preview_image, target.size), target)
        else:
            label = "Screenshot unavailable" if future.done() else "Loading screenshot..."
            marquee(screen, self.detail, label, MUTED, shot.inflate(-14, 0), center=True)

        right = pygame.Rect(shot.right + 17, shot.y, area.right - shot.right - 37, shot.height)
        paragraph = summary or ("No matching description was found for this title." if future.done() else "Looking up the game description...")
        lines = []
        line = ""
        for word in paragraph.split():
            candidate = f"{line} {word}".strip()
            if line and self.detail.size(candidate)[0] > right.width:
                lines.append(line)
                line = word
            else:
                line = candidate
        if line:
            lines.append(line)
        line_height = self.detail.get_linesize() + 3
        count = max(1, right.height // line_height - 1)
        if len(lines) > count:
            lines = lines[:count - 1] + [" ".join(lines[count - 1:])]
        for index, line in enumerate(lines):
            marquee(screen, self.detail, line, TEXT,
                    pygame.Rect(right.x, right.y + index * line_height, right.width, line_height))
        credits = "Gameplay snapshot: Libretro  |  Description: Wikipedia"
        if summary or self.preview_image:
            marquee(screen, self.detail, credits, MUTED,
                    pygame.Rect(right.x, right.bottom - line_height, right.width, line_height))
        self.feedback.begin()
        for index, (rect, label) in enumerate(self.preview_buttons(width, height)):
            if index == 1 and label == "Installed":
                cabinet_button(screen, rect, MUTED)
                marquee(screen, self.detail, label, MUTED, rect.inflate(-12, 0), center=True)
                continue
            hover, pressed = self.feedback.state(("preview", index), rect)
            cabinet_button(screen, rect, MINT, hover=hover, pressed=pressed, selected=index == self.preview_focus)
            marquee(screen, self.detail, label, TEXT, rect.inflate(-12, 0), center=True)
        self.feedback.finish()

    def handle(self, event, width, height):
        if self.preview:
            self.handle_preview(event, width, height)
            return True
        if self.selected_result:
            self.search_edit.selected = False
        else:
            updated = self.search_edit.handle(event, self.query, 100)
            if updated is not None:
                if updated != self.query:
                    self.set_search(self.console, updated)
                return True
        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                pygame.key.stop_text_input()
                pygame.key.set_repeat(*self.old_repeat)
                return False
            elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.activate_result()
            elif event.key in (pygame.K_UP, pygame.K_DOWN):
                self.move_selection(1 if event.key == pygame.K_DOWN else -1)
            elif event.key in (pygame.K_PAGEUP, pygame.K_PAGEDOWN):
                self.change_page(1 if event.key == pygame.K_PAGEDOWN else -1)
            elif event.key in (pygame.K_F6, pygame.K_F7):
                self.change_console(1 if event.key == pygame.K_F7 else -1)
            elif event.key == pygame.K_TAB:
                self.change_console(-1 if event.mod & pygame.KMOD_SHIFT else 1)
            elif event.key == pygame.K_F5:
                self.refresh_catalog()
        elif event.type == pygame.JOYHATMOTION:
            x, y = event.value
            if x:
                self.change_console(x)
            elif y:
                self.move_selection(-y)
        elif event.type == pygame.JOYBUTTONDOWN:
            if event.button == 1:
                pygame.key.stop_text_input()
                pygame.key.set_repeat(*self.old_repeat)
                return False
            if event.button == 0:
                self.activate_result()
            elif event.button in (4, 5):
                self.change_page(-1 if event.button == 4 else 1)
        elif event.type == pygame.MOUSEWHEEL and event.y:
            self.change_page(-1 if event.y > 0 else 1)
        elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            self.scroll_drag_offset = None
        elif event.type == pygame.MOUSEMOTION and self.scroll_drag_offset is not None:
            pages = self.page_count()
            if event.buttons[0] and pages > 1:
                track = self.layout(width, height)[-1]
                self.jump_to_page(track, event.pos[1], pages, self.scroll_drag_offset)
            else:
                self.scroll_drag_offset = None
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            tabs, search, boxes, import_button, track = self.layout(width, height)
            pages = self.page_count()
            for rect, _, action in self.navigation(search, height, pages):
                if rect.collidepoint(event.pos):
                    self.feedback.click(tuple(rect))
                    if action == "back":
                        pygame.key.stop_text_input()
                        pygame.key.set_repeat(*self.old_repeat)
                        return False
                    self.change_page(action)
                    return True
            if pages > 1 and track.collidepoint(event.pos):
                thumb = self.scrollbar(track, pages)
                if thumb.top <= event.pos[1] < thumb.bottom:
                    self.scroll_drag_offset = event.pos[1] - thumb.top
                else:
                    self.jump_to_page(track, event.pos[1], pages)
            elif import_button.collidepoint(event.pos) and not self.busy:
                self.feedback.click(tuple(import_button))
                try:
                    self.choose_file()
                except Exception as error:
                    self.status = f"Could not import ROM. {error}"
            elif search.collidepoint(event.pos):
                self.feedback.click(tuple(search))
                self.selected_result = 0
                if event.pos[0] >= search.right - 104:
                    self.ensure_catalog()
            else:
                for console, rect in zip(TABS, tabs):
                    if rect.collidepoint(event.pos):
                        self.feedback.click(tuple(rect))
                        self.set_search(console, self.query)
                        self.ensure_catalog()
                        break
                for index, rect in enumerate(boxes, 1):
                    if rect.collidepoint(event.pos):
                        if not self.busy:
                            self.feedback.click(tuple(rect))
                        self.selected_result = index
                        self.activate_result()
                        break
        return True

    def move_selection(self, direction):
        self.selected_result = (self.selected_result + direction) % (len(self.visible_entries()) + 1)

    def draw(self, screen):
        if self.preview:
            self.draw_preview(screen)
            return
        width, height = screen.get_size()
        tabs, search, boxes, import_button, track = self.layout(width, height)
        left = search.x
        self.feedback.begin()
        light, accent, muted = TEXT, MINT, MUTED
        screen.blit(self.large.render("MEGATHREAD STORE", True, GOLD), (left, 77))

        def draw_box(rect, label, active=False, action=""):
            hover, pressed = self.feedback.state(tuple(rect), rect)
            cabinet_button(screen, rect, accent, hover=hover, pressed=pressed, selected=active)
            available = rect.width - (123 if action else 20)
            marquee(screen, self.detail, label, light, pygame.Rect(rect.x + 10, rect.y, available, rect.height))
            if action:
                text = self.detail.render(action, True, accent)
                screen.blit(text, (rect.right - text.get_width() - 12, rect.centery - text.get_height() // 2))

        draw_box(import_button, "Import ROM")
        for console, rect in zip(TABS, tabs):
            draw_box(rect, {"GB": "Game Boy", "GBC": "Game Boy Color", "GBA": "Game Boy Advance"}.get(console, console),
                     console == self.console)
        searching = self.selected_result == 0
        draw_box(search, "" if searching else self.query or "Search by game title", searching, "Search")
        if searching:
            field = pygame.Rect(search.x, search.y, max(24, search.width - 104), search.height)
            draw_input(screen, field, self.detail, self.query or "Search by game title",
                       light if self.query else muted, accent, self.search_edit.selected)
        heading = "Search results" if self.query.strip() else "Public downloads"
        if hasattr(self, "releases") and not boxes:
            heading = "No matching titles" if self.query.strip() else "No public individual files listed"
        screen.blit(self.detail.render(heading, True, muted), (left, 241))
        pages = self.page_count()
        if boxes:
            page_label = self.detail.render(f"Page {self.page + 1} of {pages}", True, accent)
            screen.blit(page_label, (search.right - page_label.get_width(), 241))
        if pages > 1:
            pygame.draw.rect(screen, (21, 33, 51), track, border_radius=9)
            pygame.draw.rect(screen, (56, 73, 100), track, 1, border_radius=9)
            pygame.draw.rect(screen, accent, self.scrollbar(track, pages), border_radius=6)
        for index, (rect, entry) in enumerate(zip(boxes, self.visible_entries()), 1):
            draw_box(rect, f"{entry.title}  |  {entry.console}", self.selected_result == index,
                     self.installed_status(entry) or "Preview")
        for rect, label, _ in self.navigation(search, height, pages):
            draw_box(rect, label)
        self.feedback.finish()
        self.draw_status(screen, left, width, height,
                         prompt("Tab: Console | Wheel / PgUp / PgDn: Page | F5: Refresh | Esc: Back", controller_prompt("store")))

    def draw_status(self, screen, left, width, height, controls):
        span = width - 2 * left
        marquee(screen, self.detail, self.status, (242, 246, 255), pygame.Rect(left, height - 66, span, 25))
        marquee(screen, self.detail, controls, (165, 182, 208), pygame.Rect(left, height - 38, span, 25))

    def run(self, action, label):
        self.busy = True
        self.status = f"{label}..."

        def worker():
            try:
                self.results.put((action(), None))
            except Exception as error:
                self.results.put((False, str(error)))

        Thread(target=worker, daemon=True).start()

    def poll(self):
        try:
            hashes, names, cache = self.index_results.get_nowait()
        except Empty:
            pass
        else:
            self.installed_hashes, self.installed_names, self.hash_cache = hashes, names, cache
            self.index_running = False
            if self.index_pending:
                self.index_pending = False
                self.refresh_installed()
        try:
            releases, failed = self.catalog_results.get_nowait()
        except Empty:
            pass
        else:
            self.busy = False
            if releases or not hasattr(self, "releases"):
                self.releases = releases
            self.page = self.selected_result = 0
            if failed:
                self.status = "Could not load: " + ", ".join(failed) + ". Press F5 to retry."
            else:
                self.status = f"{len(releases)} titles in the catalog."
        try:
            installed, error = self.results.get_nowait()
        except Empty:
            return
        self.busy = False
        if error:
            self.status = f"Could not add ROM. {error}"
            notify("Store download or import failed", "See the Store status for details.", "error")
        elif installed:
            self.refresh_installed()
            self.rescan()
            self.status = "Added to Play Games."
            notify("Game installed", "Added to this profile's Play Games library.", "install")
        else:
            self.refresh_installed()
            self.status = "That ROM is already installed."

    def choose_file(self):
        import tkinter as tk
        from tkinter import filedialog, simpledialog

        dialog = tk.Tk()
        dialog.withdraw()
        dialog.attributes("-topmost", True)
        try:
            path = filedialog.askopenfilename(
                parent=dialog, title="Choose a downloaded ROM or ZIP",
                initialdir=Path.home() / "Downloads",
            )
            if not path:
                return
            source = Path(path)
            if source.suffix.lower() == ".7z":
                self.run(lambda: self.unpack_archive(source, b"7z"), "Importing ROM")
                return
            member_name = None
            if source.suffix.lower() == ".zip":
                with ZipFile(source) as archive:
                    member_name = single_rom(archive, self.routes.keys() | AMBIGUOUS.keys()).filename
                name = PurePosixPath(member_name.replace("\\", "/")).name
            else:
                name = source.name
            extension = Path(name).suffix.lower()
            folder = self.routes.get(extension)
            if extension in AMBIGUOUS:
                choices = AMBIGUOUS[extension]
                choice = simpledialog.askinteger(
                    "Choose console", f"1. {choices[0][0]}\n2. {choices[1][0]}",
                    parent=dialog, minvalue=1, maxvalue=2,
                )
                if choice is None:
                    return
                folder = choices[choice - 1][1]
            if not folder:
                raise ValueError("Choose a supported single-file ROM or a ZIP containing one.")
            if not valid_filename(name):
                raise ValueError("ROM filename contains unsupported characters.")
            target = self.root / folder / name

            def copy_rom():
                if member_name is not None:
                    with ZipFile(source) as archive, archive.open(member_name) as stream:
                        return self.install_checked(stream, target, {extension})[0]
                with source.open("rb") as stream:
                    return self.install_checked(stream, target, {extension})[0]

            self.run(copy_rom, "Importing ROM")
        finally:
            dialog.destroy()

