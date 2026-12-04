"""Match supported cartridge ROMs and read RetroAchievements progress."""

from concurrent.futures import Future
import hashlib
import json
from pathlib import Path
from threading import Lock, Thread
from time import time

import requests

API = "https://retroachievements.org/API/"
SYSTEMS = {".nes": 7, ".sfc": 3, ".smc": 3, ".gb": 4, ".gba": 5, ".gbc": 6}
CACHE_AGE = 7 * 24 * 60 * 60
_PENDING = {}
_EARNED = {}
_LOCK = Lock()


class SyncError(ValueError):
    """An error with a fixed user-facing message that contains no credentials."""


def rom_hash(path):
    extension = path.suffix.lower()
    with path.open("rb") as stream:
        if extension == ".nes" and stream.read(4) == b"NES\x1a":
            stream.seek(16)
        elif extension in (".sfc", ".smc") and path.stat().st_size % 8192 == 512:
            stream.seek(512)
        else:
            stream.seek(0)
        digest = hashlib.md5(usedforsecurity=False)
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
        return digest.hexdigest()


def api(endpoint, key, params):
    try:
        with requests.get(API + endpoint, params={**params, "y": key},
                          timeout=(5, 12), allow_redirects=False) as response:
            status = response.status_code
            if status == 401:
                raise SyncError("RA rejected the Web API key (401). Copy it again from Settings.")
            if status == 403:
                raise SyncError("RA denied access (403). Check that the Web API key is current.")
            if status == 404:
                detail = "Check your RetroAchievements username." if "UserProgress" in endpoint else "The console catalog is unavailable."
                raise SyncError(f"RA returned 404. {detail}")
            if status == 429:
                raise SyncError("RA is rate-limiting requests (429). Try Refresh later.")
            if status != 200:
                raise SyncError(f"RetroAchievements returned HTTP {status}.")
            try:
                return response.json()
            except ValueError:
                raise SyncError("RA returned a web page instead of achievement data.") from None
    except requests.Timeout:
        raise SyncError("RetroAchievements timed out. Try Refresh.") from None
    except requests.RequestException:
        raise SyncError("Could not reach RetroAchievements. Check your internet connection.") from None


def game_index(folder, system, key):
    path = folder / f"ra-hashes-{system}.json"
    try:
        if time() - path.stat().st_mtime < CACHE_AGE:
            cached = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(cached, dict):
                return cached
    except (OSError, ValueError):
        pass
    data = api("API_GetGameList.php", key, {"i": system, "h": 1, "f": 1})
    if not isinstance(data, list):
        raise SyncError("RA did not return a game list. Check your Web API key.")
    index = {digest.lower(): game["ID"] for game in data for digest in game.get("Hashes", [])}
    temporary = path.with_suffix(".tmp")
    try:
        temporary.write_text(json.dumps(index), encoding="utf-8")
        temporary.replace(path)
    except OSError:
        pass
    return index


def lookup(folder, rom, user, key):
    system = SYSTEMS.get(rom.suffix.lower())
    if not system:
        return "Online lookup currently supports NES, SNES, GB, GBC and GBA.", []
    # Serialize console index refreshes to avoid redundant requests and cache writes.
    with _INDEX_LOCK:
        game_id = game_index(folder, system, key).get(rom_hash(rom))
    if not game_id:
        return "This ROM version has no matching RetroAchievements set.", []
    data = api("API_GetGameInfoAndUserProgress.php", key, {"g": game_id, "u": user})
    achievements = data.get("Achievements") if isinstance(data, dict) else None
    if achievements == []:
        achievements = {}
    if not isinstance(achievements, dict):
        raise SyncError("RA did not return progress. Check your username and Web API key.")
    rows = sorted(
        ({**achievement, "_ra_id": str(achievement_id)} for achievement_id, achievement in achievements.items()),
        key=lambda item: item.get("DisplayOrder", 0),
    )
    return data.get("Title", rom.stem), rows


_INDEX_LOCK = Lock()


def sync(profile, rom, refresh=False):
    user = profile.data.get("ra_username", "")
    key = profile.data.get("ra_key", "")
    if not (user and key):
        return None
    rom = Path(rom)
    signature = (profile.folder, rom, user, key)
    with _LOCK:
        previous = _PENDING.get(signature)
        if previous and (not refresh or not previous.done()):
            return previous
        future = Future()
        _PENDING[signature] = future

    def worker():
        try:
            result = lookup(profile.folder, rom, user, key)
            earned = {row["_ra_id"]: int(row["Points"]) for row in result[1]
                      if row.get("_ra_id") and (row.get("DateEarned") or row.get("DateEarnedHardcore"))}
            if earned:
                with _LOCK:
                    by_account = _EARNED.setdefault(profile.folder, {})
                    by_account.setdefault(user.casefold(), {}).update(earned)
            future.set_result(result)
        except SyncError as error:
            future.set_result((str(error), []))
        except OSError:
            future.set_result(("Could not read this ROM. Check that the file is still installed.", []))
        except (ValueError, TypeError, KeyError, AttributeError):
            future.set_result(("RA returned achievement data in an unexpected format.", []))

    Thread(target=worker, daemon=True).start()
    return future


def collect_points(profile):
    """Merge earned IDs on the UI thread so repeat syncs never double-count."""
    changed = False
    new_count = 0
    current_user = profile.data.get("ra_username", "").casefold()
    with _LOCK:
        pending = _EARNED.pop(profile.folder, {})
    for user, earned in pending.items():
        ledger = profile.data.setdefault("ra_earned", {}).setdefault(user, {})
        for achievement_id, points in earned.items():
            if ledger.get(achievement_id) != points:
                if user == current_user and achievement_id not in ledger:
                    new_count += 1
                ledger[achievement_id] = points
                changed = True
    if changed:
        profile.save()
    if new_count:
        from station_notifications import notify
        notify("RetroAchievements synced", f"{new_count} earned achievement{'s' if new_count != 1 else ''} added to your profile.",
               "achievement")
