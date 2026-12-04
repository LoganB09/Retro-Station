"""Local RetroStation profiles, save directories, and milestones."""

import hashlib
import hmac
import json
import secrets
import shutil
import pygame
from station_ra import collect_points, sync
from station_feedback import ButtonFeedback
from station_controls import controller_prompt, events as controller_events, prompt
from station_notifications import controller_event, draw_notifications
from station_arcade import TEXT, ScreenSlide, arcade_font, cabinet_button, draw_cabinet
from station_text import TextEdit, draw_input, marquee
from pathlib import Path


STYLES = {
    "Mint": (79, 240, 196),
    "Violet": (194, 160, 255),
    "Rose": (255, 158, 187),
    "Gold": (255, 207, 112),
    "Ice": (145, 210, 255),
}
BADGES = ("Player", "Explorer", "Collector", "Speedrunner", "Retro Fan")
MILESTONES = ((1, "First Game", 10), (5, "Game Explorer", 25),
              (10, "Arcade Regular", 50), (25, "Retro Collector", 100))
GAME_GOALS = (
    ("Press Start", "Play this game", 1, "sessions", 5),
    ("One More Round", "Play 3 sessions", 3, "sessions", 15),
    ("Stay Awhile", "Play for 15 minutes total", 900, "seconds", 20),
)
PROFILE_TABS = (("edit", "Customize"), ("achievements", "Achievements"),
                ("ra", "RetroAchievements"), ("signout", "Sign out"))
SIGN_OUT = object()
PROFILE_DELETED = object()


def delete_profile(base, profile, password):
    root = Path(base).resolve() / "profiles"
    folder = profile.folder.absolute()
    if (root.resolve() != root or folder.parent != root or folder.resolve() != folder
            or not (folder / "profile.json").is_file()):
        raise ValueError("Could not verify the profile folder.")
    if profile.data.get("digest"):
        digest = password_digest(password, bytes.fromhex(profile.data["salt"]))
        if not hmac.compare_digest(digest, profile.data["digest"]):
            raise ValueError("Incorrect profile password.")
    shutil.rmtree(folder)


def profile_roms_dir(profile):
    folder = profile.folder / "ROMs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def rebase_rom_favorites(favorites, legacy, destination):
    updated = set()
    for favorite in favorites:
        try:
            relative = Path(favorite).relative_to(legacy)
        except ValueError:
            updated.add(favorite)
        else:
            updated.add(str(destination / relative))
    return updated


def password_digest(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000).hex()


