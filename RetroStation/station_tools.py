"""RetroStation's network status and local file browser."""

import ctypes
import os
import shutil
from tempfile import TemporaryDirectory
from subprocess import SubprocessError
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from time import monotonic

import pygame

from station_preferences import LAYOUTS, MOTIONS
import requests

from station_feedback import ButtonFeedback, play_feedback
from station_controls import controller_prompt, events as controller_events, prompt
from station_notifications import controller_event, draw_notifications, notify
from station_arcade import GOLD, MINT, TEXT, ScreenSlide, arcade_font, cabinet_button
from station_text import TextEdit, draw_input, marquee
from station_wifi import scan_networks, connect, connected_ssid


class InternetStatus:
    def __init__(self):
        self.label = "Checking internet..."
        self.ssid = None
        self.online = False
        self.checked_at = float("-inf")
        self.pending = False
        self.results = Queue()

    def update(self, force=False):
        try:
            self.online, self.ssid = self.results.get_nowait()
        except Empty:
            pass
        else:
            self.pending = False
            if self.ssid:
                self.label = f"Wi-Fi: {self.ssid}" + ("" if self.online else " (no internet)")
            else:
                self.label = "Internet connected" if self.online else "Internet unavailable"
        if self.pending or (not force and monotonic() - self.checked_at < 10):
            return
        self.checked_at = monotonic()
        self.pending = True
        if force:
            self.label = "Checking internet..."

        def check():
            try:
                with requests.get("http://www.msftconnecttest.com/connecttest.txt",
                                  timeout=(3, 4), allow_redirects=False, stream=True) as response:
                    online = response.status_code == 200 and next(response.iter_content(64), b"").strip() == b"Microsoft Connect Test"
            except (requests.RequestException, OSError):
                online = False
            try:
                ssid = connected_ssid()
            except (OSError, SubprocessError):
                ssid = None
            self.results.put((online, ssid))

        Thread(target=check, daemon=True).start()


def list_files(folder):
    if folder is None:
        if os.name != "nt":
            return [(Path("/"), True)]
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        return [(Path(chr(65 + i) + ":\\"), True) for i in range(26) if mask & (1 << i)]
    with os.scandir(folder) as entries:
        files = [(Path(entry.path), entry.is_dir()) for entry in entries]
    return sorted(files, key=lambda item: (not item[1], item[0].name.casefold()))


def transfer(source, folder, move):
    destination = folder / source.name
    if destination.exists() or destination.is_symlink():
        raise OSError("A file or folder with that name already exists here.")
    if source.is_dir() and source.resolve() in (folder.resolve(), *folder.resolve().parents):
        raise OSError("Choose a destination outside the source folder.")
    if move and os.name == "nt":
        try:
            source.rename(destination)
            return
        except OSError as error:
            if getattr(error, "winerror", None) != 17:
                raise
    with TemporaryDirectory(dir=folder, prefix=".retrostation-transfer-") as stage:
        copied = Path(stage) / source.name
        if source.is_dir() and not source.is_symlink():
            shutil.copytree(source, copied, symlinks=True)
        else:
            shutil.copy2(source, copied, follow_symlinks=False)
        if destination.exists() or destination.is_symlink():
            raise OSError("A file or folder with that name already exists here.")
        copied.rename(destination)
    if move:
        if source.is_dir() and not source.is_symlink():
            shutil.rmtree(source)
        else:
            source.unlink()


