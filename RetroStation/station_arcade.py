"""Shared cabinet styling for RetroStation's native Pygame screens."""

from datetime import datetime
from functools import lru_cache
from math import ceil, exp, floor, isqrt, sin, tau

import pygame

INK = (12, 9, 24)
TEXT = (247, 238, 251)
MUTED = (189, 176, 207)
MINT = (95, 249, 206)
PINK = (255, 99, 170)
GOLD = (255, 209, 107)
EDGE = (90, 67, 119)
SAUCER = (
    "....1111....",
    "...122221...",
    "..11111111..",
    ".1333333331.",
    "111111111111",
    "..4.4..4.4..",
)


def arcade_font(size):
    return pygame.font.SysFont("consolas,dejavusansmono,couriernew", size, bold=True)


SKIES = {
    "morning": ((22, 24, 53), (61, 34, 57), (175, 97, 81)),
    "day": ((14, 40, 69), (30, 69, 97), (150, 126, 75)),
    "evening": ((27, 16, 49), (73, 28, 64), (172, 69, 104)),
    "night": ((8, 10, 29), (26, 20, 54), (87, 95, 139)),
}


def local_sky(hour):
    if 5 <= hour < 9:
        return "morning"
    if 9 <= hour < 17:
        return "day"
    if 17 <= hour < 21:
        return "evening"
    return "night"


