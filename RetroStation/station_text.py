"""Shared text editing and bounded labels for RetroStation screens."""

from functools import lru_cache

import pygame


def fit_text(font, text, width):
    if font.size(text)[0] <= width:
        return text
    if font.size("...")[0] > width:
        return ""
    while text and font.size(text + "...")[0] > width:
        text = text[:-1]
    return text + "..."


def clipboard(paste, value=""):
    try:
        if not pygame.scrap.get_init():
            pygame.scrap.init()
        if paste:
            data = pygame.scrap.get(pygame.SCRAP_TEXT) or b""
            encoding = "utf-16-le" if len(data) >= 2 and data[1] == 0 else "utf-8"
            return data.decode(encoding, errors="replace").rstrip("\x00")
        pygame.scrap.put(pygame.SCRAP_TEXT, value.encode("utf-8"))
    except (pygame.error, NotImplementedError):
        return None


class TextEdit:
    def __init__(self):
        self.selected = False

    def handle(self, event, value, limit, secret=False):
        if event.type == pygame.TEXTINPUT:
            incoming = event.text
        elif event.type == pygame.KEYDOWN:
            if event.mod & (pygame.KMOD_CTRL | pygame.KMOD_META):
                if event.key == pygame.K_a:
                    self.selected = True
                    return value
                if event.key == pygame.K_c:
                    if not secret:
                        clipboard(False, value)
                    return value
                if event.key != pygame.K_v:
                    return None
                incoming = clipboard(True)
                if incoming is None:
                    return value
            elif event.key in (pygame.K_BACKSPACE, pygame.K_DELETE):
                result = "" if self.selected else value[:-1] if event.key == pygame.K_BACKSPACE else value
                self.selected = False
                return result
            else:
                return None
        else:
            return None
        base = "" if self.selected else value
        self.selected = False
        return (base + "".join(char for char in incoming if char.isprintable()))[:limit]


def draw_input(screen, rect, font, label, color, accent, selected):
    visible = label
    available = max(0, rect.width - 24)
    while visible and font.size(visible)[0] > available:
        visible = visible[1:]
    if visible != label:
        visible = "..." + visible
        while len(visible) > 1 and font.size(visible)[0] > available:
            visible = "..." + visible[2:]
    text = font.render(visible, True, color)
    x = rect.x + 10
    y = rect.centery - text.get_height() // 2
    if selected:
        pygame.draw.rect(screen, (60, 83, 110), (x, y, text.get_width(), text.get_height()))
    screen.blit(text, (x, y))
    if pygame.time.get_ticks() % 1000 < 650:
        caret = min(rect.right - 7, x + text.get_width() + 2)
        pygame.draw.line(screen, accent, (caret, y), (caret, y + text.get_height()), 2)


@lru_cache(maxsize=128)
def render_label(font, text, color):
    return font.render(text, True, color)


def marquee(screen, font, text, color, rect, center=False):
    """Keep full labels visible when possible and pan overflowing labels both ways."""
    if rect.width <= 0 or rect.height <= 0:
        return
    label = render_label(font, text, tuple(color))
    overflow = max(0, label.get_width() - rect.width)
    if overflow:
        travel = max(1, round(overflow * 1000 / 45))
        phase = pygame.time.get_ticks() % (2 * travel + 1800)
        if phase < 900:
            offset = 0
        elif phase < 900 + travel:
            offset = round(overflow * (phase - 900) / travel)
        elif phase < 1800 + travel:
            offset = overflow
        else:
            offset = round(overflow * (1 - (phase - 1800 - travel) / travel))
        x = rect.x
    else:
        offset = 0
        x = rect.centerx - label.get_width() // 2 if center else rect.x
    screen.blit(label, (x, rect.centery - min(label.get_height(), rect.height) // 2),
                pygame.Rect(offset, 0, rect.width, rect.height))
