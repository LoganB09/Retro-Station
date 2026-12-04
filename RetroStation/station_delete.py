"""Remove a ROM and its private, attributable local progress."""

from copy import deepcopy
from pathlib import Path
import shutil
from tempfile import mkdtemp


def delete_game(profile, roms_dir, rom, other_roms):
    root = Path(roms_dir).resolve()
    source = Path(rom)
    if source.is_symlink():
        raise ValueError("Linked ROM files must be removed in File Explorer.")
    source = source.resolve()
    if not source.is_relative_to(root) or not source.is_file():
        raise ValueError("The ROM is no longer in this profile's library.")
    key = source.relative_to(root).as_posix()
    stem = source.stem.casefold()
    paths = [source]
    shared_save = any(Path(other).stem.casefold() == stem for other in other_roms if Path(other) != Path(rom))
    if not shared_save:
        for folder, suffixes in (
            ("saves", (".srm", ".sav", ".rtc", ".eep", ".fla", ".mcr", ".mcd", ".dsv", ".sra")),
            ("states", (".state", ".state.auto")),
        ):
            target = profile.folder / folder
            if target.is_symlink():
                continue
            for path in target.rglob("*"):
                if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(target.resolve()):
                    continue
                name = path.name.casefold()
                if any(name == stem + suffix for suffix in suffixes):
                    paths.append(path)
                elif folder == "states" and name.startswith(stem + ".state"):
                    slot = name[len(stem + ".state"):]
                    if slot.isdecimal() or slot in (".png", ".auto.png") or (
                        slot.endswith(".png") and slot[:-4].isdecimal()
                    ):
                        paths.append(path)
    backup = deepcopy(profile.data)
    quarantine = Path(mkdtemp(prefix=".deleting-game-", dir=profile.folder))
    moved = []
    try:
        for index, path in enumerate(paths):
            destination = quarantine / str(index)
            path.replace(destination)
            moved.append((path, destination))
        profile.data["played"] = [played for played in profile.data["played"] if played != key]
        profile.data.get("game_stats", {}).pop(key, None)
        profile.save()
    except (OSError, ValueError):
        profile.data.clear()
        profile.data.update(backup)
        for original, staged in reversed(moved):
            staged.replace(original)
        quarantine.rmdir()
        raise
    shutil.rmtree(quarantine)
    return shared_save
