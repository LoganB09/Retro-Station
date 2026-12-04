import urllib3
urllib3.disable_warnings()
import pygame
import subprocess
import sys
import os
import re
import json
import urllib.parse
import requests
import math
import array
from collections import OrderedDict
from concurrent.futures import Future
from threading import Thread
from tempfile import NamedTemporaryFile
from time import monotonic
from datetime import datetime
from pathlib import Path
from rom_store import RomStore
from station_profiles import PROFILE_DELETED, SIGN_OUT, profile_roms_dir, profile_screen, rebase_rom_favorites
from station_feedback import ButtonFeedback, set_feedback_volume
from station_preferences import Preferences, UPDATE_ID
from station_media import ConsoleIcons, ShufflePlaylist
from station_delete import delete_game
from station_controls import controller_prompt, events as controller_events, prompt, reset_gameplay_input
from station_notifications import add_controller, controller_event, draw_notifications, notify
from station_arcade import GOLD, MINT, MUTED, PINK, TEXT, ScreenSlide, arcade_font, cabinet_button, cabinet_marquee, card_layers, card_platform, carousel_card_pose, carousel_geometry, carousel_slots, console_lights, draw_cabinet, selection_brackets, settle_position, soften_carousel_backdrop
from station_text import marquee
from station_startup import arcade_goodbye, arcade_startup
from station_ingame import focus_window, run_retroarch
from station_tools import InternetStatus, utility_screen
from station_ra import collect_points, sync as sync_retroachievements

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE_DIR)
PREFERENCES = Preferences(BASE_DIR)
set_feedback_volume(PREFERENCES.volumes["selection"] / 100)

# 1. Start Pygame, Audio, and Controllers
if os.name == "nt":
    os.environ.setdefault("SDL_VIDEO_MINIMIZE_ON_FOCUS_LOSS", "0")
    os.environ.setdefault("SDL_VIDEO_WINDOW_POS", "0,0")
pygame.init()
pygame.mixer.init()

pygame.joystick.init()
for joystick_index in range(pygame.joystick.get_count()):
    add_controller(joystick_index)

if os.name == "nt":
    desktop_size = pygame.display.get_desktop_sizes()[0]
    screen = pygame.display.set_mode(desktop_size, pygame.NOFRAME)
else:
    screen = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
WIDTH, HEIGHT = screen.get_size()
pygame.display.set_caption("RetroStation")
clock = pygame.time.Clock()

title_font = arcade_font(42)
home_title_font = arcade_font(23)
card_font = pygame.font.SysFont("arial", 28, bold=True)
sub_font = pygame.font.SysFont("arial", 20)
hint_font = pygame.font.SysFont("arial", 20)

def make_tone(freq, duration_ms, volume=0.18, slide_to=None):
    sample_rate = 22050
    n_samples = int(sample_rate * duration_ms / 1000)
    buf = array.array("h")
    for i in range(n_samples):
        t = i / sample_rate
        progress = i / max(1, n_samples)
        cur_freq = freq if slide_to is None else freq + (slide_to - freq) * progress
        envelope = (1.0 - progress) ** 1.5
        val = int(32767 * volume * envelope * math.sin(2 * math.pi * cur_freq * t))
        buf.append(val)
    return pygame.mixer.Sound(buffer=buf)

SFX_MOVE = make_tone(520, 45, 0.14, 640)
SFX_SELECT = make_tone(660, 110, 0.20, 990)
SFX_BACK = make_tone(480, 90, 0.16, 300)
SFX_BOOT = make_tone(330, 650, 0.22, 880)
for boot_name in ["startup.mp3", "startup.wav", "startup.ogg"]:
    custom_boot = os.path.join(BASE_DIR, "music", boot_name)
    if os.path.exists(custom_boot):
        try:
            SFX_BOOT = pygame.mixer.Sound(custom_boot)
            SFX_BOOT.set_volume(0.6)
            break
        except Exception as e:
            print("Could not load custom startup sound:", e)

BOOT_VOLUME = SFX_BOOT.get_volume()


def apply_audio_settings():
    levels = PREFERENCES.volumes
    SFX_BOOT.set_volume(BOOT_VOLUME * levels["startup"] / 100)
    for sound in (SFX_MOVE, SFX_SELECT, SFX_BACK):
        sound.set_volume(levels["selection"] / 100)
    set_feedback_volume(levels["selection"] / 100)
    pygame.mixer.music.set_volume(0 if bgm_muted else levels["music"] / 100)


SFX_BOOT.set_volume(BOOT_VOLUME * PREFERENCES.volumes["startup"] / 100)
for menu_sound in (SFX_MOVE, SFX_SELECT, SFX_BACK):
    menu_sound.set_volume(PREFERENCES.volumes["selection"] / 100)


if not arcade_startup(screen, SFX_BOOT):
    pygame.quit()
    sys.exit()

PROFILE = profile_screen(screen, BASE_DIR)
if PROFILE is None:
    pygame.quit()
    sys.exit()

# 2. Folder & Emulator Configuration (Keep your real paths here!)
ROMS_DIR = str(profile_roms_dir(PROFILE))
NES_CARTRIDGE_IMAGE = os.path.join(BASE_DIR, "nes_cartridge_blank.png")
RETROARCH_EXE = os.path.join(BASE_DIR, "emulators", "retroarch.exe")
CORES_DIR = os.path.join(BASE_DIR, "emulators", "cores")


def draw_retro_backdrop(tick_ms):
    update_bgm(tick_ms)
    draw_cabinet(screen, tick_ms)


logo_font = arcade_font(56)

