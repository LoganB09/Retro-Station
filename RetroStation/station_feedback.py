"""Quiet, shared mouse feedback for RetroStation controls."""

from array import array
from math import sin, tau

import pygame

_sounds = None
_last_hover = -1000
_volume = 1.0
_NOTES = {
    "hover": ((560, .032, .035),),
    "click": ((690, .060, .07),),
    "notice_info": ((523, .085, .082), (659, .095, .075)),
    "notice_error": ((330, .092, .095), (220, .138, .09)),
    "notice_achievement": ((523, .072, .085), (659, .072, .088),
                           (784, .090, .09), (1047, .118, .08)),
    "notice_install": ((392, .070, .085), (587, .070, .088), (784, .142, .085)),
}


def set_feedback_volume(level):
    global _volume
    _volume = level


def play_feedback(kind):
    global _sounds, _last_hover
    now = pygame.time.get_ticks()
    if kind == "hover" and now - _last_hover < 110:
        return
    if _sounds is None:
        mixer = pygame.mixer.get_init()
        if not mixer or mixer[1] != -16:
            return
        rate, _, channels = mixer
        _sounds = {}
        for name, notes in _NOTES.items():
            samples = array("h")
            for frequency, duration, level in notes:
                length = max(1, int(duration * rate))
                for index in range(length):
                    envelope = min(1, index / max(1, .005 * rate)) * (1 - index / length) ** 2
                    sample = int(32767 * level * envelope * sin(tau * frequency * index / rate))
                    samples.extend([sample] * channels)
            try:
                _sounds[name] = pygame.mixer.Sound(buffer=samples.tobytes())
            except pygame.error:
                pass
    sound = _sounds.get(kind)
    if sound and _volume:
        sound.set_volume(_volume)
        sound.play()
        if kind == "hover":
            _last_hover = now


class ButtonFeedback:
    def __init__(self):
        self.previous = None
        self.current = None
        self.position = None
        self.pressed = None
        self.clicked_at = -1000

    def begin(self):
        self.current = None
        self.mouse = pygame.mouse.get_pos()
        self.down = pygame.mouse.get_pressed()[0]

    def state(self, key, rect):
        hovered = rect.collidepoint(self.mouse)
        if hovered:
            self.current = key
        pressed = hovered and (self.down or (
            self.pressed == key and pygame.time.get_ticks() - self.clicked_at < 110
        ))
        return hovered, pressed

    def finish(self):
        if self.current is not None and self.current != self.previous and self.mouse != self.position and not self.down:
            if self.position is not None:
                play_feedback("hover")
        self.previous = self.current
        self.position = self.mouse

    def click(self, key):
        self.pressed = key
        self.clicked_at = pygame.time.get_ticks()
        play_feedback("click")