@lru_cache(maxsize=8)
def cabinet_background(size, phase="night"):
    width, height = size
    surface = pygame.Surface(size)
    horizon = int(height * .64)
    sky, glow, orb = SKIES[phase]
    for y in range(height):
        factor = y / max(1, horizon) if y < horizon else (height - y) / max(1, height - horizon)
        color = tuple(round(a + (b - a) * factor) for a, b in zip(sky, glow))
        if y % 4 == 0:
            color = tuple(max(0, value - 4) for value in color)
        pygame.draw.line(surface, color, (0, y), (width, y))
    radius = max(1, min(width, height) // (12 if phase == "night" else 5))
    sun_x = width * 3 // 4 if phase == "night" else width // 2
    sun_y = horizon - radius // 3 if phase in ("morning", "evening") else horizon // 2
    for offset in range(-radius, radius + 1):
        y = sun_y + offset
        if y >= horizon or (offset > 0 and offset % 13 >= 8):
            continue
        half = isqrt(radius * radius - offset * offset)
        blend = (offset + radius) / (2 * radius)
        color = tuple(round(component * (1 - .34 * blend)) for component in orb)
        pygame.draw.line(surface, color, (sun_x - half, y), (sun_x + half, y))
    for i, x in enumerate(range(0, width, max(11, width // 52))):
        building = 8 + (i * 37 % max(10, height // 12))
        size_x = max(6, width // 62)
        pygame.draw.rect(surface, (16, 11, 34), (x, horizon - building, size_x, building))
        if i % 3 == 0:
            pygame.draw.rect(surface, (109, 57, 101), (x + 3, horizon - building + 4, 2, 3))
    pygame.draw.line(surface, (106, 46, 120), (0, horizon), (width, horizon), 2)
    for column in range(-10, 11):
        pygame.draw.line(surface, (56, 32, 80),
                         (width // 2 + column * width // 25, horizon),
                         (width // 2 + column * width // 5, height))
    return surface


def moving_grid_rows(horizon, height, ticks):
    phase = (ticks % 1450) / 1450
    for index in range(13):
        depth = (index + phase) / 13
        yield horizon + round((height - horizon - 1) * depth ** 2), depth


def draw_sky_animation(screen, width, horizon, ticks):
    # Slow, occasional flyby. The sprite stays small beside the menu.
    flyby = ticks % 18000
    if flyby < 11500:
        pixel = 2 if width < 1000 else 3
        sprite_width = len(SAUCER[0]) * pixel
        origin_x = round((width + 2 * sprite_width) * flyby / 11500) - sprite_width
        origin_y = int(horizon * .45 + 9 * sin(tau * flyby / 4200))
        light = (187, 110, 166) if ticks // 330 % 2 else (126, 78, 161)
        palette = {"1": (120, 76, 146), "2": (109, 148, 173), "3": (74, 47, 110), "4": light}
        for row, pattern in enumerate(SAUCER):
            for column, color in enumerate(pattern):
                if color in palette:
                    pygame.draw.rect(screen, palette[color],
                                     (origin_x + column * pixel, origin_y + row * pixel, pixel, pixel))

    meteor = ticks % 9800
    if meteor < 1050:
        x = width * 3 // 4 - meteor // 5
        y = horizon // 4 + meteor // 10
        for i in range(5):
            color = (150 - i * 19, 125 - i * 15, 183 - i * 17)
            pygame.draw.rect(screen, color, (x + i * 5, y - i * 2, 3, 2))


def draw_cabinet(screen, ticks):
    phase = local_sky(datetime.now().hour)
    screen.blit(cabinet_background(screen.get_size(), phase), (0, 0))
    width, height = screen.get_size()
    horizon = int(height * .64)
    for y, depth in moving_grid_rows(horizon, height, ticks):
        color = (47 + int(34 * depth), 31 + int(9 * depth), 69 + int(37 * depth))
        pygame.draw.line(screen, color, (0, y), (width, y), 1 + int(depth > .8))
    for i in range(38 if phase == "night" else 12 if phase == "evening" else 0):
        x = (71 + i * 137 + ticks * (1 + i % 3) // 240) % max(1, width)
        y = 68 + (i * 59) % max(1, horizon - 76)
        bright = ((ticks // 550) + i * 3) % 7 in (0, 1)
        color = (145, 106, 165) if bright else (76, 56, 104)
        pygame.draw.rect(screen, color, (x, y, 3 if bright else 2, 2))
    draw_sky_animation(screen, width, horizon, ticks)
    for x in (10, width - 12):
        pygame.draw.rect(screen, (61, 36, 86), (x, 72, 2, max(0, height - 144)))
    pulse = (ticks // 200) % 8
    for i in range(8):
        color = MINT if i == pulse else (49, 64, 79)
        pygame.draw.rect(screen, color, (18 + i * 10, height - 13, 5, 3))
        pygame.draw.rect(screen, color, (width - 23 - i * 10, height - 13, 5, 3))


def cabinet_button(screen, rect, accent=MINT, *, hover=False, pressed=False, selected=False, danger=False):
    if rect.width < 8 or rect.height < 8:
        return
    border = (250, 111, 128) if danger else accent
    active = hover or selected or pressed
    fill = ((92, 29, 52) if danger else (54, 42, 77)) if pressed else (
        (69, 26, 49) if danger else (41, 29, 64)) if hover else (29, 21, 47) if selected else (21, 16, 37)
    pygame.draw.rect(screen, (8, 6, 17), rect.move(0, 3), border_radius=4)
    pygame.draw.rect(screen, fill, rect, border_radius=4)
    pygame.draw.rect(screen, border if active or danger else EDGE, rect, 2 if active else 1, border_radius=4)
    pygame.draw.line(screen, border if active else (104, 64, 126),
                     (rect.left + 6, rect.top + 4), (rect.left + min(rect.width - 6, 28), rect.top + 4))
    if hover and rect.width >= 55:
        sweep = (pygame.time.get_ticks() // 18) % (rect.width - 20)
        pygame.draw.rect(screen, border, (rect.left + 7 + sweep, rect.bottom - 4, 5, 2))


def cabinet_marquee(screen, rect, font, title):
    pygame.draw.rect(screen, (17, 11, 32), rect, border_radius=7)
    pygame.draw.rect(screen, PINK, rect, 2, border_radius=7)
    pygame.draw.line(screen, GOLD, (rect.x + 18, rect.bottom - 7), (rect.right - 18, rect.bottom - 7))
    label = font.render(title, True, GOLD)
    offset_x = rect.centerx - label.get_width() // 2
    offset_y = rect.centery - label.get_height() // 2
    shadow = font.render(title, True, (126, 36, 108))
    screen.blit(shadow, (offset_x + 3, offset_y + 4))
    screen.blit(label, (offset_x, offset_y))
    for side in (-1, 1):
        x = rect.centerx + side * (label.get_width() // 2 + 23)
        if rect.left + 9 < x < rect.right - 9:
            pygame.draw.rect(screen, MINT, (x - 4, rect.centery - 4, 8, 8))
            pygame.draw.rect(screen, PINK, (x - 2, rect.centery - 2, 4, 4))
    for i in range(8):
        x = rect.left + 16 + i * 6
        y = rect.top + 8 + i % 2 * 6
        pygame.draw.rect(screen, (98, 46, 110), (x, y, 5, 5))
        pygame.draw.rect(screen, (98, 46, 110), (rect.right - (x - rect.left) - 5, y, 5, 5))
    lamp_count = max(0, (rect.width - 56) // 18)
    if lamp_count:
        lit = pygame.time.get_ticks() // 115 % lamp_count
        for index in range(lamp_count):
            color = GOLD if index == lit else PINK if index == (lit - 1) % lamp_count else (96, 53, 83)
            pygame.draw.rect(screen, color, (rect.left + 28 + index * 18, rect.bottom - 11, 4, 3))


def soften_carousel_backdrop(screen):
    width, height = screen.get_size()
    small = pygame.transform.smoothscale(screen, (max(1, width // 9), max(1, height // 9)))
    screen.blit(pygame.transform.smoothscale(small, (width, height)), (0, 0))
    screen.blit(carousel_tint((width, height)), (0, 0))


@lru_cache(maxsize=3)
def carousel_tint(size):
    layer = pygame.Surface(size, pygame.SRCALPHA)
    layer.fill((18, 13, 34, 77))
    return layer


def selection_brackets(screen, rect, color, width=2):
    length = max(6, min(18, rect.width // 7, rect.height // 7))
    for x, dx in ((rect.left, 1), (rect.right - 1, -1)):
        for y, dy in ((rect.top, 1), (rect.bottom - 1, -1)):
            pygame.draw.line(screen, color, (x, y), (x + dx * length, y), width)
            pygame.draw.line(screen, color, (x, y), (x, y + dy * length), width)


class ScreenSlide:
    duration = 230

    def __init__(self):
        self.key = None
        self.started = 0
        self.last_frame = None
        self.outgoing = None

    def seed(self, screen, key):
        self.key = key
        self.last_frame = screen.copy()
        self.outgoing = None

    def moving(self):
        return self.outgoing is not None and pygame.time.get_ticks() - self.started < self.duration

    def draw(self, screen, key):
        now = pygame.time.get_ticks()
        if self.last_frame is None or self.last_frame.get_size() != screen.get_size():
            self.seed(screen, key)
            return
        if key != self.key:
            self.key, self.started = key, now
            self.outgoing = self.last_frame.copy()
        if self.moving():
            progress = (now - self.started) / self.duration
            eased = 1 - (1 - progress) ** 3
            width = screen.get_width()
            shift = round(width * (1 - eased))
            self.last_frame.blit(screen, (0, 0))
            screen.blit(self.outgoing, (shift - width, 0))
            screen.blit(self.last_frame, (shift, 0))
        else:
            self.outgoing = None
        self.last_frame.blit(screen, (0, 0))


def carousel_geometry(style, width, card_width):
    spacing = {
        "shelf": min(245, width * .24),
        "arcade": min(350, width * .32),
        "focus": min(290, width * .35),
        "arc": min(295, width * .27),
        "stack": min(195, width * .19),
    }[style]
    radius = 1.0 if style == "focus" else max(2.0, (width + card_width) / (2 * spacing))
    if style == "stack":
        radius = min(radius, 3.4)
    return spacing, radius


def carousel_card_pose(style, offset):
    distance = abs(offset)
    if style == "arc":
        return max(.55, 1.15 - distance * .32), min(75, round(distance ** 1.55 * 31))
    if style == "stack":
        return max(.53, 1.15 - distance * .23), round(max(-2.5, min(2.5, offset)) * 22)
    return max(.80, 1.15 - distance * .30), 0


@lru_cache(maxsize=24)
def card_layers(source, size):
    card = pygame.transform.smoothscale(source, size)
    shadow = pygame.mask.from_surface(card).to_surface(
        setcolor=(6, 8, 14, 180), unsetcolor=(0, 0, 0, 0),
    )
    return card, shadow


@lru_cache(maxsize=32)
def card_platform(width, highlighted):
    platform = pygame.Surface((width, 14), pygame.SRCALPHA)
    pygame.draw.rect(platform, (30, 13, 49), platform.get_rect(), border_radius=4)
    pygame.draw.line(platform, PINK if highlighted else (100, 57, 118),
                     (3, 13), (width - 3, 13), 2)
    return platform


def carousel_slots(count, position, radius):
    """Keep each copy moving along a fixed slot as the carousel wraps."""
    if count == 1:
        return range(1)
    return range(ceil(position - radius), floor(position + radius) + 1)


def settle_position(position, velocity, target, elapsed, motion="standard"):
    """Critically damped camera movement with continuous velocity."""
    damping = {"float": 13, "standard": 19, "quick": 29}[motion]
    displacement = position - target
    drift = velocity + damping * displacement
    decay = exp(-damping * elapsed)
    position = target + (displacement + drift * elapsed) * decay
    velocity = (velocity - damping * drift * elapsed) * decay
    if abs(position - target) < .001 and abs(velocity) < .02:
        return target, 0.0
    return position, velocity


def console_lights(screen, rect, accent, index, selected):
    if rect.width < 40:
        return
    phase = pygame.time.get_ticks() // (125 if selected else 176) + index
    count = max(3, min(11, (rect.width - 18) // 8))
    x = rect.centerx - (count * 7 - 3) // 2
    muted = tuple(component // 4 for component in accent)
    for dot in range(count):
        color = accent if dot == phase % count else muted
        pygame.draw.rect(screen, color, (x + dot * 7, rect.bottom - 6, 4, 2))
