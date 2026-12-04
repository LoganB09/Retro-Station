"""Machine-wide audio preferences for the RetroStation cabinet."""

import json
from pathlib import Path

from station_ingame import DEFAULT_MENU_BINDING, MENU_BUTTONS

DEFAULT_VOLUMES = {"startup": 100, "music": 30, "selection": 100}
UPDATE_ID = "carousel-styles-and-performance-1"
LAYOUTS = {"arcade": "Arcade Carousel", "shelf": "Compact Shelf", "focus": "Single Game Focus",
           "arc": "Marquee Arc", "stack": "Card Stack"}
MOTIONS = {"float": "Soft Glide", "standard": "Smooth Slide", "quick": "Quick Slide"}


class Preferences:
    def __init__(self, base):
        self.path = Path(base) / "settings.json"
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        self.volumes = DEFAULT_VOLUMES.copy()
        saved = data.get("volumes")
        if isinstance(saved, dict):
            for channel, value in saved.items():
                if channel in self.volumes and type(value) is int:
                    self.volumes[channel] = min(100, max(0, value))
        self.layout = next((key for key in LAYOUTS if key == data.get("layout")), "arcade")
        self.motion = next((key for key in MOTIONS if key == data.get("motion")), "standard")
        binding = data.get("ingame_binding")
        self.ingame_binding = DEFAULT_MENU_BINDING
        if (isinstance(binding, list) and len(binding) == 2
                and all(isinstance(name, str) and name in MENU_BUTTONS for name in binding)
                and binding[0] != binding[1]):
            self.ingame_binding = tuple(binding)
        self.seen_update = data.get("seen_update")

    def set_volume(self, channel, percent):
        self.volumes[channel] = min(100, max(0, round(percent)))
        self.save()

    def set_display(self, field, value):
        choices = {"layout": LAYOUTS, "motion": MOTIONS}[field]
        if value in choices:
            setattr(self, field, value)
            self.save()

    def set_ingame_binding(self, index, direction):
        current = list(self.ingame_binding)
        choices = [name for name in MENU_BUTTONS if name != current[1 - index]]
        current[index] = choices[(choices.index(current[index]) + direction) % len(choices)]
        self.ingame_binding = tuple(current)
        self.save()

    def save(self):
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"volumes": self.volumes, "seen_update": self.seen_update,
                                         "layout": self.layout, "motion": self.motion,
                                         "ingame_binding": self.ingame_binding}, indent=2),
                             encoding="utf-8")
        temporary.replace(self.path)
