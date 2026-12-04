"""Short arcade boot sequence shown before the profile picker."""

import pygame

from station_arcade import GOLD, MINT, MUTED, PINK, arcade_font, cabinet_marquee, draw_cabinet
from station_controls import events
from station_notifications import controller_event, draw_notifications
from station_text import marquee


def arcade_startup(screen, sound):
    width, height = screen.get_size()
    center = width // 2
    clock = pygame.time.Clock()
    duration = 2100
    title = arcade_font(max(16, min(62, (width - 48) // 10)))
    status = arcade_font(17)
    started = pygame.time.get_ticks()
    sound.play()
    while (elapsed := pygame.time.get_ticks() - started) < duration:
        for event in events():
            if controller_event(event):
                continue
            if event.type == pygame.QUIT:
                return False
            if ((event.type == pygame.KEYDOWN and event.key in (pygame.K_RETURN, pygame.K_SPACE, pygame.K_ESCAPE))
                    or (event.type == pygame.JOYBUTTONDOWN and event.button in (0, 1))
                    or (event.type == pygame.MOUSEBUTTONDOWN and event.button == 1)):
                return True

        progress = elapsed / duration
        draw_cabinet(screen, pygame.time.get_ticks())
        span = min(720, width - 32)
        rise = round(24 * (1 - min(1, elapsed / 410)) ** 2)
        sign = pygame.Rect(center - span // 2, height // 2 - 84 + rise, span, 88)
        cabinet_marquee(screen, sign, title, "RETRO STATION")

        bar_width = min(360, span - 24)
        track = pygame.Rect(center - bar_width // 2, sign.bottom + 52, bar_width, 14)
        pygame.draw.rect(screen, (19, 13, 35), track, border_radius=5)
        pygame.draw.rect(screen, PINK, track, width=1, border_radius=5)
        filled = max(1, round((bar_width - 6) * progress))
        pygame.draw.rect(screen, MINT, (track.x + 3, track.y + 3, filled, 8), border_radius=3)
        label = "POWERING ON" if elapsed < 650 else "WARMING UP THE CABINET" if elapsed < 1450 else "READY TO PLAY"
        marquee(screen, status, label, GOLD, pygame.Rect(sign.x, track.y - 35, span, 25), center=True)
        marquee(screen, status, "Press a confirm button to skip", MUTED,
                pygame.Rect(sign.x, track.bottom + 17, span, 26), center=True)
        draw_notifications(screen)
        pygame.display.flip()
        clock.tick(60)
    return True


def arcade_goodbye(screen, sound):
    width, height = screen.get_size()
    clock = pygame.time.Clock()
    title = arcade_font(max(16, min(52, (width - 48) // 13)))
    small = arcade_font(18)
    started = pygame.time.get_ticks()
    sound.play()
    while (elapsed := pygame.time.get_ticks() - started) < 1750:
        pygame.event.pump()
        draw_cabinet(screen, pygame.time.get_ticks())
        span = min(690, width - 32)
        sign = pygame.Rect((width - span) // 2, height // 2 - 65, span, 88)
        cabinet_marquee(screen, sign, title, "THANKS FOR PLAYING")
        marquee(screen, small, "RETRO STATION  |  CABINET POWERING DOWN", MINT,
                pygame.Rect(sign.x, sign.bottom + 15, span, 35), center=True)
        if elapsed > 1100:
            shade = pygame.Surface(screen.get_size())
            shade.set_alpha(min(255, round(255 * (elapsed - 1100) / 650)))
            screen.blit(shade, (0, 0))
        pygame.display.flip()
        clock.tick(60)
