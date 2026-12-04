"""Short, non-blocking RetroStation notifications."""

from collections import deque
from math import sin, pi

import pygame

from station_controls import add_device, draw_controls, remove_device

from station_arcade import GOLD, MINT, PINK, TEXT, arcade_font, cabinet_button
from station_feedback import play_feedback
from station_text import marquee

_pending = deque(maxlen=12)
_current = None
_started = 0
_controllers = {}
_fonts = None


def notify(title, detail, kind="info"):
    item = (title, detail, kind)
    if item != _current and item not in _pending:
        _pending.append(item)


def add_controller(device, announce=True):
    try:
        joystick = pygame.joystick.Joystick(device)
        identifier = joystick.get_instance_id()
        if identifier not in _controllers:
            _controllers[identifier] = joystick
            name = add_device(joystick)
            if announce:
                notify("Controller connected", name)
    except pygame.error:
        if announce:
            notify("Controller error", "The controller could not be opened.", "error")


def controller_event(event):
    if event.type == pygame.JOYDEVICEADDED:
        add_controller(event.device_index)
        return True
    if event.type == pygame.JOYDEVICEREMOVED:
        remove_device(event.instance_id)
        joystick = _controllers.pop(event.instance_id, None)
        try:
            name = joystick.get_name() if joystick else "A controller was disconnected."
        except pygame.error:
            name = "A controller was disconnected."
        notify("Controller disconnected", name)
        return True
    return False


def draw_notifications(screen):
    global _current, _started, _fonts
    draw_controls(screen, marquee, MINT)
    now = pygame.time.get_ticks()
    if _current is not None and now - _started >= 3800:
        _current = None
    if _current is None and _pending:
        _current = _pending.popleft()
        _started = now
        kind = _current[2]
        play_feedback(f"notice_{kind}" if kind in ("error", "achievement", "install") else "notice_info")
    if _current is None:
        return
    if _fonts is None:
        _fonts = arcade_font(17), pygame.font.SysFont("arial", 16)
    title, detail, kind = _current
    color = {"achievement": GOLD, "error": PINK}.get(kind, MINT)
    age = now - _started
    reveal = min(1, age / 200, (3800 - age) / 240)
    w = min(350, screen.get_width() - 24)
    x = screen.get_width() - w - 16 + round((w + 16) * (1 - sin(reveal * pi / 2)))
    rect = pygame.Rect(x, 74, w, 62)
    cabinet_button(screen, rect, color, selected=True)
    marquee(screen, _fonts[0], title, color, pygame.Rect(x + 12, 82, w - 24, 20))
    marquee(screen, _fonts[1], detail, TEXT, pygame.Rect(x + 12, 107, w - 24, 20))