def utility_screen(screen, base, mode, internet, backdrop, roms_dir=None, preferences=None,
                   apply_audio=None, preview_startup=None):
    width, height = screen.get_size()
    span = min(1000, width - 48)
    x = (width - span) // 2
    font = pygame.font.SysFont("arial", 18)
    title_font = arcade_font(32)
    accent = MINT
    light = TEXT
    feedback = ButtonFeedback()
    slide = ScreenSlide()
    slide.seed(screen, "menu")
    clock = pygame.time.Clock()
    folder = Path(base)
    entries = []
    scroll = focus = 0
    binding_focus = 0
    notice = ""
    visible = max(1, (height - 307) // 33)
    clipboard = None
    networks = []
    selected_network = None
    password = ""
    typing = False
    audio_focus = 0
    channels = (("Startup sound", "startup"), ("Background music", "music"), ("Menu and selection sounds", "selection"))
    editor = TextEdit()
    pending = False
    results = Queue()

    def run(kind, task):
        nonlocal pending, notice
        if pending:
            return
        pending = True
        notice = {"scan": "Scanning for Wi-Fi...", "connect": "Connecting...", "transfer": "Transferring..."}[kind]

        def worker():
            try:
                results.put((kind, task(), ""))
            except (OSError, ValueError, SubprocessError) as error:
                results.put((kind, None, str(error) if not isinstance(error, SubprocessError) else "Windows Wi-Fi command timed out."))

        Thread(target=worker, daemon=True).start()

    if mode == "settings":
        run("scan", scan_networks)

    def browse(target):
        nonlocal folder, entries, scroll, focus, notice
        try:
            found = list_files(target)
        except OSError:
            notice = "This folder could not be opened."
            return
        folder, entries, scroll, focus, notice = target, found, 0, 0, ""

    if mode == "files":
        browse(folder)

    def windows_open(target):
        nonlocal notice
        try:
            os.startfile(str(target))
        except (AttributeError, OSError):
            notice = "Windows could not open this location."
        else:
            pygame.display.iconify()
            if mode == "settings":
                notice = "After connecting in Windows, come back and select Check again."

    while True:
        try:
            kind, result, error = results.get_nowait()
        except Empty:
            pass
        else:
            pending = False
            if error:
                notice = error
                notify("File transfer error" if kind == "transfer" else "Network error", error, "error")
            elif kind == "scan":
                networks, scroll = result, 0
                notice = "" if networks else "No Wi-Fi networks found."
            elif kind == "transfer":
                browse(folder)
                clipboard = None
                notice = "Transfer complete."
            else:
                internet.update(force=True)
                notice = "Connection requested. Internet status updates near the top."
        internet.update()
        backdrop(pygame.time.get_ticks())
        feedback.begin()
        title = {"files": "FILE BROWSER", "settings": "NETWORK SETTINGS", "audio": "VOLUME SETTINGS", "display": "DISPLAY SETTINGS", "ingame": "IN-GAME CONTROLS"}[mode]
        screen.blit(title_font.render(title, True, GOLD), (x, 70))
        controls = []

        def button(rect, label, action, selected=False):
            hover, pressed = feedback.state(action, rect)
            cabinet_button(screen, rect, accent, hover=hover, pressed=pressed, selected=selected)
            marquee(screen, font, label, light, rect.inflate(-18, 0))
            controls.append((rect, action))

        if mode == "settings":
            marquee(screen, font, internet.label, light, pygame.Rect(x, 117, span, 27))
            toolbar = [("Scan Wi-Fi", "scan"), ("Check internet", "check"), ("Open Windows settings", "network")]
            if preferences is not None:
                toolbar[:0] = [("Volume", "audio"), ("Display", "display"), ("In-Game Controls", "ingame")]
            for i, (label, action) in enumerate(toolbar):
                w = span // len(toolbar)
                button(pygame.Rect(x + i * w, 150, w - 6, 33), label, action)
            for i, network in enumerate(networks[scroll:scroll + visible], scroll):
                name, security, _ = network
                label = f"{name}  |  {security or 'Security unknown'}"
                if name == internet.ssid:
                    label = "Connected: " + label
                button(pygame.Rect(x, 194 + (i - scroll) * 33, span, 29),
                       label, ("wifi", i), network == selected_network)
            if selected_network:
                pw_rect = pygame.Rect(x, height - 118, span * 3 // 5, 33)
                button(pw_rect, "" if typing else "Wi-Fi password (blank uses saved credentials)", "password", typing)
                if typing:
                    draw_input(screen, pw_rect, font, "Password: " + "*" * min(24, len(password)), light, accent, editor.selected)
                button(pygame.Rect(pw_rect.right + 8, pw_rect.y, span - pw_rect.width - 8, 33),
                       "Connect", "connect")
        elif mode == "audio":
            for index, (label, channel) in enumerate(channels):
                top = 137 + index * 75
                level = preferences.volumes[channel]
                screen.blit(font.render(f"{label} | {level}%", True, light), (x, top))
                track = pygame.Rect(x + 5, top + 30, span - 10, 28)
                cabinet_button(screen, track, accent, selected=index == audio_focus)
                filled = round((track.width - 14) * level / 100)
                if filled:
                    pygame.draw.rect(screen, accent, (track.x + 7, track.y + 10, filled, 8), border_radius=3)
                controls.append((track, ("volume", index)))
            button(pygame.Rect(x, 378, min(210, span), 34), "Preview startup sound", "preview_startup")
            button(pygame.Rect(x + min(220, span // 2), 378, min(215, span // 2 - 10), 34),
                   "Preview menu sound", "preview_selection")
        elif mode == "display":
            for top, label, field, choices in (
                (124, "Game layout", "layout", LAYOUTS),
                (262, "Scrolling motion", "motion", MOTIONS),
            ):
                screen.blit(font.render(label, True, light), (x, top))
                width = span // 3
                for i, (value, name) in enumerate(choices.items()):
                    button(pygame.Rect(x + (i % 3) * width, top + 34 + (i // 3) * 43, width - 6, 38),
                           name, (field, value), selected=getattr(preferences, field) == value)
            marquee(screen, font, "The arcade sky follows your computer's local time.", light,
                    pygame.Rect(x, 352, span, 30))
        elif mode == "ingame":
            screen.blit(font.render("Hold both buttons to open the in-game menu", True, light), (x, 126))
            for index, name in enumerate(preferences.ingame_binding):
                top = 168 + 53 * index
                button(pygame.Rect(x, top, 45, 38), "<", ("binding", index, -1))
                button(pygame.Rect(x + 51, top, min(span - 108, 240), 38),
                       f"Button {index + 1}  |  {name}", ("binding", index, 1), index == binding_focus)
                button(pygame.Rect(x + 57 + min(span - 108, 240), top, 45, 38), ">", ("binding", index, 1))
        else:
            location = str(folder) if folder is not None else "This PC | Drives"
            marquee(screen, font, location, light, pygame.Rect(x, 115, span, 28))
            shortcuts = (("Up", "up"), ("Drives", "drives"), ("RetroStation", "root"),
                         ("Downloads", "downloads"), ("Open Windows Explorer", "explorer"))
            if roms_dir:
                shortcuts = (*shortcuts[:3], ("My ROMs", "my_roms"), *shortcuts[3:])
            for i, (label, action) in enumerate(shortcuts):
                w = span // len(shortcuts)
                button(pygame.Rect(x + i * w, 150, w - 5, 33), label, action)
            if not entries:
                screen.blit(font.render("This folder is empty.", True, light), (x, 200))
            for i, (path, directory) in enumerate(entries[scroll:scroll + visible], scroll):
                label = ("Folder  |  " if directory else "File  |  ") + (path.name or str(path))
                top = 194 + (i - scroll) * 33
                button(pygame.Rect(x, top, span - 96, 29), label, ("entry", i), focus == i)
                button(pygame.Rect(x + span - 90, top, 90, 29), "Select", ("select", i), focus == i)
        if mode == "files":
            for i, (label, action) in enumerate((("Copy", "copy"), ("Cut / Move", "cut"), ("Paste here", "paste"))):
                button(pygame.Rect(x + i * (span // 3), height - 118, span // 3 - 6, 33), label, action)
        button(pygame.Rect(x, height - 47, min(190, span), 34),
               "Back to settings" if mode in ("audio", "display", "ingame") else "Back to main menu", "back")
        hints = {"files": "Click a name to open | Select to copy or move | Ctrl+C / X / V",
                 "settings": "V: Volume | D: Display | Select a network to connect.",
                 "display": "Choose a layout and a scrolling speed. Changes apply immediately.",
                 "audio": "Click a slider or use Up / Down and Left / Right.",
                 "ingame": "Up / Down: Select button | Left / Right: Change binding"}
        hint = notice or prompt(hints[mode], "D-pad: Select or change a button" if mode == "ingame"
                                else controller_prompt("files" if mode == "files" else "settings"))
        marquee(screen, font, hint, light, pygame.Rect(x, height - 74, span, 26))
        feedback.finish()
        slide.draw(screen, mode)
        draw_notifications(screen)
        pygame.display.flip()

        for event in controller_events():
            if controller_event(event):
                continue
            if event.type == pygame.MOUSEBUTTONDOWN and slide.moving():
                continue
            action = None
            direction = 0
            requested_volume = None
            if event.type == pygame.QUIT:
                raise SystemExit
            if mode == "settings" and typing:
                edited = editor.handle(event, password, 64, secret=True)
                if edited is not None:
                    password = edited
                    continue
            if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                action = next((a for rect, a in controls if rect.collidepoint(event.pos)), None)
                if action is not None:
                    feedback.click(action)
                if isinstance(action, tuple) and action[0] == "volume":
                    track = next(rect for rect, candidate in controls if candidate == action)
                    audio_focus = action[1]
                    requested_volume = 100 * (event.pos[0] - track.left - 7) / max(1, track.width - 14)
                    action = None
                if isinstance(action, tuple) and action[0] == "select":
                    focus = action[1]
                    action = None
            elif event.type == pygame.MOUSEWHEEL:
                count = len(entries) if mode == "files" else len(networks)
                scroll = min(max(0, count - visible), max(0, scroll - event.y * 3))
                focus = scroll
            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    action = "back"
                elif mode == "files" and event.key in (pygame.K_F6, pygame.K_F7):
                    action = "up" if event.key == pygame.K_F6 else "my_roms" if roms_dir else "root"
                elif mode != "files" and preferences and event.key in (pygame.K_F6, pygame.K_F7):
                    sections = ("settings", "audio", "display", "ingame")
                    mode = sections[(sections.index(mode) + (1 if event.key == pygame.K_F7 else -1)) % len(sections)]
                    password, typing, notice = "", False, ""
                    pygame.key.stop_text_input()
                    break
                elif mode == "settings" and not typing and event.key in (pygame.K_v, pygame.K_d) and preferences:
                    action = "audio" if event.key == pygame.K_v else "display"
                elif mode == "ingame" and event.key in (pygame.K_LEFT, pygame.K_RIGHT):
                    action = ("binding", binding_focus, 1 if event.key == pygame.K_RIGHT else -1)
                elif mode == "audio" and event.key in (pygame.K_LEFT, pygame.K_RIGHT):
                    channel = channels[audio_focus][1]
                    requested_volume = preferences.volumes[channel] + (5 if event.key == pygame.K_RIGHT else -5)
                elif mode == "files" and event.mod & pygame.KMOD_CTRL and event.key in (pygame.K_c, pygame.K_x, pygame.K_v):
                    action = {pygame.K_c: "copy", pygame.K_x: "cut", pygame.K_v: "paste"}[event.key]
                elif event.key == pygame.K_BACKSPACE and mode == "files":
                    action = "up"
                elif event.key in (pygame.K_UP, pygame.K_DOWN):
                    direction = 1 if event.key == pygame.K_DOWN else -1
                elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                    action = ("entry", focus) if mode == "files" and entries else ("connect" if typing else ("wifi", focus)) if mode == "settings" and networks else None
            elif event.type == pygame.JOYHATMOTION:
                direction = -event.value[1]
                if mode == "ingame" and event.value[0]:
                    action = ("binding", binding_focus, event.value[0])
                if mode == "audio" and event.value[0]:
                    requested_volume = preferences.volumes[channels[audio_focus][1]] + 5 * event.value[0]
            elif event.type == pygame.JOYBUTTONDOWN:
                if event.button == 1:
                    action = "back"
                if event.button == 0:
                    action = ("entry", focus) if mode == "files" and entries else ("connect" if typing else ("wifi", focus)) if mode == "settings" and networks else None

            if requested_volume is not None:
                try:
                    preferences.set_volume(channels[audio_focus][1], requested_volume)
                except OSError:
                    notice = "Volume changed for this session. Settings could not be saved."
                apply_audio()
                if audio_focus == 2:
                    play_feedback("click")
            if direction:
                if mode == "ingame":
                    binding_focus = (binding_focus + direction) % 2
                elif mode == "audio":
                    audio_focus = (audio_focus + direction) % len(channels)
                elif mode == "files" and entries:
                    focus = min(len(entries) - 1, max(0, focus + direction))
                    scroll = min(focus, max(scroll, focus - visible + 1))
                elif mode == "settings" and networks and not typing:
                    focus = min(len(networks) - 1, max(0, focus + direction))
                    scroll = min(focus, max(scroll, focus - visible + 1))
            if action == "back":
                if mode in ("audio", "display", "ingame"):
                    mode, notice = "settings", ""
                    break
                if mode == "files" and pending:
                    continue
                pygame.key.stop_text_input()
                return
            if action in ("audio", "display", "ingame"):
                password, typing, notice = "", False, ""
                pygame.key.stop_text_input()
                mode = action
                break
            if isinstance(action, tuple) and action[0] == "binding":
                _, binding_focus, step = action
                try:
                    preferences.set_ingame_binding(binding_focus, step)
                    notice = ""
                except OSError:
                    notice = "Binding changed for this session. Settings could not be saved."
            if isinstance(action, tuple) and action[0] in ("layout", "motion"):
                try:
                    preferences.set_display(*action)
                    notice = ""
                except OSError:
                    notice = "Display changed for this session. Settings could not be saved."
            if action == "preview_startup":
                preview_startup()
            elif action == "preview_selection":
                play_feedback("click")
            elif action == "scan":
                run("scan", scan_networks)
            elif action == "password":
                typing = True
                pygame.key.start_text_input()
            elif action == "connect" and selected_network and not pending:
                network, secret = selected_network, password
                password, typing = "", False
                editor.selected = False
                pygame.key.stop_text_input()
                run("connect", lambda: connect(network, secret))
            elif isinstance(action, tuple) and action[0] == "wifi":
                selected_network, password, typing = networks[action[1]], "", True
                editor.selected = False
                pygame.key.start_text_input()
            elif action in ("copy", "cut") and folder is not None and entries and not pending:
                clipboard = (entries[focus][0], action == "cut")
                notice = f"{'Move' if clipboard[1] else 'Copy'} selected: {clipboard[0].name}. Open the destination and choose Paste here."
            elif action == "paste" and clipboard and folder is not None and not pending:
                source, move = clipboard
                destination = folder
                run("transfer", lambda: transfer(source, destination, move))
            elif action == "network":
                windows_open("ms-settings:network-status")
            elif action == "check":
                internet.update(force=True)
            elif action == "explorer":
                windows_open(folder if folder is not None else Path(base))
            elif action == "up":
                browse(folder.parent if folder is not None and folder.parent != folder else None)
            elif action == "drives":
                browse(None)
            elif action == "root":
                browse(Path(base))
            elif action == "my_roms":
                browse(Path(roms_dir))
            elif action == "downloads":
                browse(Path.home() / "Downloads")
            elif isinstance(action, tuple) and action[0] == "entry":
                path, directory = entries[action[1]]
                if directory:
                    browse(path)
                else:
                    windows_open(path)
                break
        clock.tick(60)
