"""Shuffled background music and cached icons for the console tabs."""

import os
from pathlib import Path
from queue import Empty, SimpleQueue
from random import shuffle
from threading import Thread
from urllib.parse import quote

import pygame
import requests


class ShufflePlaylist:
    def __init__(self, count):
        self.count = count
        self.remaining = []
        self.previous = None

    def next(self):
        if not self.count:
            return None
        if not self.remaining:
            self.remaining = list(range(self.count))
            shuffle(self.remaining)
            if self.count > 1 and self.remaining[-1] == self.previous:
                self.remaining[-1], self.remaining[0] = self.remaining[0], self.remaining[-1]
        self.previous = self.remaining.pop()
        return self.previous


# The filenames follow RetroArch's XMB console icon naming convention.
CONSOLES = {
    "Nintendo (NES)": ("nes", "Nintendo - Nintendo Entertainment System"),
    "Super Nintendo (SNES)": ("snes", "Nintendo - Super Nintendo Entertainment System"),
    "Nintendo 64": ("n64", "Nintendo - Nintendo 64"),
    "Game Boy": ("gb", "Nintendo - Game Boy"),
    "Game Boy Color": ("gbc", "Nintendo - Game Boy Color"),
    "Game Boy Advance": ("gba", "Nintendo - Game Boy Advance"),
    "Nintendo DS": ("nds", "Nintendo - Nintendo DS"),
    "Nintendo GameCube": ("gc", "Nintendo - GameCube"),
    "Sega Genesis / Mega Drive": ("megadrive", "Sega - Mega Drive - Genesis"),
    "PlayStation (PS1)": ("ps1", "Sony - PlayStation"),
    "Atari 2600": ("atari2600", "Atari - 2600"),
    "Arcade (FBNeo)": ("arcade", "FBNeo - Arcade Games"),
    "Original Xbox": ("xbox", "Microsoft - Xbox"),
}

ICON_SOURCE = "https://raw.githubusercontent.com/libretro/retroarch-assets/master/xmb/monochrome/png/"


class ConsoleIcons:
    def __init__(self, base):
        self.base = Path(base)
        self.cache = self.base / "console_logos"
        self.images = {}
        self.scaled = {}
        self.requested = set()
        self.ready = SimpleQueue()

    def fetch(self, key, name):
        destination = self.cache / ".cache" / (key + ".png")
        temporary = None
        try:
            with requests.get(ICON_SOURCE + quote(name + ".png", safe=""), stream=True,
                              timeout=(4, 7), allow_redirects=False) as response:
                if response.status_code != 200:
                    return
                data = bytearray()
                for chunk in response.iter_content(32768):
                    data.extend(chunk)
                    if len(data) > 512 * 1024:
                        return
            if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                return
            destination.parent.mkdir(parents=True, exist_ok=True)
            temporary = destination.with_suffix(".tmp")
            temporary.write_bytes(data)
            os.replace(temporary, destination)
            self.ready.put(key)
        except (OSError, requests.RequestException):
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def image(self, system, bounds):
        try:
            while True:
                self.images.pop(self.ready.get_nowait(), None)
        except Empty:
            pass
        mapping = CONSOLES.get(system)
        if not mapping or min(bounds.size) < 1:
            return None
        key, name = mapping
        if key not in self.images:
            paths = [self.cache / (key + ".png"), self.cache / ".cache" / (key + ".png")]
            paths += [self.base / "emulators" / "assets" / "xmb" / theme / "png" / (name + ".png")
                      for theme in ("monochrome", "systematic", "retroactive", "flatui")]
            self.images[key] = None
            for path in paths:
                if not path.is_file():
                    continue
                try:
                    image = pygame.image.load(str(path)).convert_alpha()
                    self.images[key] = image.subsurface(image.get_bounding_rect()).copy()
                    break
                except (OSError, pygame.error):
                    continue
            if self.images[key] is None and key not in self.requested:
                self.requested.add(key)
                Thread(target=self.fetch, args=(key, name), daemon=True).start()
        image = self.images[key]
        if image is None:
            return None
        size = image.get_rect().fit(bounds).size
        if min(size) < 1:
            return None
        if (key, size) not in self.scaled:
            self.scaled[key, size] = pygame.transform.smoothscale(image, size)
        return self.scaled[key, size]