class Profile:
    def __init__(self, folder, data):
        self.folder = folder
        self.data = data

    @property
    def accent(self):
        return STYLES[self.data["style"]]

    @property
    def online_score(self):
        user = self.data.get("ra_username", "").casefold()
        return sum(self.data.get("ra_earned", {}).get(user, {}).values()) if user else 0

    @property
    def total_score(self):
        return self.score + self.online_score

    @property
    def score(self):
        return (sum(points for _, points, unlocked in self.milestones() if unlocked)
                + sum(points for key in self.data["played"]
                      for _, _, points, unlocked in self.game_goals(key, played=True)
                      if unlocked))

    def milestones(self):
        played = len(self.data["played"])
        for count, title, points in MILESTONES:
            yield (f"{title} | {min(count, played)}/{count} different games",
                   points, played >= count)
        stats = self.data.get("game_stats", {}).values()
        sessions = sum(game["sessions"] for game in stats)
        seconds = sum(game["seconds"] for game in stats)
        yield (f"Back for More | {min(10, sessions)}/10 sessions", 30, sessions >= 10)
        yield (f"Arcade Hour | {min(60, int(seconds // 60))}/60 minutes", 40, seconds >= 3600)

    def game_goals(self, key, played=None):
        stats = self.data.get("game_stats", {}).get(key, {})
        if played is None:
            played = key in self.data["played"]
        progress = {"sessions": stats.get("sessions", int(played)), "seconds": stats.get("seconds", 0)}
        for title, description, target, metric, points in GAME_GOALS:
            if metric == "seconds":
                description += f" ({min(15, int(progress[metric] // 60))}/15 min)"
            elif target > 1:
                description += f" ({min(target, progress[metric])}/{target})"
            yield title, description, points, progress[metric] >= target

    def save(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary = self.folder / "profile.tmp"
        temporary.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        temporary.replace(self.folder / "profile.json")

    def record_game(self, rom, roms_dir, seconds=0):
        key = Path(rom).relative_to(roms_dir).as_posix()
        per_game = self.data.setdefault("game_stats", {})
        stats = per_game.setdefault(key, {"sessions": int(key in self.data["played"]), "seconds": 0})
        stats["sessions"] += 1
        stats["seconds"] += max(0, seconds)
        if key not in self.data["played"]:
            self.data["played"].append(key)
        self.save()

    def retroarch_config(self):
        paths = {
            "input_autodetect_enable": "true",
            "pause_nonactive": "true",
            "video_windowed_fullscreen": "true",
        }
        for setting, name in (("savefile_directory", "saves"), ("savestate_directory", "states")):
            target = self.folder / name
            target.mkdir(exist_ok=True)
            paths[setting] = target.resolve().as_posix()
        config = self.folder / "retroarch-profile.cfg"
        config.write_text("".join(f'{key} = "{value}"\n' for key, value in paths.items()),
                          encoding="utf-8")
        return str(config)


def load_profiles(root):
    for path in sorted(root.glob("*/profile.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if (isinstance(data["name"], str) and data["style"] in STYLES
                    and isinstance(data["played"], list)):
                yield Profile(path.parent, data)
        except (OSError, ValueError, KeyError, TypeError):
            continue


def create_profile(base, data):
    root = Path(base) / "profiles"
    first = not any(root.glob("*/profile.json"))
    profile = Profile(root / secrets.token_hex(8), {**data, "played": []})
    profile.folder.mkdir(parents=True)
    if first:
        favorites = Path(base) / "favorites.json"
        if favorites.is_file():
            shutil.copy2(favorites, profile.folder / "favorites.json")
        for name in ("saves", "states"):
            source = Path(base) / "emulators" / name
            if source.is_dir():
                shutil.copytree(source, profile.folder / name)
    profile_roms_dir(profile)
    profile.save()
    return profile


def configure_profile(profile, name, style, badge, password, remove, other_names):
    display = name.strip()
    if not 1 <= len(display) <= 24 or display.casefold() in other_names:
        raise ValueError("Choose a unique name with 1-24 characters.")
    data = {**(profile.data if profile else {}), "name": display, "style": style, "badge": badge}
    if password:
        salt = secrets.token_bytes(16)
        data.update(salt=salt.hex(), digest=password_digest(password, salt))
    elif remove:
        data.pop("salt", None)
        data.pop("digest", None)
    return data


def profile_screen(screen, base, active=None, games=(), roms_dir=None, backdrop=None, can_delete=None):
    """Run the profile interface on RetroStation's existing Pygame surface."""
    profiles = list(load_profiles(Path(base) / "profiles"))
    mode = "edit" if active else "pick"
    target = active
    data = active.data if active else {}
    name, style, badge = data.get("name", ""), data.get("style", "Mint"), data.get("badge", "Player")
    password, message = "", ""
    remove = False
    focus = offset = 0
    game_page = 0
    local_games = False
    selected_game = None
    online = None
    online_page = 0
    ra_user, ra_key = data.get("ra_username", ""), data.get("ra_key", "")
    installed = sorted(
        {(game["title"], Path(game["rom"]).relative_to(roms_dir).as_posix(), game.get("system", "Unknown console"))
         for game in games},
        key=lambda entry: (entry[0].casefold(), entry[1]),
    )
    width, height = screen.get_size()
    zoom = min(1, width / 660, height / 585)
    box_width = round(590 * zoom)
    x = (width - box_width) // 2
    y = max(12, (height - round(530 * zoom)) // 2)
    heading = arcade_font(max(20, round(33 * zoom)))
    font = pygame.font.SysFont("arial", max(14, round(21 * zoom)))
    small = pygame.font.SysFont("arial", max(12, round(16 * zoom)))
    clock = pygame.time.Clock()

    def cycle(options, value):
        return options[(options.index(value) + 1) % len(options)]

    editor = TextEdit()
    feedback = ButtonFeedback()
    slide = ScreenSlide()
    if backdrop:
        slide.seed(screen, "menu")
    panel = pygame.Surface((box_width + 24, round(555 * zoom)), pygame.SRCALPHA)
    pygame.draw.rect(panel, (25, 16, 43, 208), panel.get_rect(), border_radius=14)
    old_repeat = pygame.key.get_repeat()
    pygame.key.set_repeat(350, 45)
    pygame.key.start_text_input()
    try:
        while True:
            if active:
                collect_points(active)
            feedback.begin()
            banner = None
            if backdrop:
                backdrop(pygame.time.get_ticks())
            else:
                draw_cabinet(screen, pygame.time.get_ticks())
            screen.blit(panel, (x - 12, y - 10))
            accent = STYLES[style]
            title = {"pick": "Who's playing?", "create": "Create profile", "login": "Sign in",
                     "edit": "Your profile", "achievements": "Achievements", "local": "Local achievements", "games": "Game achievements",
                     "ra": "Link RetroAchievements", "signout": "Sign out",
                     "delete_pick": "Choose profile to delete", "delete_confirm": "Delete profile"}[mode]
            if mode == "games" and selected_game:
                title = f"{selected_game[2]} | {selected_game[0]}"
            marquee(screen, heading, title, accent, pygame.Rect(x, y, box_width, round(43 * zoom)))
            tabs = []
            if active:
                current_tab = ("achievements" if mode in ("local", "games")
                               else "signout" if mode == "delete_confirm" else mode)
                for i, (tab, label) in enumerate(PROFILE_TABS):
                    tab_width = box_width // len(PROFILE_TABS)
                    rect = pygame.Rect(x + i * tab_width, y + round(45 * zoom),
                                       tab_width - 4, round(29 * zoom))
                    hover, pressed = feedback.state(("tab", tab), rect)
                    cabinet_button(screen, rect, accent, hover=hover, pressed=pressed, selected=tab == current_tab)
                    marquee(screen, small, label, accent if tab == current_tab else (215, 225, 242),
                            rect.inflate(-16, 0))
                    tabs.append((rect, tab))

            if mode == "pick":
                shown = profiles[offset:offset + 6]
                rows = [(f"{p.data['name']}  |  {p.data.get('badge', 'Player')}  |  {p.total_score} pts", p) for p in shown]
                if len(profiles) > 6:
                    rows.append((f"More profiles  ({offset + 1}-{offset + len(shown)} of {len(profiles)})", "more"))
                rows.append(("Create profile", "create"))
                if profiles:
                    rows.append(("Delete a profile", "delete_pick"))
            elif mode == "delete_pick":
                shown = profiles[offset:offset + 6]
                rows = [(p.data["name"], ("delete_target", p)) for p in shown]
                if len(profiles) > 6:
                    rows.append((f"More profiles ({offset + 1}-{offset + len(shown)} of {len(profiles)})", "more"))
                rows.append(("Back to profile picker", "back"))
            elif mode == "delete_confirm":
                rows = [(f"Delete {target.data['name']} and all their local data?", None),
                        ("ROMs, saves, favorites and local progress will be permanently removed.", None)]
                if target.data.get("digest"):
                    rows.append(("Profile password: " + "*" * min(len(password), 24), "password"))
                rows.extend([("Cancel", "cancel_delete"), ("Permanently delete profile", "confirm_delete")])
            elif mode == "login":
                rows = [(f"Password for {target.data['name']}: " + "*" * min(len(password), 24), "password"),
                        ("Sign in", "save"), ("Back", "back")]
            elif mode == "signout":
                rows = [(f"Signed in as {active.data['name']}", None),
                        ("Sign out and choose a profile", "confirm_signout"),
                        ("Delete this profile", "delete_current"),
                        ("Keep playing", "cancel_signout")]
            elif mode == "achievements":
                rows = [(f"Local achievements | {active.score} points", "local_section"),
                        (f"Game achievements | {active.online_score} synced points", "game_section"),
                        ("Back to main menu", "back")]
            elif mode == "local":
                rows = [(f"{label} | {points} pts{' | Unlocked' if unlocked else ''}", None)
                        for label, points, unlocked in active.milestones()]
                rows.extend([("Local goals by game", "local_games"), ("Back to achievements", "achievement_home")])
            elif mode == "ra":
                rows = [(f"RetroAchievements username: {ra_user}", "ra_user"),
                        ("Web API key: " + "*" * min(len(ra_key), 24), "ra_key"),
                        ("Save connection", "ra_save"), ("Disconnect", "ra_disconnect"),
                        ("Use the same account in RetroArch > Settings > Achievements.", None),
                        ("Back to main menu", "back")]
            elif mode == "games" and selected_game:
                title, key, console = selected_game
                if local_games:
                    status, achievements = "Play sessions and time-based goals", []
                elif online is None:
                    status, achievements = "Link your account in the RetroAchievements tab.", []
                elif not online.done():
                    status, achievements = "Loading game achievements...", []
                else:
                    status, achievements = online.result()
                earned = sum(bool(a.get("DateEarned") or a.get("DateEarnedHardcore")) for a in achievements)
                banner = ("Local goals" if local_games else "RetroAchievements", f"{earned} of {len(achievements)} earned" if achievements else status)
                rows = []
                goals = []
                for achievement in achievements:
                    unlocked = achievement.get("DateEarned") or achievement.get("DateEarnedHardcore")
                    label = f"{'Earned' if unlocked else 'Locked'}  {achievement['Title']} | {achievement['Points']} pts"
                    goals.append((label, ("achievement", achievement.get("Description", ""))))
                if local_games:
                    goals.extend(
                        (f"{label} | {points} pts | {'Unlocked' if unlocked else description}", None)
                        for label, description, points, unlocked in active.game_goals(key)
                    )
                online_pages = max(1, (len(goals) + 4) // 5)
                online_page = min(online_page, online_pages - 1)
                rows.extend(goals[online_page * 5:online_page * 5 + 5])
                if online_pages > 1:
                    rows.append((f"Next page | {online_page + 1} of {online_pages}", "online_next"))
                if not local_games:
                    rows.append(("Refresh RetroAchievements", "online_refresh"))
                rows.append(("Back to games", "game_list"))
            elif mode == "games":
                rows = [(f"{console} | {title}", ("game", title, key, console))
                        for title, key, console in installed[game_page * 5:game_page * 5 + 5]]
                pages = (len(installed) + 4) // 5
                if pages > 1:
                    rows.append((f"Next page | {game_page + 1} of {pages}", "game_next"))
                if not installed:
                    rows.append(("No games installed yet", None))
                rows.append(("Back to achievements", "achievement_home"))
            else:
                rows = [(f"Display name: {name}", "name"), (f"Accent color: {style}  >", "style"),
                        (f"Profile badge: {badge}  >", "badge"),
                        (("New password" if active else "Optional password") + ": " + "*" * min(len(password), 24), "password")]
                if active and active.data.get("digest"):
                    rows.append((f"Remove current password: {'Yes' if remove else 'No'}   >", "remove"))
                rows.append(("Save profile", "save"))
                rows.append(("Back", "back"))

            if banner:
                banner_rect = pygame.Rect(x, y + round(82 * zoom), box_width, round(47 * zoom))
                pygame.draw.rect(screen, (20, 43, 56), banner_rect, border_radius=7)
                pygame.draw.rect(screen, (67, 129, 142), banner_rect, 1, border_radius=7)
                for line, color, dy in ((banner[0], accent, 4), (banner[1], (215, 225, 242), 24)):
                    marquee(screen, small, line, color, pygame.Rect(x + 12, banner_rect.y + round(dy * zoom), box_width - 24, round(20 * zoom)))

            fields = {"name": (name, 24), "password": (password, 256),
                      "ra_user": (ra_user, 64), "ra_key": (ra_key, 128)}
            focus = min(focus, len(rows) - 1)
            rects = []
            nav_index = 0
            for i, (label, field_name) in enumerate(rows):
                if mode == "games" and field_name in ("online_next", "online_refresh", "game_list", "game_next", "achievement_home", "back"):
                    row_top = 351 + 38 * nav_index
                    nav_index += 1
                    row_height = 32
                elif mode == "local" and field_name == "achievement_home":
                    row_top, row_height = 420, 32
                elif mode == "games":
                    row_top = (138 if banner else 110) + 40 * i
                    row_height = 34
                else:
                    row_top = (88 if active else 57) + 42 * i
                    row_height = 36
                rect = pygame.Rect(x, y + round(row_top * zoom), box_width, round(row_height * zoom))
                rects.append(rect)
                hover, pressed = feedback.state((mode, i), rect) if field_name is not None else (False, False)
                cabinet_button(screen, rect, accent, hover=hover, pressed=pressed,
                               selected=i == focus, danger=field_name == "confirm_delete")
                if i == focus and isinstance(field_name, str) and field_name in fields:
                    draw_input(screen, rect, font, label, TEXT, accent, editor.selected)
                else:
                    marquee(screen, font, label, TEXT, rect.inflate(-20, 0))

            if active:
                screen.blit(small.render(f"{active.total_score} achievement points", True, accent),
                            (x, y + round(470 * zoom)))
            controls = "Left / Right: Tabs    Up / Down: Select    Enter: Confirm    Esc: Back" if active else "Tab / Up / Down: Select    Enter: Confirm    Esc: Back"
            marquee(screen, small, message or prompt(controls, controller_prompt("profile")), (215, 204, 183),
                    pygame.Rect(x, y + round(502 * zoom), box_width, round(26 * zoom)))
            feedback.finish()
            slide.draw(screen, (mode, selected_game))
            draw_notifications(screen)
            pygame.display.flip()

            for event in controller_events():
                if controller_event(event):
                    continue
                if event.type == pygame.MOUSEBUTTONDOWN and slide.moving():
                    continue
                action = None
                previous_focus = focus
                if event.type == pygame.QUIT:
                    raise SystemExit
                if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    for rect, tab in tabs:
                        if rect.collidepoint(event.pos):
                            action = ("tab", tab)
                            feedback.click(action)
                            break
                    for i, rect in enumerate(rects):
                        if rect.collidepoint(event.pos):
                            focus = i
                            action = rows[i][1]
                            if action is not None:
                                feedback.click((mode, i))
                            break
                elif event.type in (pygame.TEXTINPUT, pygame.KEYDOWN):
                    field = rows[focus][1]
                    if isinstance(field, str) and field in fields:
                        value = {"name": name, "password": password, "ra_user": ra_user, "ra_key": ra_key}[field]
                        updated = editor.handle(event, value, fields[field][1], field in ("password", "ra_key"))
                        if updated is not None:
                            if field == "name":
                                name = updated
                            elif field == "password":
                                password = updated
                            elif field == "ra_user":
                                ra_user = updated
                            else:
                                ra_key = updated
                            continue
                    if event.type == pygame.TEXTINPUT:
                        continue
                    if event.key == pygame.K_ESCAPE:
                        action = "back"
                    elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                        action = "save" if field == "password" and mode == "login" else field
                        if field in ("name", "password", "ra_user", "ra_key") and mode != "login":
                            focus = (focus + 1) % len(rows)
                    elif event.key in (pygame.K_TAB, pygame.K_UP, pygame.K_DOWN):
                        reverse = event.key == pygame.K_UP or (event.key == pygame.K_TAB and event.mod & pygame.KMOD_SHIFT)
                        focus = (focus + (-1 if reverse else 1)) % len(rows)
                    elif not active and event.key in (pygame.K_F6, pygame.K_F7):
                        focus = (focus + (1 if event.key == pygame.K_F7 else -1)) % len(rows)
                    elif active and event.key in (pygame.K_LEFT, pygame.K_RIGHT, pygame.K_F6, pygame.K_F7):
                        names = tuple(tab for tab, _ in PROFILE_TABS)
                        action = ("tab", names[(names.index(current_tab) + (1 if event.key in (pygame.K_RIGHT, pygame.K_F7) else -1)) % len(names)])
                elif event.type == pygame.JOYHATMOTION and event.value[1]:
                    focus = (focus - event.value[1]) % len(rows)
                elif event.type == pygame.JOYBUTTONDOWN and event.button in (0, 1):
                    action = rows[focus][1] if event.button == 0 else "back"

                if previous_focus != focus or action is not None:
                    editor.selected = False

                if isinstance(action, tuple) and action[0] == "tab":
                    mode, focus, message = action[1], 0, ""
                    break
                if action == "confirm_signout":
                    return SIGN_OUT
                if action == "delete_pick":
                    mode, focus, offset, message = "delete_pick", 0, 0, ""
                    break
                if action == "delete_current" or (isinstance(action, tuple) and action[0] == "delete_target"):
                    target = active if action == "delete_current" else action[1]
                    mode, focus, password, message = "delete_confirm", 2, "", ""
                    break
                if action == "cancel_delete" or (action == "back" and mode == "delete_confirm"):
                    mode, focus, password, message = ("signout" if active else "delete_pick"), 0, "", ""
                    break
                if action == "confirm_delete":
                    try:
                        if can_delete and not can_delete(target):
                            raise ValueError("Wait for this profile's Store operation to finish.")
                        delete_profile(base, target, password)
                    except (OSError, ValueError) as error:
                        message = str(error)
                        password = ""
                    else:
                        if active:
                            return PROFILE_DELETED
                        profiles = list(load_profiles(Path(base) / "profiles"))
                        mode, focus, offset, password = "pick", 0, 0, ""
                        message = "Profile deleted."
                    break
                if action == "cancel_signout" or (action == "back" and mode == "signout"):
                    mode, focus, message = "edit", 0, ""
                    break
                if isinstance(action, tuple) and action[0] == "game":
                    selected_game, focus, online_page, message = action[1:], 0, 0, ""
                    online = None if local_games else sync(active, Path(roms_dir) / selected_game[1])
                    break
                if isinstance(action, tuple) and action[0] == "achievement":
                    message = action[1]
                if action == "online_refresh":
                    online = sync(active, Path(roms_dir) / selected_game[1], refresh=True)
                    online_page, focus, message = 0, 0, ""
                    break
                if action == "online_next":
                    online_page, focus, message = (online_page + 1) % online_pages, 0, ""
                    break
                if action in ("ra_save", "ra_disconnect"):
                    if action == "ra_save" and not (ra_user.strip() and ra_key.strip()):
                        message = "Enter both your username and Web API key."
                    else:
                        if action == "ra_disconnect":
                            ra_user = ra_key = ""
                        active.data.update(ra_username=ra_user.strip(), ra_key=ra_key.strip())
                        active.save()
                        if selected_game:
                            online = sync(active, Path(roms_dir) / selected_game[1], refresh=True)
                            online_page = 0
                        message = "Connection saved." if ra_user else "Disconnected."
                    break
                if action in ("local_section", "game_section", "local_games", "achievement_home") or (action == "back" and mode == "local"):
                    local_games = action == "local_games"
                    mode = {"local_section": "local", "game_section": "games", "local_games": "games"}.get(action, "achievements")
                    game_page = 0
                    selected_game, focus, message = None, 0, ""
                    break
                if action == "game_next":
                    game_page, focus = (game_page + 1) % pages, 0
                    break
                if action == "game_list" or (action == "back" and mode == "games" and selected_game):
                    selected_game, focus = None, 0
                    break
                if action == "back":
                    if mode == "games":
                        mode, focus, message = ("local" if local_games else "achievements"), 0, ""
                        break
                    if active or mode == "pick":
                        return None
                    mode, focus, password, message = "pick", 0, "", ""
                    break
                if action == "more":
                    offset = 0 if offset + 6 >= len(profiles) else offset + 6
                    focus = 0
                    break
                if action == "create":
                    mode, focus, name, style, badge, password, message = "create", 0, "", "Mint", "Player", "", ""
                    break
                if isinstance(action, Profile):
                    if not action.data.get("digest"):
                        return action
                    target, mode, focus, password, message = action, "login", 0, "", ""
                    break
                if action == "style":
                    style = cycle(tuple(STYLES), style)
                elif action == "badge":
                    badge = cycle(BADGES, badge)
                elif action == "remove":
                    remove = not remove
                elif action == "save":
                    try:
                        if mode == "login":
                            digest = password_digest(password, bytes.fromhex(target.data["salt"]))
                            if hmac.compare_digest(digest, target.data["digest"]):
                                return target
                            password, focus, message = "", 0, "Incorrect password."
                        else:
                            names = {p.data["name"].casefold() for p in profiles if not active or p.folder != active.folder}
                            updated = configure_profile(active, name, style, badge, password, remove, names)
                            if active:
                                active.data = updated
                                active.save()
                                return active
                            return create_profile(base, updated)
                    except (OSError, ValueError) as error:
                        message = str(error)
            clock.tick(60)
    finally:
        pygame.key.stop_text_input()
        pygame.key.set_repeat(*old_repeat)