def show_loading(message, detail="", progress=None):
    pygame.event.pump()
    now_ms = pygame.time.get_ticks()
    draw_retro_backdrop(now_ms)

    center_x = WIDTH // 2
    center_y = HEIGHT // 2

    # Glowing console emblem ring + title at the top-center (no overlap with bar below)
    ring_y = center_y - 195
    pulse = 68 + int(6 * math.sin(now_ms * 0.008))
    pygame.draw.circle(screen, (0, 230, 180), (center_x, ring_y), pulse, 4)
    pygame.draw.circle(screen, (0, 140, 120), (center_x, ring_y), pulse - 12, 2)

    header = logo_font.render("RETRO STATION", True, (255, 255, 255))
    screen.blit(header, (center_x - header.get_width() // 2, center_y - 105))

    sub_brand = hint_font.render("PERSONAL ARCADE & CONSOLE SYSTEM", True, (0, 230, 180))
    screen.blit(sub_brand, (center_x - sub_brand.get_width() // 2, center_y - 42))

    # Current loading task & live directory path in the middle
    status = card_font.render(message, True, (255, 255, 255))
    screen.blit(status, (center_x - status.get_width() // 2, center_y + 18))

    if detail:
        display_detail = detail if len(detail) <= 80 else "..." + detail[-77:]
        detail_surf = sub_font.render(display_detail, True, (150, 185, 200))
        screen.blit(detail_surf, (center_x - detail_surf.get_width() // 2, center_y + 58))

    # Progress bar cleanly positioned below the directory path
    if progress is not None:
        bar_w, bar_h = 560, 26
        bar_x = center_x - bar_w // 2
        bar_y = center_y + 102
        clamped = max(0.0, min(1.0, progress))

        pygame.draw.rect(screen, (24, 30, 48), (bar_x, bar_y, bar_w, bar_h), border_radius=8)
        pygame.draw.rect(screen, (0, 230, 180), (bar_x, bar_y, bar_w, bar_h), 2, border_radius=8)

        fill_w = int((bar_w - 6) * clamped)
        if fill_w > 0:
            pygame.draw.rect(screen, (0, 230, 180), (bar_x + 3, bar_y + 3, fill_w, bar_h - 6), border_radius=6)

        pct_surf = hint_font.render(f"{int(clamped * 100)}%", True, (255, 255, 255))
        screen.blit(pct_surf, (center_x - pct_surf.get_width() // 2, bar_y + bar_h + 12))

    pygame.display.flip()

# 3. Load Background Music (optional: put theme.mp3 inside music folder)
os.makedirs(os.path.join(BASE_DIR, "music"), exist_ok=True)
BGM_TRACKS = [
    os.path.join(BASE_DIR, "music", f)
    for f in sorted(os.listdir(os.path.join(BASE_DIR, "music")))
    if f.lower().endswith((".mp3", ".ogg", ".wav"))
    and not f.lower().startswith("startup.")
]
bgm_index = 0
bgm_muted = False
bgm_shuffle = ShufflePlaylist(len(BGM_TRACKS))
bgm_check_at = 0

def play_bgm():
    global bgm_index
    attempted = set()
    for _ in range(2 * len(BGM_TRACKS)):
        index = bgm_shuffle.next()
        if index in attempted:
            continue
        attempted.add(index)
        try:
            pygame.mixer.music.load(BGM_TRACKS[index])
            pygame.mixer.music.set_volume(0 if bgm_muted else PREFERENCES.volumes["music"] / 100)
            pygame.mixer.music.play(-1 if len(BGM_TRACKS) == 1 else 0)
        except (OSError, pygame.error) as error:
            print("Music load error:", error)
        else:
            bgm_index = index
            return True
        if len(attempted) == len(BGM_TRACKS):
            break
    return False


def update_bgm(tick_ms):
    """Advance from every screen that draws the shared backdrop."""
    global bgm_check_at
    if not BGM_TRACKS or tick_ms < bgm_check_at:
        return
    bgm_check_at = tick_ms + 200
    if not pygame.mixer.music.get_busy() and not play_bgm():
        bgm_check_at = tick_ms + 5000


show_loading("Scanning ROMs directory...", ROMS_DIR, 0.05)

SYSTEM_MAP = {
    ".sfc": ("Super Nintendo (SNES)", ["snes9x_libretro.dll", "bsnes_libretro.dll"]),
    ".smc": ("Super Nintendo (SNES)", ["snes9x_libretro.dll", "bsnes_libretro.dll"]),
    ".md":  ("Sega Genesis / Mega Drive", ["genesis_plus_gx_libretro.dll", "picodrive_libretro.dll"]),
    ".gen": ("Sega Genesis / Mega Drive", ["genesis_plus_gx_libretro.dll", "picodrive_libretro.dll"]),
    ".nes": ("Nintendo (NES)", ["mesen_libretro.dll", "fceumm_libretro.dll", "nestopia_libretro.dll"]),
    ".gba": ("Game Boy Advance", ["mgba_libretro.dll", "vba_next_libretro.dll"]),
    ".gbc": ("Game Boy Color", ["gambatte_libretro.dll", "mgba_libretro.dll"]),
    ".gb":  ("Game Boy", ["gambatte_libretro.dll", "mgba_libretro.dll"]),
    ".n64": ("Nintendo 64", ["mupen64plus_next_libretro.dll", "parallel_n64_libretro.dll"]),
    ".z64": ("Nintendo 64", ["mupen64plus_next_libretro.dll", "parallel_n64_libretro.dll"]),
    ".nds": ("Nintendo DS", ["melondsds_libretro.dll", "melonds_libretro.dll", "desmume_libretro.dll"]),
    ".gcm": ("Nintendo GameCube", ["dolphin_libretro.dll"]),
    ".rvz": ("Nintendo GameCube", ["dolphin_libretro.dll"]),
    ".a26": ("Atari 2600", ["stella_libretro.dll", "stella2014_libretro.dll"]),
    ".cue": ("PlayStation (PS1)", ["mednafen_psx_hw_libretro.dll", "pcsx_rearmed_libretro.dll"]),
    ".zip": ("Arcade (FBNeo)", ["fbneo_libretro.dll", "mame_libretro.dll"]),
}

# Shared disc extensions are selected by the ROM directory.
FOLDER_FORMATS = {
    "gc": {".iso": SYSTEM_MAP[".gcm"]},
    "gamecube": {".iso": SYSTEM_MAP[".gcm"]},
    "ps1": {ext: SYSTEM_MAP[".cue"] for ext in (".chd", ".pbp", ".m3u")},
    "xbox": {".iso": ("Original Xbox", None)},
    "megadrive": {".bin": SYSTEM_MAP[".md"]},
    "atari2600": {".bin": SYSTEM_MAP[".a26"]},
}
XEMU_EXE = os.path.join(BASE_DIR, "emulators", "xemu.exe")


ARCADE_NAMES = {
    "sf2": "Street Fighter II: The World Warrior",
    "sf2ce": "Street Fighter II: Champion Edition",
    "mk": "Mortal Kombat",
    "mk2": "Mortal Kombat II",
    "mslug": "Metal Slug",
    "dino": "Cadillacs and Dinosaurs",
    "ffight": "Final Fight",
    "tmnt": "Teenage Mutant Ninja Turtles",
}

def find_installed_core(core_list):
    for dll in core_list:
        full_path = os.path.join(CORES_DIR, dll)
        if os.path.exists(full_path):
            return full_path
    return os.path.join(CORES_DIR, core_list[0])

def clean_game_title(filename, ext):
    stem, _ = os.path.splitext(filename)
    if ext == ".zip" and stem.lower() in ARCADE_NAMES:
        return ARCADE_NAMES[stem.lower()]
    # Replace underscores with spaces, remove bracketed tags, and strip leading numbers like "001 - "
    cleaned = stem.replace("_", " ")
    cleaned = re.sub(r"[\(\[].*?[\)\]]", "", cleaned)
    cleaned = re.sub(r"^\d+\s*[-._]\s*", "", cleaned).strip()
    return cleaned if cleaned else stem

def scan_roms():
    found = []
    if not os.path.exists(ROMS_DIR):
        os.makedirs(ROMS_DIR, exist_ok=True)
        return found

    for root, _, files in os.walk(ROMS_DIR):
        for fname in sorted(files):
            _, ext = os.path.splitext(fname)
            ext = ext.lower()
            folder_parts = os.path.relpath(root, ROMS_DIR).lower().split(os.sep)
            folder_formats = next(
                (FOLDER_FORMATS[part] for part in folder_parts if part in FOLDER_FORMATS),
                {},
            )
            system = folder_formats.get(ext, SYSTEM_MAP.get(ext))
            if system is not None:
                system_name, core_list = system
                title = clean_game_title(fname, ext)
                safe_art_name = re.sub(r'[\\/*?:"<>|]', "", title) + ".png"
                rom_full_path = os.path.join(root, fname)
                show_loading("Scanning ROMs directory...", rom_full_path, 0.10)
                found.append({
                    "title": title,
                    "system": system_name,
                    "art": os.path.join(BASE_DIR, "art", safe_art_name),
                    "emu": RETROARCH_EXE if core_list else XEMU_EXE,
                    "core": find_installed_core(core_list) if core_list else None,
                    "rom": rom_full_path,
                })
    return found

FAV_FILE = PROFILE.folder / "favorites.json"

def load_favorites():
    if os.path.exists(FAV_FILE):
        try:
            with open(FAV_FILE, "r", encoding="utf-8") as f:
                favorites = set(json.load(f))
            owner = Path(BASE_DIR) / "profiles" / "legacy-rom-owner.txt"
            if Path(ROMS_DIR) == PROFILE.folder / "ROMs" and owner.is_file():
                if owner.read_text(encoding="utf-8").strip() == PROFILE.folder.name:
                    return rebase_rom_favorites(favorites, Path(BASE_DIR) / "ROMs", Path(ROMS_DIR))
            return favorites
        except Exception:
            pass
    return set()

def save_favorites(favs):
    temporary = FAV_FILE.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as f:
        json.dump(sorted(list(favs)), f, indent=2)
    temporary.replace(FAV_FILE)

FAVORITES = load_favorites()

# 4. Smart Auto-Downloader for Any Game (Handles "Bros.", Search, etc.)
LIBRETRO_REPOS = {
    "Super Nintendo (SNES)": "Nintendo_-_Super_Nintendo_Entertainment_System",
    "Sega Genesis / Mega Drive": "Sega_-_Mega_Drive_-_Genesis",
    "Nintendo (NES)": "Nintendo_-_Nintendo_Entertainment_System",
    "Game Boy Advance": "Nintendo_-_Game_Boy_Advance",
    "Game Boy Color": "Nintendo_-_Game_Boy_Color",
    "Game Boy": "Nintendo_-_Game_Boy",
    "Nintendo 64": "Nintendo_-_Nintendo_64",
    "Nintendo DS": "Nintendo_-_Nintendo_DS",
    "Nintendo GameCube": "Nintendo_-_GameCube",
    "Atari 2600": "Atari_-_2600",
    "PlayStation (PS1)": "Sony_-_PlayStation",
    "Arcade (FBNeo)": "FBNeo_-_Arcade_Games",
}

def download_boxart(title, save_path, system_name=""):
    print(f"Searching cover art for: '{title}' [{system_name}]")
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    title_variants = [title] if title.endswith(".") else [title, title + "."]

    # Source 1: Official Libretro Boxart GitHub Mirror (No Cloudflare blocks!)
    repo = LIBRETRO_REPOS.get(system_name, "")
    if repo:
        gh_host = "https://raw." + "githubusercontent" + ".com"
        for t in title_variants:
            for region in [" (USA)", " (World)", " (USA, Europe)", " (Japan, USA)", ""]:
                fname = urllib.parse.quote(f"{t}{region}.png")
                gh_url = f"{gh_host}/libretro-thumbnails/{repo}/master/Named_Boxarts/{fname}"
                try:
                    r = requests.get(gh_url, headers=headers, verify=False, timeout=6)
                    if r.status_code == 200 and len(r.content) > 1000:
                        with open(save_path, "wb") as f:
                            f.write(r.content)
                        print("SUCCESS (Libretro GitHub):", title, region)
                        return True
                except Exception as e:
                    print("GitHub error:", e)

    # Source 2: Wikipedia Search + Page Summary Fallback
    wiki_host = "https://en." + "wikipedia" + ".org"
    wiki_headers = {"User-Agent": "RetroStation/1.0 (https://example.org; dev@example.org)"}
    try:
        sr = requests.get(
            wiki_host + "/w/api.php",
            params={"action": "query", "list": "search", "srsearch": f"{title} video game", "format": "json", "srlimit": 3},
            headers=wiki_headers,
            verify=False,
            timeout=6,
        )
        print("Wiki search status:", sr.status_code)
        if sr.status_code == 200:
            for hit in sr.json().get("query", {}).get("search", []):
                slug = urllib.parse.quote(hit["title"].replace(" ", "_"))
                pr = requests.get(f"{wiki_host}/api/rest_v1/page/summary/{slug}", headers=wiki_headers, verify=False, timeout=6)
                if pr.status_code == 200:
                    data = pr.json()
                    orig = data.get("originalimage", {}).get("source", "")
                    thumb = data.get("thumbnail", {}).get("source", "")
                    img_url = orig if orig.lower().endswith((".png", ".jpg", ".jpeg")) else thumb
                    if img_url:
                        img = requests.get(img_url, headers=wiki_headers, verify=False, timeout=6)
                        if img.status_code == 200 and len(img.content) > 1000:
                            with open(save_path, "wb") as f:
                                f.write(img.content)
                            print("SUCCESS (Wikipedia):", title, "->", hit["title"])
                            return True
    except Exception as e:
        print("Wiki error:", e)

    print("No image found anywhere for:", title)
    return False

# 5. Build Library, Pre-Warm RetroArch Cache, and Load Cards
CARD_W, CARD_H = 300, 400
os.makedirs(os.path.join(BASE_DIR, "art"), exist_ok=True)

if os.path.exists(RETROARCH_EXE):
    show_loading("Pre-warming RetroArch cache...", RETROARCH_EXE, 0.12)
    try:
        with open(RETROARCH_EXE, "rb") as f:
            while f.read(1024 * 1024):
                pass
    except Exception:
        pass

ALL_GAMES = scan_roms()
print(f"Found {len(ALL_GAMES)} games in {ROMS_DIR}")

CARTRIDGE_STYLES = {
    "Nintendo (NES)": {
        "brand": "NINTENDO  *  NES",
        "shell": (125, 130, 140),
        "edge": (225, 225, 220),
        "accent": (220, 65, 65),
        "shape": "nes",
    },
    "Super Nintendo (SNES)": {
        "brand": "SUPER NINTENDO",
        "shell": (155, 150, 165),
        "edge": (220, 215, 230),
        "accent": (145, 90, 220),
        "shape": "snes",
    },
    "Sega Genesis / Mega Drive": {
        "brand": "SEGA  *  GENESIS",
        "shell": (42, 45, 55),
        "edge": (125, 140, 165),
        "accent": (70, 145, 255),
        "shape": "genesis",
    },
    "Game Boy Advance": {
        "brand": "GAME BOY ADVANCE",
        "shell": (90, 75, 135),
        "edge": (190, 175, 230),
        "accent": (130, 100, 255),
        "shape": "handheld",
    },
    "Game Boy Color": {
        "brand": "GAME BOY COLOR",
        "shell": (75, 85, 100),
        "edge": (180, 195, 210),
        "accent": (70, 205, 130),
        "shape": "handheld",
    },
    "Game Boy": {
        "brand": "GAME BOY",
        "shell": (120, 125, 130),
        "edge": (215, 220, 220),
        "accent": (185, 195, 205),
        "shape": "handheld",
    },
    "Nintendo 64": {
        "brand": "NINTENDO 64",
        "shell": (65, 70, 82),
        "edge": (175, 180, 195),
        "accent": (235, 75, 75),
        "shape": "n64",
    },
    "Arcade (FBNeo)": {
        "brand": "ARCADE  *  FBNEO",
        "shell": (45, 42, 38),
        "edge": (180, 145, 90),
        "accent": (245, 160, 55),
        "shape": "arcade",
    },
}

CARTRIDGE_BRAND_FONT = pygame.font.SysFont("arial", 15, bold=True)
CARTRIDGE_TITLE_FONT = pygame.font.SysFont("arial", 17, bold=True)


MEDIA_TEMPLATE_NAMES = {'Super Nintendo (SNES)': 'snes', 'Nintendo 64': 'n64', 'Game Boy': 'gb', 'Game Boy Color': 'gbc', 'Game Boy Advance': 'gba', 'Nintendo DS': 'nds', 'Nintendo GameCube': 'gc', 'Sega Genesis / Mega Drive': 'megadrive', 'Atari 2600': 'atari2600', 'PlayStation (PS1)': 'ps1', 'Original Xbox': 'xbox'}
MEDIA_TEMPLATE_DIR = os.path.join(BASE_DIR, "media_templates")
MEDIA_LABELS = {
    'snes': (0.2018, 0.0409, 0.7951, 0.45),
    'n64': (0.25, 0.1591, 0.7531, 0.9),
    'gb': (0.1299, 0.2867, 0.8701, 0.8667),
    'gbc': (0.1423, 0.3265, 0.8538, 0.8729),
    'gba': (0.1402, 0.2579, 0.8598, 0.8632),
    'nds': (0.0891, 0.0861, 0.907, 0.8764),
    'gc': (0.087, 0.0274, 0.9565, 0.9665),
    'megadrive': (0.1601, 0.032, 0.8399, 0.8447),
    'atari2600': (0.0947, 0.0877, 0.9129, 0.9058),
    'ps1': (0.1284, 0.0396, 0.9633, 0.9568),
    'xbox': (0.0833, 0.0406, 0.9563, 0.9563),
}


def draw_media_template(card, path, label, raw_img):
    try:
        template = pygame.image.load(path).convert_alpha()
    except (OSError, pygame.error):
        return False

    width, height = template.get_size()
    scale = min(CARD_W / width, CARD_H / height)
    size = (max(1, int(width * scale)), max(1, int(height * scale)))
    shell = pygame.transform.smoothscale(template, size)
    bounds = shell.get_rect(center=card.get_rect().center)
    card.blit(shell, bounds)

    if raw_img is not None:
        left, top, right, bottom = label
        area = pygame.Rect(
            bounds.x + round(left * bounds.width),
            bounds.y + round(top * bounds.height),
            round((right - left) * bounds.width),
            round((bottom - top) * bounds.height),
        ).inflate(-6, -6)
        if area.width > 0 and area.height > 0:
            fitted = raw_img.get_rect().fit(area)
            if fitted.width and fitted.height:
                card.blit(pygame.transform.smoothscale(raw_img, fitted.size), fitted)
    return True


def build_framed_card(raw_img, system_name, title):
    style = CARTRIDGE_STYLES.get(
        system_name,
        {
            "brand": system_name.upper(),
            "shell": (45, 52, 68),
            "edge": (145, 160, 180),
            "accent": (0, 210, 180),
            "shape": "default",
        },
    )

    card = pygame.Surface((CARD_W, CARD_H), pygame.SRCALPHA)
    card.fill((0, 0, 0, 0))

    # REAL NES CARTRIDGE: use the supplied PNG as the entire card body.
    # The PNG is stored beside station.py, so this works from any drive letter.
    if system_name == "Nintendo (NES)" and os.path.isfile(NES_CARTRIDGE_IMAGE):
        cartridge = pygame.image.load(NES_CARTRIDGE_IMAGE).convert_alpha()

        # Preserve the source image proportions instead of stretching it.
        src_w, src_h = cartridge.get_size()
        scale = min(CARD_W / src_w, CARD_H / src_h)
        draw_w = max(1, int(src_w * scale))
        draw_h = max(1, int(src_h * scale))
        cartridge = pygame.transform.smoothscale(cartridge, (draw_w, draw_h))
        cartridge_x = (CARD_W - draw_w) // 2
        cartridge_y = (CARD_H - draw_h) // 2
        card.blit(cartridge, (cartridge_x, cartridge_y))

        # Coordinates of the recessed label on the supplied 1177x1337 PNG.
        # Leave a narrow plastic border visible around the game artwork.
        label_rect = pygame.Rect(
            cartridge_x + int(draw_w * (488 / src_w)) + 3,
            cartridge_y + int(draw_h * (40 / src_h)) + 3,
            int(draw_w * ((978 - 488) / src_w)) - 6,
            int(draw_h * ((876 - 40) / src_h)) - 6,
        )

        # Fit the game's box art inside the cartridge's recessed label.
        if raw_img is not None:
            iw, ih = raw_img.get_size()
            fit = min(label_rect.width / max(1, iw), label_rect.height / max(1, ih))
            art_w = max(1, int(iw * fit))
            art_h = max(1, int(ih * fit))
            game_art = pygame.transform.smoothscale(raw_img, (art_w, art_h))
            card.blit(
                game_art,
                (label_rect.centerx - art_w // 2, label_rect.centery - art_h // 2),
            )

        return card

    media_name = MEDIA_TEMPLATE_NAMES.get(system_name)
    if media_name and draw_media_template(
        card, os.path.join(MEDIA_TEMPLATE_DIR, media_name + ".png"),
        MEDIA_LABELS[media_name], raw_img,
    ):
        return card

    # Cartridge-specific outer silhouette.
    shapes = {
        "nes": [
            (30, 8), (270, 8), (290, 28), (290, 368),
            (270, 392), (30, 392), (10, 368), (10, 28),
        ],
        "snes": [
            (28, 8), (272, 8), (290, 26), (280, 78),
            (280, 368), (260, 392), (40, 392), (20, 368),
            (20, 78), (10, 26),
        ],
        "genesis": [
            (24, 8), (276, 8), (290, 24), (290, 374),
            (274, 392), (26, 392), (10, 374), (10, 24),
        ],
        "handheld": [
            (38, 8), (262, 8), (282, 28), (282, 366),
            (262, 392), (38, 392), (18, 366), (18, 28),
        ],
        "n64": [
            (34, 8), (266, 8), (286, 30), (280, 370),
            (260, 392), (40, 392), (20, 370), (14, 30),
        ],
        "arcade": [
            (20, 8), (280, 8), (290, 20), (290, 380),
            (280, 392), (20, 392), (10, 380), (10, 20),
        ],
        "default": [
            (24, 8), (276, 8), (290, 24), (290, 376),
            (276, 392), (24, 392), (10, 376), (10, 24),
        ],
    }

    points = shapes[style["shape"]]
    pygame.draw.polygon(card, style["shell"], points)
    pygame.draw.polygon(card, style["edge"], points, width=4)

    # Top brand plate.
    brand_rect = pygame.Rect(32, 20, CARD_W - 64, 32)
    pygame.draw.rect(card, (20, 23, 32), brand_rect, border_radius=6)

    brand = CARTRIDGE_BRAND_FONT.render(style["brand"], True, style["accent"])
    screen_brand = brand
    if screen_brand.get_width() > brand_rect.width - 10:
        brand_text = style["brand"]
        while brand_text and CARTRIDGE_BRAND_FONT.size(brand_text + "...")[0] > brand_rect.width - 10:
            brand_text = brand_text[:-1]
        screen_brand = CARTRIDGE_BRAND_FONT.render(
            brand_text.rstrip() + "...", True, style["accent"]
        )

    card.blit(
        screen_brand,
        (
            brand_rect.centerx - screen_brand.get_width() // 2,
            brand_rect.centery - screen_brand.get_height() // 2,
        ),
    )

    # Cover-art window.
    art_rect = pygame.Rect(28, 62, CARD_W - 56, 276)
    pygame.draw.rect(card, (12, 14, 20), art_rect, border_radius=6)

    iw, ih = raw_img.get_size()
    ratio = min((art_rect.width - 8) / iw, (art_rect.height - 8) / ih)
    nw = max(1, int(iw * ratio))
    nh = max(1, int(ih * ratio))
    scaled = pygame.transform.smoothscale(raw_img, (nw, nh))

    card.blit(
        scaled,
        (
            art_rect.centerx - nw // 2,
            art_rect.centery - nh // 2,
        ),
    )
    pygame.draw.rect(card, style["edge"], art_rect, 2, border_radius=6)

    # Cartridge label at the bottom.
    label_rect = pygame.Rect(36, 348, CARD_W - 72, 30)
    pygame.draw.rect(card, (20, 23, 32), label_rect, border_radius=5)

    title_text = title
    while title_text and CARTRIDGE_TITLE_FONT.size(title_text)[0] > label_rect.width - 10:
        title_text = title_text[:-1]
    if title_text != title:
        title_text = title_text.rstrip() + "..."

    title_surface = CARTRIDGE_TITLE_FONT.render(
        title_text, True, (240, 240, 245)
    )
    card.blit(
        title_surface,
        (
            label_rect.centerx - title_surface.get_width() // 2,
            label_rect.centery - title_surface.get_height() // 2,
        ),
    )

    # Small colored marker at the bottom edge.
    pygame.draw.rect(
        card,
        style["accent"],
        (CARD_W // 2 - 28, 382, 56, 4),
        border_radius=2,
    )

    return card


# 6. Top HUD Bar & Game Launcher
def draw_top_hud(subtitle_text=""):
    pygame.draw.rect(screen, (17, 11, 32), (0, 0, WIDTH, 64))
    pygame.draw.line(screen, PINK, (0, 62), (WIDTH, 62), 2)
    pygame.draw.line(screen, GOLD, (0, 65), (WIDTH, 65), 1)

    brand = card_font.render("RETRO STATION", True, GOLD)
    screen.blit(brand, (24, 5))

    if subtitle_text:
        marquee(screen, hint_font, subtitle_text, (200, 210, 225), pygame.Rect(24, 31, WIDTH // 2 - 45, 30))

    now_str = datetime.now().strftime("%I:%M %p").lstrip("0")
    connection = f"{INTERNET.label}  |  {now_str}"
    _, favorite_groups = visible_library(favorites=True)
    favorite_count = sum(len(games) for games in favorite_groups.values())
    totals = f"Achievement points {PROFILE.total_score}  |  Favorites {favorite_count}  |  {len(ALL_GAMES)} ROMs"
    detail_width = max(120, WIDTH // 2 - 40)
    if BGM_TRACKS:
        track = os.path.splitext(os.path.basename(BGM_TRACKS[bgm_index]))[0]
        music = "Muted" if bgm_muted else track
        with_music = f"{music}  |  {totals}"
        if hint_font.size(with_music)[0] <= detail_width:
            totals = with_music
    for label, top, color in ((connection, 9, (145, 224, 190) if INTERNET.online else (234, 188, 130)),
                              (totals, 34, (180, 195, 215))):
        label_width = min(detail_width, hint_font.size(label)[0])
        marquee(screen, hint_font, label, color, pygame.Rect(WIDTH - label_width - 24, top - 3, label_width, 24))

def exit_station():
    pygame.mixer.music.fadeout(350)
    arcade_goodbye(screen, SFX_BACK)
    pygame.quit()
    sys.exit()


def restore_station_window():
    reset_gameplay_input()
    focus_window(pygame.display.get_wm_info().get("window"))
    # Button and focus events from the emulator session must not select a menu item.
    try:
        pygame.event.clear((pygame.KEYDOWN, pygame.KEYUP, pygame.MOUSEBUTTONDOWN,
                            pygame.MOUSEBUTTONUP, pygame.JOYBUTTONDOWN, pygame.JOYBUTTONUP,
                            pygame.CONTROLLERBUTTONDOWN, pygame.CONTROLLERBUTTONUP,
                            pygame.JOYAXISMOTION, pygame.CONTROLLERAXISMOTION, pygame.JOYHATMOTION))
    except SystemError:
        pass
    draw_retro_backdrop(pygame.time.get_ticks())
    SCREEN_SLIDE.seed(screen, "emulator-return")


def draw_game_intermission(title, selected):
    now = pygame.time.get_ticks()
    draw_cabinet(screen, now)
    span = min(660, WIDTH - 48)
    left = (WIDTH - span) // 2
    top = max(18, HEIGHT // 5 - 48)
    sign = pygame.Rect(left, top, span, 72)
    cabinet_marquee(screen, sign, title_font, "INTERMISSION")

    details = pygame.Rect(left, HEIGHT - max(79, HEIGHT // 8), span, 51)
    cabinet_button(screen, details, MINT, selected=True)
    marquee(screen, sub_font, title, GOLD, details.inflate(-28, -8), center=True)

    for index in range(9):
        lit = index == (now // 135) % 9
        color = MINT if lit else (85, 48, 105)
        for direction in (-1, 1):
            x = WIDTH // 2 + direction * (230 + index * 11)
            if 12 <= x < WIDTH - 12:
                pygame.draw.rect(screen, color, (x - 3, HEIGHT // 2 - 2, 6, 4), border_radius=1)
    panel_width = min(435, WIDTH - 44)
    panel = pygame.Rect((WIDTH - panel_width) // 2, max(sign.bottom + 8, HEIGHT // 2 - 94), panel_width, 170)
    cabinet_button(screen, panel, PINK, selected=True)
    options = ("RESUME GAME", "QUIT TO RETROSTATION", "EXIT RETROSTATION")
    rows = []
    for index, label in enumerate(options):
        rect = pygame.Rect(panel.x + 15, panel.top + 12 + index * 50, panel.width - 30, 42)
        active = index == selected
        cabinet_button(screen, rect, GOLD if active else MINT, selected=active,
                       hover=rect.collidepoint(pygame.mouse.get_pos()))
        marquee(screen, sub_font, label, GOLD if active else TEXT, rect.inflate(-24, 0), center=True)
        if active:
            selection_brackets(screen, rect.inflate(5, 4), GOLD, 1)
        rows.append(rect)
    pygame.display.flip()
    return rows


def launch_game(game):
    if not os.path.exists(game["emu"]):
        notify("Emulator missing", os.path.basename(game["emu"]), "error")
        return
    if game["core"] and not os.path.exists(game["core"]):
        notify("Emulator core missing", os.path.basename(game["core"]), "error")
        return
    if not os.path.exists(game["rom"]):
        notify("ROM file missing", game["title"], "error")
        return

    SFX_SELECT.play()
    reset_gameplay_input()
    show_loading(f"Launching {game['title']}...", os.path.basename(game["emu"]))
    pygame.mixer.music.pause()
    exit_after_game = False
    log_path = None
    try:
        started = monotonic()
        emulator = Path(game["emu"]).resolve()
        if game["core"]:
            cmd = [str(emulator)]
            portable_config = emulator.with_name("retroarch.cfg")
            if portable_config.is_file():
                cmd.extend(("--config", str(portable_config)))
            cmd.extend(("--appendconfig", PROFILE.retroarch_config(),
                        "-L", game["core"], game["rom"], "-f"))
            log_path = PROFILE.folder / "retroarch-last-run.log"
            cmd.append("--verbose")
            with log_path.open("w", encoding="utf-8") as log:
                returncode, exit_after_game = run_retroarch(
                    cmd, emulator.parent, pygame.event.pump, PREFERENCES.ingame_binding,
                    draw_menu=lambda selected: draw_game_intermission(game["title"], selected),
                    report_error=lambda detail: notify("RetroArch menu", detail, "error"),
                    log=log,
                )
                log.write(f"\nRetroArch exit code: {returncode}\n")
        else:
            returncode = subprocess.run([str(emulator), "-dvd_path", game["rom"]]).returncode
        if returncode == 0:
            before = PROFILE.score
            PROFILE.record_game(game["rom"], ROMS_DIR, monotonic() - started)
            earned = PROFILE.score - before
            if earned:
                notify("Achievement unlocked", f"+{earned} local points | {game['title']}", "achievement")
            if game["core"]:
                sync_retroachievements(PROFILE, game["rom"], refresh=True)
        else:
            detail = f"{game['title']} | Code {returncode}"
            if log_path:
                detail += f" | {log_path.name} in your profile folder"
            notify("Emulator exited with an error", detail, "error")
    except OSError as error:
        notify("Could not launch or save progress", str(error), "error")
    finally:
        pygame.mixer.music.unpause()
        restore_station_window()
    if exit_after_game:
        exit_station()

# 7. Startup Main Menu & Carousel Loop
screen_mode = "HOME"
home_index = 0
HOME_ITEMS = [
    ("PLAY GAMES", "Browse your full ROM library"),
    ("FAVORITES", "Jump straight to your starred games"),
    ("RESCAN ROMS", "Scan your profile's ROM folder"),
    ("EXIT", "Close Retro Station"),
]
HOME_ITEMS.insert(2, ("STORE", "Download and import games"))
HOME_ITEMS.insert(4, ("PROFILE", "Customize and view achievements"))
HOME_ITEMS[5:5] = [("SETTINGS", "Network and internet"), ("FILES", "Browse drives and folders")]
INTERNET = InternetStatus()
HOME_HOVER_SCALE = [1.0] * len(HOME_ITEMS)
MENU_FEEDBACK = ButtonFeedback()
SCREEN_SLIDE = ScreenSlide()
CAROUSEL_HOVER = {}
CARD_SOURCES = OrderedDict()
COVER_PENDING = {}
COVER_MISSES = set()
COVER_REFRESH = None
GAME_GROUPS = None
CAROUSEL_HITS = []
CAROUSEL_VELOCITY = 0.0
CAROUSEL_KEY = None
last_frame_time = pygame.time.get_ticks()

selected = 0
visual_pos = 0.0
carousel_goal = None
favorites_only = False
popup_open = False
delete_confirmation = None
popup_index = 0

selected_system = None

def invalidate_favorite_groups():
    global GAME_GROUPS
    GAME_GROUPS = None


def visible_library(*, favorites=None):
    global GAME_GROUPS
    if GAME_GROUPS is None:
        all_groups, favorite_groups = {}, {}
        for game in ALL_GAMES:
            system = game["system"]
            all_groups.setdefault(system, []).append(game)
            if game["rom"] in FAVORITES:
                favorite_groups.setdefault(system, []).append(game)
        GAME_GROUPS = ((sorted(all_groups), all_groups), (sorted(favorite_groups), favorite_groups))
    return GAME_GROUPS[favorites_only if favorites is None else favorites]

def rescan_library():
    global ALL_GAMES, selected_system, selected, visual_pos, carousel_goal, GAME_GROUPS

    ALL_GAMES = scan_roms()
    GAME_GROUPS = None
    CARD_SOURCES.clear()
    COVER_MISSES.clear()
    card_layers.cache_clear()
    selected_system = None
    selected = 0
    visual_pos = 0.0
    carousel_goal = None

    for idx, game in enumerate(ALL_GAMES):
        pct = 0.15 + 0.85 * (idx / max(1, len(ALL_GAMES)))
        show_loading(
            f"Loading ({idx + 1}/{len(ALL_GAMES)}): {game['title']}",
            game["rom"],
            pct,
        )
def fetch_cover_art(title, art, system):
    destination = Path(art)
    with NamedTemporaryFile(dir=destination.parent, suffix=".png", delete=False) as file:
        temporary = Path(file.name)
    try:
        if download_boxart(title, str(temporary), system):
            temporary.replace(destination)
            return True
        return False
    finally:
        temporary.unlink(missing_ok=True)


def queue_cover_art(game, *, refresh=False):
    global COVER_REFRESH
    art = game["art"]
    if art in COVER_PENDING:
        return
    if len(COVER_PENDING) >= 2:
        if refresh:
            COVER_REFRESH = game
        return
    if not refresh and (art in COVER_MISSES or os.path.exists(art)):
        return
    future = COVER_PENDING[art] = Future()

    def download():
        try:
            future.set_result(fetch_cover_art(game["title"], art, game["system"]))
        except Exception as exc:
            future.set_exception(exc)

    Thread(target=download, name="cover-art", daemon=True).start()


def collect_cover_art():
    global COVER_REFRESH
    for art, future in tuple(COVER_PENDING.items()):
        if not future.done():
            continue
        del COVER_PENDING[art]
        try:
            installed = future.result()
        except Exception as exc:
            print("Cover art error:", exc)
            installed = False
        if installed:
            COVER_MISSES.discard(art)
            for key in tuple(CARD_SOURCES):
                if key[1] == art:
                    del CARD_SOURCES[key]
        else:
            COVER_MISSES.add(art)
    if COVER_REFRESH is not None and len(COVER_PENDING) < 2:
        game, COVER_REFRESH = COVER_REFRESH, None
        queue_cover_art(game, refresh=True)


def load_game_surface(game, key):
    raw = None

    if os.path.exists(game["art"]):
        try:
            raw = pygame.image.load(game["art"]).convert_alpha()
        except Exception:
            try:
                os.remove(game["art"])
            except OSError:
                pass

    if raw is None:
        raw = pygame.Surface((240, 270))
        raw.fill((34, 38, 56))

        fallback_font = pygame.font.SysFont("arial", 24, bold=True)
        fallback_text = fallback_font.render(
            game["title"][:18], True, (235, 240, 250)
        )
        raw.blit(
            fallback_text,
            (
                raw.get_width() // 2 - fallback_text.get_width() // 2,
                raw.get_height() // 2 - fallback_text.get_height() // 2,
            ),
        )

    CARD_SOURCES[key] = build_framed_card(
        raw,
        game["system"],
        game["title"],
    )
    CARD_SOURCES.move_to_end(key)
    if len(CARD_SOURCES) > 24:
        CARD_SOURCES.popitem(last=False)


def home_tile(index):
    columns = 4
    gap = 18
    width = min(250, (WIDTH - 64 - gap * (columns - 1)) // columns)
    height = min(132, max(78, (HEIGHT - 270 - gap) // 2))
    left = (WIDTH - columns * width - gap * (columns - 1)) // 2
    top = max(216, (HEIGHT - (2 * height + gap)) // 2)
    row, column = divmod(index, columns)
    return pygame.Rect(left + column * (width + gap), top + row * (height + gap), width, height)


def can_delete_profile(profile):
    store = profile_stores.get(profile.folder)
    return (store is None or not store.busy or not store.results.empty()
            or not store.catalog_results.empty())


def switch_profile(deleted=False):
    global PROFILE, ROMS_DIR, FAV_FILE, FAVORITES, rom_store, favorites_only
    global home_index, popup_open

    if deleted:
        profile_stores.pop(PROFILE.folder, None)
    else:
        collect_points(PROFILE)
    next_profile = profile_screen(screen, BASE_DIR, backdrop=draw_retro_backdrop,
                                  can_delete=can_delete_profile)
    if next_profile is None:
        pygame.quit()
        sys.exit()
    PROFILE = next_profile
    ROMS_DIR = str(profile_roms_dir(PROFILE))
    FAV_FILE = PROFILE.folder / "favorites.json"
    FAVORITES = load_favorites()
    favorites_only = popup_open = False
    home_index = 0
    if PROFILE.folder not in profile_stores:
        profile_stores[PROFILE.folder] = RomStore(ROMS_DIR, SYSTEM_MAP, MEDIA_TEMPLATE_NAMES, rescan_library)
    rom_store = profile_stores[PROFILE.folder]
    rescan_library()


def activate_home_item(index, mouse=False):
    global screen_mode, favorites_only, selected, visual_pos, home_index, carousel_goal

    home_index = index
    if mouse:
        MENU_FEEDBACK.click(("home", index))
    else:
        SFX_SELECT.play()

    if index == 0:  # Play Games
        favorites_only = False
        selected = 0
        visual_pos = 0.0
        carousel_goal = None
        screen_mode = "CAROUSEL"

    elif index == 1:  # Favorites
        favorites_only = True
        selected = 0
        visual_pos = 0.0
        carousel_goal = None
        screen_mode = "CAROUSEL"

    elif index == 2:  # Store
        rom_store.open()
        screen_mode = "STORE"

    elif index == 3:  # Rescan ROMs
        rescan_library()

    elif index == 4:  # Profile
        result = profile_screen(screen, BASE_DIR, PROFILE, ALL_GAMES, ROMS_DIR, draw_retro_backdrop,
                                can_delete=can_delete_profile)
        if result is SIGN_OUT or result is PROFILE_DELETED:
            switch_profile(deleted=result is PROFILE_DELETED)
        SCREEN_SLIDE.seed(screen, "profile-return")

    elif index in (5, 6):
        utility_screen(screen, BASE_DIR, "settings" if index == 5 else "files", INTERNET,
                       draw_retro_backdrop, roms_dir=ROMS_DIR,
                       preferences=PREFERENCES, apply_audio=apply_audio_settings, preview_startup=SFX_BOOT.play)
        SCREEN_SLIDE.seed(screen, "utility-return")

    elif index == 7:  # Exit
        exit_station()


def game_popup_options(game, confirm):
    if confirm and game and confirm == game["rom"]:
        return ["Delete permanently", "Cancel"]
    favorite = game and game["rom"] in FAVORITES
    return ["Play Game", "Remove from Favorites" if favorite else "Add to Favorites",
            "Refresh Cover Art", "Delete Game", "Back"]


def activate_popup_choice():
    global popup_open, popup_index, delete_confirmation

    if not current_game:
        popup_open = False
        return

    options = game_popup_options(current_game, delete_confirmation)
    if options != popup_options or popup_index >= len(options):
        return
    choice = options[popup_index]
    if choice == "Delete Game":
        delete_confirmation = current_game["rom"]
        popup_index = 1
        return

    if choice == "Cancel":
        delete_confirmation = None
        popup_index = 3
        return

    if choice == "Delete permanently":
        rom = delete_confirmation
        popup_open, delete_confirmation = False, None
        try:
            if rom_store.busy:
                raise ValueError("Wait for the Store to finish its current task.")
            fingerprint = rom_store.installed_receipt(rom)
            shared = delete_game(PROFILE, ROMS_DIR, rom, [game["rom"] for game in ALL_GAMES])
            FAVORITES.discard(rom)
            try:
                save_favorites(FAVORITES)
                rom_store.forget_receipt(fingerprint)
            finally:
                rescan_library()
                if hasattr(rom_store, "refresh_installed"):
                    rom_store.refresh_installed()
            notify("Game deleted", "Shared saves were kept." if shared else current_game["title"])
        except (OSError, ValueError) as error:
            notify("Could not finish deleting the game", str(error), "error")
        return

    if choice == "Play Game":
        popup_open = False
        launch_game(current_game)

    elif "Favorites" in choice:
        if current_game["rom"] in FAVORITES:
            FAVORITES.remove(current_game["rom"])
        else:
            FAVORITES.add(current_game["rom"])
        invalidate_favorite_groups()
        save_favorites(FAVORITES)
        SFX_SELECT.play()
        popup_open = False

    elif choice == "Refresh Cover Art":
        SFX_SELECT.play()
        show_loading(
            f"Refreshing cover art: {current_game['title']}...",
            current_game["art"],
        )
        queue_cover_art(current_game, refresh=True)
        popup_open = False

    elif choice == "Back":
        popup_open = False
        SFX_BACK.play()

SYSTEM_BRANDING = {
    "Nintendo (NES)": ("NES", (230, 55, 65)),
    "Super Nintendo (SNES)": ("SUPER NES", (180, 95, 245)),
    "Sega Genesis / Mega Drive": ("SEGA", (70, 145, 255)),
    "Game Boy Advance": ("GBA", (120, 100, 255)),
    "Game Boy Color": ("GBC", (70, 205, 130)),
    "Game Boy": ("GAME BOY", (180, 195, 205)),
    "Nintendo 64": ("N64", (235, 75, 75)),
    "Arcade (FBNeo)": ("ARCADE", (245, 160, 55)),
}

CONSOLE_ICONS = ConsoleIcons(BASE_DIR)
SYSTEM_LOGO_FONT = pygame.font.SysFont("arial", 24, bold=True)
SYSTEM_TAB_FONT = pygame.font.SysFont("arial", 13, bold=True)


def get_system_tab_rects(systems):
    if not systems:
        return []

    margin = 32
    gap = 10
    available_width = max(320, WIDTH - margin * 2)
    tab_width = min(
        210,
        (available_width - gap * (len(systems) - 1)) // len(systems),
    )

    total_width = len(systems) * tab_width + (len(systems) - 1) * gap
    start_x = (WIDTH - total_width) // 2
    tab_y = 82
    tab_height = 76

    return [
        (
            system,
            pygame.Rect(
                start_x + index * (tab_width + gap),
                tab_y,
                tab_width,
                tab_height,
            ),
        )
        for index, system in enumerate(systems)
    ]


def draw_system_tabs(systems, active_system):

    for index, (system, rect) in enumerate(get_system_tab_rects(systems)):
        logo, accent = SYSTEM_BRANDING.get(
            system,
            (system.split()[0].upper(), (0, 200, 180)),
        )

        is_active = system == active_system
        is_hovered, pressed = (False, False) if popup_open else MENU_FEEDBACK.state(("system", system), rect)

        cabinet_button(screen, rect, accent, hover=is_hovered, pressed=pressed, selected=is_active)
        logo_bounds = pygame.Rect(rect.x + 6, rect.y + 8, rect.width - 12, 35)
        icon = CONSOLE_ICONS.image(system, logo_bounds)
        if icon is not None:
            screen.blit(icon, icon.get_rect(center=logo_bounds.center))
        else:
            marquee(screen, SYSTEM_LOGO_FONT, logo, GOLD if is_active else accent,
                    logo_bounds, center=True)
        marquee(screen, SYSTEM_TAB_FONT, system.upper(), TEXT if is_active else MUTED,
                pygame.Rect(rect.x + 6, rect.y + 43, rect.width - 12, 21), center=True)
        console_lights(screen, rect, GOLD if is_active else accent, index, is_active)


rom_store = RomStore(ROMS_DIR, SYSTEM_MAP, MEDIA_TEMPLATE_NAMES, rescan_library)
profile_stores = {PROFILE.folder: rom_store}
if PREFERENCES.seen_update != UPDATE_ID:
    notify("RetroStation updated", "Marquee Arc, Card Stack, and faster game browsing")
    PREFERENCES.seen_update = UPDATE_ID
    try:
        PREFERENCES.save()
    except OSError:
        pass

while True:
    rom_store.poll()
    collect_cover_art()
    now_ms = pygame.time.get_ticks()
    frame_dt = min(max((now_ms - last_frame_time) / 1000.0, 0.0), 0.05)
    last_frame_time = now_ms

    available_systems, game_groups = visible_library()

    if selected_system not in available_systems:
        selected_system = available_systems[0] if available_systems else None

    GAMES = game_groups.get(selected_system, ())

    if GAMES and selected >= len(GAMES):
        selected = len(GAMES) - 1
        visual_pos = float(selected)
        carousel_goal = None

    current_game = GAMES[selected] if GAMES else None
    popup_options = game_popup_options(current_game, delete_confirmation)

    for event in controller_events():
        if controller_event(event):
            continue
        if event.type == pygame.MOUSEBUTTONDOWN and SCREEN_SLIDE.moving():
            continue
        if event.type == pygame.QUIT:
            pygame.quit()
            sys.exit()

        if screen_mode == "STORE":
            if not rom_store.handle(event, WIDTH, HEIGHT):
                screen_mode = "HOME"
            continue

        # HOME MENU: mouse, keyboard, and controller
        if screen_mode == "HOME":
            if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                for index in range(len(HOME_ITEMS)):
                    rect = home_tile(index)
                    if rect.collidepoint(event.pos):
                        home_index = index
                        activate_home_item(index, mouse=True)
                        break

            elif event.type == pygame.KEYDOWN:
                if event.key in (pygame.K_F6, pygame.K_F7):
                    home_index = (home_index + (1 if event.key == pygame.K_F7 else -1)) % len(HOME_ITEMS)
                    SFX_MOVE.play()
                elif event.key in (pygame.K_LEFT, pygame.K_RIGHT, pygame.K_UP, pygame.K_DOWN):
                    step = {pygame.K_LEFT: -1, pygame.K_RIGHT: 1, pygame.K_UP: -4, pygame.K_DOWN: 4}
                    home_index = (home_index + step[event.key]) % len(HOME_ITEMS)
                    SFX_MOVE.play()

                elif event.key in (pygame.K_RETURN, pygame.K_SPACE):
                    activate_home_item(home_index)

                elif event.key == pygame.K_ESCAPE:
                    exit_station()

                elif event.key == pygame.K_m and BGM_TRACKS:
                    bgm_muted = not bgm_muted
                    pygame.mixer.music.set_volume(
                        0.0 if bgm_muted else PREFERENCES.volumes["music"] / 100
                    )

                elif event.key == pygame.K_n and len(BGM_TRACKS) > 1:
                    play_bgm()

            elif event.type == pygame.JOYHATMOTION:
                hx, hy = event.value
                if hx or hy:
                    home_index = (home_index + (hx or -4 * hy)) % len(HOME_ITEMS)
                    SFX_MOVE.play()

            elif event.type == pygame.JOYBUTTONDOWN:
                if event.button == 0:
                    activate_home_item(home_index)
                elif event.button == 1:
                    exit_station()

        # ROM CAROUSEL: mouse, keyboard, and controller
        else:
            if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                if popup_open:
                    box_h = 364
                    by = HEIGHT // 2 - box_h // 2

                    for index in range(len(popup_options)):
                        option_rect = pygame.Rect(
                            WIDTH // 2 - 196,
                            by + 80 + index * 52 - 6,
                            392,
                            42,
                        )
                        if option_rect.collidepoint(event.pos):
                            popup_index = index
                            activate_popup_choice()
                            break

                else:
                    tab_clicked = False

                    for system, tab_rect in get_system_tab_rects(available_systems):
                        if tab_rect.collidepoint(event.pos):
                            selected_system = system
                            selected = 0
                            visual_pos = 0.0
                            carousel_goal = None
                            MENU_FEEDBACK.click(("system", system))
                            tab_clicked = True
                            break

                    if not tab_clicked and GAMES:
                        for index, rom, rect, slot in reversed(CAROUSEL_HITS):
                            if index < len(GAMES) and GAMES[index]["rom"] == rom and rect.collidepoint(event.pos):
                                if selected == index and abs(rect.centerx - WIDTH // 2) <= 24:
                                    delete_confirmation = None
                                    popup_open = True
                                    popup_index = 0
                                else:
                                    selected = index
                                    carousel_goal = slot
                                MENU_FEEDBACK.click(("game", rom))
                                break

            elif event.type == pygame.KEYDOWN:
                if popup_open:
                    if event.key in (pygame.K_UP, pygame.K_F6):
                        popup_index = (popup_index - 1) % len(popup_options)
                        SFX_MOVE.play()

                    elif event.key in (pygame.K_DOWN, pygame.K_F7):
                        popup_index = (popup_index + 1) % len(popup_options)
                        SFX_MOVE.play()

                    elif event.key in (pygame.K_RETURN, pygame.K_SPACE):
                        activate_popup_choice()

                    elif event.key == pygame.K_ESCAPE:
                        popup_open = False
                        SFX_BACK.play()

                else:
                    if event.key in (pygame.K_UP, pygame.K_F6) and available_systems:
                        system_index = available_systems.index(selected_system)
                        selected_system = available_systems[
                            (system_index - 1) % len(available_systems)
                        ]
                        selected = 0
                        visual_pos = 0.0
                        carousel_goal = None
                        SFX_MOVE.play()

                    elif event.key in (pygame.K_DOWN, pygame.K_F7) and available_systems:
                        system_index = available_systems.index(selected_system)
                        selected_system = available_systems[
                            (system_index + 1) % len(available_systems)
                        ]
                        selected = 0
                        visual_pos = 0.0
                        carousel_goal = None
                        SFX_MOVE.play()

                    elif event.key == pygame.K_LEFT and GAMES:
                        if carousel_goal is None or carousel_goal % len(GAMES) != selected:
                            carousel_goal = selected + round((visual_pos - selected) / len(GAMES)) * len(GAMES)
                        carousel_goal -= 1
                        selected = (selected - 1) % len(GAMES)
                        SFX_MOVE.play()

                    elif event.key == pygame.K_RIGHT and GAMES:
                        if carousel_goal is None or carousel_goal % len(GAMES) != selected:
                            carousel_goal = selected + round((visual_pos - selected) / len(GAMES)) * len(GAMES)
                        carousel_goal += 1
                        selected = (selected + 1) % len(GAMES)
                        SFX_MOVE.play()

                    elif event.key in (pygame.K_RETURN, pygame.K_SPACE) and GAMES:
                        delete_confirmation = None
                        popup_open = True
                        popup_index = 0
                        SFX_SELECT.play()

                    elif event.key == pygame.K_f:
                        favorites_only = not favorites_only
                        selected = 0
                        visual_pos = 0.0
                        carousel_goal = None
                        SFX_MOVE.play()

                    elif event.key == pygame.K_m and BGM_TRACKS:
                        bgm_muted = not bgm_muted
                        pygame.mixer.music.set_volume(
                            0.0 if bgm_muted else PREFERENCES.volumes["music"] / 100
                        )

                    elif event.key == pygame.K_n and len(BGM_TRACKS) > 1:
                        play_bgm()

                    elif event.key == pygame.K_ESCAPE:
                        screen_mode = "HOME"
                        popup_open = False
                        SFX_BACK.play()

            elif event.type == pygame.JOYHATMOTION:
                hx, hy = event.value

                if popup_open:
                    if hy == 1:
                        popup_index = (popup_index - 1) % len(popup_options)
                        SFX_MOVE.play()
                    elif hy == -1:
                        popup_index = (popup_index + 1) % len(popup_options)
                        SFX_MOVE.play()

                else:
                    if hy == 1 and available_systems:
                        system_index = available_systems.index(selected_system)
                        selected_system = available_systems[
                            (system_index - 1) % len(available_systems)
                        ]
                        selected = 0
                        visual_pos = 0.0
                        carousel_goal = None
                        SFX_MOVE.play()

                    elif hy == -1 and available_systems:
                        system_index = available_systems.index(selected_system)
                        selected_system = available_systems[
                            (system_index + 1) % len(available_systems)
                        ]
                        selected = 0
                        visual_pos = 0.0
                        carousel_goal = None
                        SFX_MOVE.play()

                    elif hx == -1 and GAMES:
                        if carousel_goal is None or carousel_goal % len(GAMES) != selected:
                            carousel_goal = selected + round((visual_pos - selected) / len(GAMES)) * len(GAMES)
                        carousel_goal -= 1
                        selected = (selected - 1) % len(GAMES)
                        SFX_MOVE.play()

                    elif hx == 1 and GAMES:
                        if carousel_goal is None or carousel_goal % len(GAMES) != selected:
                            carousel_goal = selected + round((visual_pos - selected) / len(GAMES)) * len(GAMES)
                        carousel_goal += 1
                        selected = (selected + 1) % len(GAMES)
                        SFX_MOVE.play()

            elif event.type == pygame.JOYBUTTONDOWN:
                if popup_open:
                    if event.button == 0:
                        activate_popup_choice()
                    elif event.button == 1:
                        popup_open = False
                        SFX_BACK.play()

                else:
                    if event.button == 0 and GAMES:
                        delete_confirmation = None
                        popup_open = True
                        popup_index = 0
                        SFX_SELECT.play()

                    elif event.button == 1:
                        screen_mode = "HOME"
                        popup_open = False
                        SFX_BACK.play()

                    elif event.button == 3:
                        favorites_only = not favorites_only
                        selected = 0
                        visual_pos = 0.0
                        carousel_goal = None
                        SFX_MOVE.play()


    # 8. Draw Startup Main Menu & Carousel
    # Refresh the displayed list after input changes Play/Favorites
    available_systems, game_groups = visible_library()

    if selected_system not in available_systems:
        selected_system = available_systems[0] if available_systems else None

    GAMES = game_groups.get(selected_system, ())

    if GAMES and selected >= len(GAMES):
        selected = len(GAMES) - 1
        visual_pos = float(selected)
        carousel_goal = None

    current_game = GAMES[selected] if GAMES else None
    popup_options = game_popup_options(current_game, delete_confirmation)

    draw_retro_backdrop(now_ms)
    INTERNET.update()
    collect_points(PROFILE)
    MENU_FEEDBACK.begin()
    center_x = WIDTH // 2
    center_y = HEIGHT // 2

    if screen_mode != "CAROUSEL":
        CAROUSEL_KEY = None

    if screen_mode == "HOME":
        draw_top_hud("MAIN MENU")

        marquee_width = min(620, WIDTH - 54)
        marque = pygame.Rect(center_x - marquee_width // 2, 83, marquee_width, 79)
        cabinet_marquee(screen, marque, title_font, "RETRO STATION")
        marquee(screen, sub_font, f"Welcome, {PROFILE.data['name']}!  |  {PROFILE.data['badge']}  |  {PROFILE.total_score} achievement points",
                PROFILE.accent, pygame.Rect(24, 169, WIDTH - 48, 31), center=True)

        hover_lerp = 1.0 - math.exp(-16.0 * frame_dt)

        for idx_h, (item_title, item_desc) in enumerate(HOME_ITEMS):
            is_sel = idx_h == home_index
            hit_rect = home_tile(idx_h)
            tile_w, tile_h = hit_rect.size
            is_hovered, pressed = MENU_FEEDBACK.state(("home", idx_h), hit_rect)

            target_scale = 0.98 if pressed else 1.06 if is_hovered else 1.0
            HOME_HOVER_SCALE[idx_h] += (
                target_scale - HOME_HOVER_SCALE[idx_h]
            ) * hover_lerp

            scale = HOME_HOVER_SCALE[idx_h]
            draw_w = round(tile_w * scale)
            draw_h = round(tile_h * scale)
            tile_rect = pygame.Rect(0, 0, draw_w, draw_h)
            tile_rect.center = hit_rect.center

            tile_accent = (MINT, GOLD, PINK, MINT, PINK, GOLD, MINT, PINK)[idx_h]
            cabinet_button(screen, tile_rect, tile_accent, hover=is_hovered, pressed=pressed, selected=is_sel)
            console_lights(screen, tile_rect, tile_accent, idx_h, is_sel)
            if is_sel:
                selection_brackets(screen, tile_rect.inflate(7, 7), tile_accent, 2)
            title_color = tile_accent if is_sel or is_hovered else TEXT
            marquee(screen, home_title_font, item_title, title_color,
                    pygame.Rect(tile_rect.x + 10, tile_rect.top + round(tile_rect.height * .13),
                                tile_rect.width - 20, 40), center=True)

            max_desc_width = tile_rect.width - 30
            words = item_desc.split()
            desc_lines = []
            current_line = ""

            for word in words:
                test_line = f"{current_line} {word}".strip()
                if current_line and hint_font.size(test_line)[0] > max_desc_width:
                    desc_lines.append(current_line)
                    current_line = word
                else:
                    current_line = test_line

            if current_line:
                desc_lines.append(current_line)

            desc_y = tile_rect.top + round(tile_rect.height * .50)
            if len(desc_lines) > 2:
                desc_lines = [desc_lines[0], " ".join(desc_lines[1:])]
            for line in desc_lines:
                marquee(screen, hint_font, line, MUTED,
                        pygame.Rect(tile_rect.x + 15, desc_y, max_desc_width, hint_font.get_linesize()),
                        center=True)
                desc_y += hint_font.get_linesize() + 2

        footer = hint_font.render(
            prompt("Left / Right: Browse   |   Enter: Options   |   F: Favorites   |   M: Mute   |   N: Next Song   |   ESC: Main Menu", controller_prompt("home")),
            True,
            (150, 165, 185),
        )
        screen.blit(footer, (center_x - footer.get_width() // 2, HEIGHT - 45))

    elif screen_mode == "STORE":
        draw_top_hud("STORE")
        rom_store.draw(screen)

    else:
        soften_carousel_backdrop(screen)
        section_title = selected_system or "NO SYSTEMS"
        if favorites_only:
            section_title = "Favorites: " + section_title
        draw_top_hud(section_title)
        draw_system_tabs(available_systems, selected_system)

        if GAMES:
            if len(GAMES) == 1:
                target_pos = 0.0
            elif carousel_goal is not None and carousel_goal % len(GAMES) == selected:
                target_pos = carousel_goal
            else:
                game_count = len(GAMES)
                target_pos = selected + round((visual_pos - selected) / game_count) * game_count
            carousel_goal = target_pos

            carousel_key = (PROFILE.folder, selected_system, favorites_only)
            if CAROUSEL_KEY != carousel_key:
                CAROUSEL_KEY, CAROUSEL_VELOCITY = carousel_key, 0.0
            visual_pos, CAROUSEL_VELOCITY = settle_position(visual_pos, CAROUSEL_VELOCITY, target_pos, frame_dt, PREFERENCES.motion)

        if not GAMES:
            CAROUSEL_HITS.clear()
            msg = (
                "No favorite games yet."
                if favorites_only
                else f"No ROMs found in {ROMS_DIR}"
            )
            empty_msg = card_font.render(msg, True, (0, 230, 180))
            screen.blit(
                empty_msg,
                (center_x - empty_msg.get_width() // 2, center_y),
            )
        else:
            layout = []
            style = PREFERENCES.layout
            spacing, radius = carousel_geometry(style, WIDTH, CARD_W)
            viewport = screen.get_rect()
            for slot in carousel_slots(len(GAMES), visual_pos, radius):
                i = slot % len(GAMES)
                game = GAMES[i]
                offset = slot - visual_pos
                opacity = min(1, max(0, (radius - abs(offset)) / (.85 if style == "focus" else .55)))
                if opacity <= 0:
                    continue
                focused = slot == target_pos
                scale, height_offset = carousel_card_pose(style, offset)
                scale = min(scale, min(1.15, max(.55, (HEIGHT - 325) / CARD_H)))
                base = pygame.Rect(0, 0, int(CARD_W * scale), int(CARD_H * scale))
                base.center = (center_x + round(offset * spacing),
                               (175 + HEIGHT - 150) // 2 + height_offset)
                if not viewport.colliderect(base.inflate(44, 52)):
                    continue
                layout.append((slot, i, game, base, focused, opacity))
            layout.sort(key=lambda item: abs(item[0] - visual_pos), reverse=True)
            for _, _, game, _, _, _ in reversed(layout):
                if len(COVER_PENDING) >= 2:
                    break
                queue_cover_art(game)
            mouse = pygame.mouse.get_pos()
            hovered = None if popup_open else next(
                (slot for slot, _, _, base, _, opacity in reversed(layout)
                 if opacity > .3 and base.inflate(12, 20).collidepoint(mouse)), None)
            active_keys = {slot for slot, *_ in layout}
            for key in CAROUSEL_HOVER.keys() - active_keys:
                del CAROUSEL_HOVER[key]
            CAROUSEL_HITS.clear()
            ease = 1 - math.exp(-14 * frame_dt)
            for slot, i, game, base, focused, opacity in layout:
                rom = game["rom"]
                lift = CAROUSEL_HOVER.get(slot, 0)
                lift += (float(slot == hovered) - lift) * ease
                CAROUSEL_HOVER[slot] = lift
                visual_width = max(8, round(base.width * (1 + .055 * lift) / 8) * 8)
                visual_height = max(8, round(visual_width * CARD_H / CARD_W))
                rect = pygame.Rect(0, 0, visual_width, visual_height)
                rect.center = base.center
                float_y = round(6 * math.sin(now_ms * math.tau / 2900)) if focused else 0
                rect.y -= round(12 * lift) + float_y
                x, y, w, h = rect
                if opacity > .3:
                    CAROUSEL_HITS.append((i, rom, rect, slot))
                key = (rom, game["art"])
                if key not in CARD_SOURCES:
                    load_game_surface(game, key)
                CARD_SOURCES.move_to_end(key)
                card, shadow = card_layers(CARD_SOURCES[key], (w, h))
                if slot == hovered:
                    MENU_FEEDBACK.state(("game", rom), rect)
                stage = pygame.Rect(base.x + 15, base.bottom - 6, max(12, base.width - 30), 14)
                platform = card_platform(stage.width, slot == hovered)
                platform.set_alpha(round(255 * opacity))
                screen.blit(platform, stage)
                shadow.set_alpha(round(255 * opacity))
                card.set_alpha(round(255 * opacity))
                screen.blit(shadow, (x + 10, y + 12))
                screen.blit(card, (x, y))


                if game["rom"] in FAVORITES:
                    badge = hint_font.render("FAV", True, (255, 215, 0))
                    badge.set_alpha(round(255 * opacity))
                    screen.blit(badge, (x + w - badge.get_width() - 8, y + 8))

                if opacity > .5 and (focused or lift > .04):
                    tint = GOLD if focused else PINK
                    selection_brackets(screen, rect.inflate(14, 14), tint, 2 if focused else 1)
                if focused:
                    title_display = (
                        "Favorite: " + game["title"]
                        if game["rom"] in FAVORITES
                        else game["title"]
                    )
                    marquee(screen, card_font, title_display, GOLD,
                            pygame.Rect(26, y + h + 18, WIDTH - 52, 42), center=True)
                    marquee(screen, sub_font, game["system"], MUTED,
                            pygame.Rect(26, y + h + 57, WIDTH - 52, 29), center=True)

        if popup_open and current_game:
            soften_carousel_backdrop(screen)

            box_w, box_h = 440, 364
            bx = center_x - box_w // 2
            by = center_y - box_h // 2
            pygame.draw.rect(
                screen, (24, 15, 42),
                (bx, by, box_w, box_h),
                border_radius=12,
            )
            pygame.draw.rect(
                screen, PINK,
                (bx, by, box_w, box_h),
                3,
                border_radius=12,
            )

            marquee(screen, card_font, current_game["title"], (255, 255, 255),
                    pygame.Rect(bx + 24, by + 17, box_w - 48, 43), center=True)

            if delete_confirmation:
                marquee(screen, hint_font, "Delete this ROM and its local saves and progress?", PINK,
                        pygame.Rect(bx + 18, by + 186, box_w - 36, 38), center=True)

            for idx_opt, opt_text in enumerate(popup_options):
                oy = by + 80 + idx_opt * 52
                is_sel = idx_opt == popup_index
                option_rect = pygame.Rect(bx + 24, oy - 6, box_w - 48, 42)
                hover, pressed = MENU_FEEDBACK.state(("option", idx_opt), option_rect)
                cabinet_button(screen, option_rect, MINT, hover=hover, pressed=pressed, selected=is_sel)
                marquee(screen, sub_font, opt_text, MINT if is_sel else TEXT,
                        option_rect.inflate(-18, 0), center=True)

        footer = hint_font.render(
            prompt("Up / Down: Console   |   Left / Right: Game   |   Enter: Options   |   F: Favorites   |   ESC: Main Menu", controller_prompt("games")),
            True,
            (150, 165, 185),
        )
        screen.blit(footer, (center_x - footer.get_width() // 2, HEIGHT - 45))

    MENU_FEEDBACK.finish()
    view = rom_store.preview.url if screen_mode == "STORE" and rom_store.preview else None
    SCREEN_SLIDE.draw(screen, (screen_mode, view, PROFILE.folder))
    draw_notifications(screen)
    pygame.display.flip()
    clock.tick(60)


