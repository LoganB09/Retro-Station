"""Normalize controller input for RetroStation's Pygame menus."""

import pygame
try:
    from pygame._sdl2 import controller as sdl_controller
except ImportError:
    sdl_controller = None

_devices = {}
_active_name = ""
_pointer = False
_controller_mode = False
_warp = None
_stick_direction = (0, 0)
_repeat_at = 0
_input_generation = 0
_axes = [0.0, 0.0, 0.0, 0.0]
_triggers = set()
_guide = False
_keyboard = False
_key_index = 0
_upper = False
_clock = None
_font = None
_KEYS = tuple("1234567890abcdefghijklmnopqrstuvwxyz-_.@!#$%&*+?") + (
    "Space", "Shift", "Delete", "Done",
)


def add_device(joystick):
    mapped = None
    if sdl_controller:
        try:
            if not sdl_controller.get_init():
                sdl_controller.init()
            mapped = sdl_controller.Controller.from_joystick(joystick)
        except (pygame.error, ValueError):
            pass
    name = joystick.get_name() or "Unknown controller"
    _devices[joystick.get_instance_id()] = (name, mapped)
    return name


def remove_device(instance):
    global _active_name, _guide, _keyboard, _stick_direction
    _devices.pop(instance, None)
    if _active_name not in {name for name, _ in _devices.values()}:
        _active_name = ""
        _axes[:] = [0, 0, 0, 0]
        _triggers.clear()
        _stick_direction = (0, 0)
    if not _devices:
        _guide = _keyboard = False
        set_input_mode(False)


def labels():
    name = (_active_name or next((name for name, _ in _devices.values()), "")).lower()
    if any(word in name for word in ("playstation", "dualshock", "dualsense", "wireless controller")) and "xbox" not in name:
        return ("Cross", "Circle", "Square", "Triangle", "L1", "R1", "Options", "Share", "L3", "R3")
    if any(word in name for word in ("nintendo", "joy-con", "switch")):
        return ("B", "A", "Y", "X", "L", "R", "+", "-", "Left stick click", "Right stick click")
    if any(word in name for word in ("xbox", "xinput")):
        return ("A", "B", "X", "Y", "LB", "RB", "Menu", "View", "LS", "RS")
    return ("South / Btn 1", "East / Btn 2", "West / Btn 3", "North / Btn 4",
            "Left bumper", "Right bumper", "Start", "Back", "Left stick click", "Right stick click")


def set_input_mode(controller):
    global _controller_mode, _pointer
    if not controller:
        _pointer = False
    if _controller_mode != controller:
        _controller_mode = controller
        pygame.mouse.set_visible(not controller)


def prompt(desktop, controller):
    return controller if _controller_mode else desktop


def controller_prompt(context):
    select, back, tab, favorite, previous, following, guide, _, _, _ = labels()
    switch = f"{previous} / {following}"
    names = {
        "home": f"D-pad / Left stick / {switch}: Browse | Right stick: Pointer | {select}: Open",
        "games": f"D-pad / Left stick: Game | {switch}: Console | {select}: Options | {favorite}: Favorites",
        "profile": f"{switch}: Profile tabs | D-pad / Left stick: Select | {select}: Confirm",
        "store": f"{switch}: Console | Triggers: Page | {select}: Preview",
        "settings": f"{switch}: Settings tabs | Right stick: Pointer | {select}: Select",
        "files": f"{previous}: Parent folder | {following}: My ROMs | Right stick: Pointer | {select}: Open",
    }
    return f"{names[context]} | {back}: Back | {guide}: Controls"


def key(code):
    return pygame.event.Event(pygame.KEYDOWN, key=code, mod=0, unicode="")


def hat(x, y):
    return pygame.event.Event(pygame.JOYHATMOTION, value=(x, y), hat=0)


def navigation(x, y):
    global _pointer, _key_index
    if _guide:
        return None
    if _keyboard:
        _key_index = (_key_index + x - 10 * y) % len(_KEYS)
        return None
    _pointer = False
    return hat(x, y)


def button(role):
    global _guide, _keyboard, _upper, _pointer
    if role == "start":
        if _keyboard:
            _keyboard = False
        else:
            _guide = not _guide
        return None
    if _guide:
        if role == "east":
            _guide = False
        return None
    if role == "keyboard":
        _keyboard = not _keyboard
        return None
    if _keyboard:
        if role == "east":
            return key(pygame.K_BACKSPACE)
        if role != "south":
            return None
        selected = _KEYS[_key_index]
        if selected == "Shift":
            _upper = not _upper
            return None
        if selected == "Delete":
            return key(pygame.K_BACKSPACE)
        if selected == "Done":
            _keyboard = False
            return key(pygame.K_RETURN)
        text = " " if selected == "Space" else selected.upper() if _upper else selected
        return pygame.event.Event(pygame.TEXTINPUT, text=text)
    if role == "south" and _pointer:
        return pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=pygame.mouse.get_pos())
    if role in ("south", "east", "north"):
        return pygame.event.Event(pygame.JOYBUTTONDOWN, button={"south": 0, "east": 1, "north": 3}[role])
    keys = {"west": pygame.K_TAB, "lb": pygame.K_F6, "rb": pygame.K_F7, "lt": pygame.K_PAGEUP, "rt": pygame.K_PAGEDOWN,
            "back": pygame.K_ESCAPE, "rs": pygame.K_RETURN}
    return key(keys[role]) if role in keys else None


def reset_gameplay_input():
    global _input_generation, _pointer, _warp, _stick_direction
    _input_generation += 1
    _axes[:] = [0, 0, 0, 0]
    _triggers.clear()
    _pointer = False
    _warp = None
    _stick_direction = (0, 0)
    close_overlays()


def events():
    global _active_name, _pointer, _clock, _warp, _stick_direction, _repeat_at
    try:
        queued = pygame.event.get()
    except SystemError:
        try:
            pygame.event.clear(pump=False)
        except (SystemError, pygame.error):
            pass
        queued = ()

    now = pygame.time.get_ticks()
    elapsed = min(40, now - _clock) if _clock is not None else 0
    _clock = now
    generation = _input_generation
    focused = pygame.key.get_focused()
    if not focused:
        _axes[:] = [0, 0, 0, 0]
        _stick_direction = (0, 0)

    for event in queued:
        if generation != _input_generation:
            return
        kind = event.type
        if not focused and kind in (pygame.CONTROLLERBUTTONDOWN, pygame.CONTROLLERAXISMOTION,
                                    pygame.JOYBUTTONDOWN, pygame.JOYAXISMOTION, pygame.JOYHATMOTION):
            continue
        name, mapped = _devices.get(getattr(event, "instance_id", None), ("", None))
        if kind == pygame.CONTROLLERBUTTONDOWN:
            _active_name = name
            set_input_mode(True)
            directions = {11: (0, 1), 12: (0, -1), 13: (-1, 0), 14: (1, 0)}
            roles = ("south", "east", "west", "north", "back", "start", "start",
                     "keyboard", "rs", "lb", "rb")
            if event.button in directions:
                event = navigation(*directions[event.button])
            else:
                event = button(roles[event.button]) if 0 <= event.button < len(roles) else None
        elif kind in (pygame.CONTROLLERAXISMOTION, pygame.JOYAXISMOTION):
            if kind == pygame.CONTROLLERAXISMOTION and event.axis in (4, 5):
                trigger = (event.instance_id, event.axis)
                if event.value >= 18000 and trigger not in _triggers:
                    _triggers.add(trigger)
                    _active_name = name
                    set_input_mode(True)
                    action = button("lt" if event.axis == 4 else "rt")
                    if action is not None:
                        yield action
                elif event.value < 12000:
                    _triggers.discard(trigger)
            if (kind == pygame.CONTROLLERAXISMOTION and event.axis in (0, 1, 2, 3)) or (
                kind == pygame.JOYAXISMOTION and not mapped and event.axis in (0, 1)
            ):
                value = event.value / 32768 if kind == pygame.CONTROLLERAXISMOTION else event.value
                axis = event.axis
                _axes[axis] = value if abs(value) >= .22 else 0
                if _axes[axis]:
                    _active_name = name
                    set_input_mode(True)
                    if axis >= 2:
                        _pointer = True
            continue
        elif kind in (pygame.JOYHATMOTION, pygame.JOYBUTTONDOWN):
            if mapped:
                continue
            _active_name = name
            if kind != pygame.JOYHATMOTION or any(event.value):
                set_input_mode(True)
            if kind == pygame.JOYHATMOTION:
                event = navigation(*event.value) if any(event.value) else None
            else:
                roles = ("south", "east", "west", "north", "lb", "rb", "back", "start", "keyboard", "rs")
                event = button(roles[event.button]) if 0 <= event.button < len(roles) else None
        elif kind in (pygame.MOUSEMOTION, pygame.MOUSEBUTTONDOWN, pygame.MOUSEWHEEL, pygame.KEYDOWN):
            if kind == pygame.MOUSEMOTION and event.pos == _warp:
                _warp = None
                continue
            _warp = None
            set_input_mode(False)
            _axes[:] = [0, 0, 0, 0]
            if _guide or _keyboard:
                close_overlays()
        if event is not None:
            yield event

    if generation != _input_generation:
        return
    dx, dy = _axes[2:]
    if _controller_mode and (dx or dy) and not (_guide or _keyboard):
        _pointer = True
        x, y = pygame.mouse.get_pos()
        screen = pygame.display.get_surface()
        if screen:
            width, height = screen.get_size()
            target = (min(width - 1, max(0, round(x + dx * elapsed))),
                      min(height - 1, max(0, round(y + dy * elapsed))))
            if target != (x, y):
                _warp = target
                pygame.mouse.set_pos(target)

    x, y = _axes[:2]
    direction = (0, 0)
    if max(abs(x), abs(y)) >= .55:
        direction = ((1 if x > 0 else -1), 0) if abs(x) > abs(y) else (0, (-1 if y > 0 else 1))
    if direction != (0, 0) and (direction != _stick_direction or now >= _repeat_at):
        _repeat_at = now + (320 if direction != _stick_direction else 110)
        action = navigation(*direction)
        if action is not None:
            yield action
    _stick_direction = direction


def close_overlays():
    global _guide, _keyboard
    _guide = _keyboard = False


def draw_controls(screen, marquee, color):
    global _font
    if not _controller_mode or not _devices:
        return
    if _font is None:
        _font = pygame.font.SysFont("arial", 16)
    width, height = screen.get_size()
    name = _active_name or next(iter(_devices.values()))[0]
    confirm, back, tab, favorite, prev, following, start, escape, typing, enter = labels()
    if _guide:
        rect = pygame.Rect(20, max(12, height // 2 - 100), width - 40, 200)
        pygame.draw.rect(screen, (17, 11, 32), rect, border_radius=9)
        lines = (name,
                 f"D-pad / Left stick: Navigate | Right stick: Pointer | {confirm}: Select / Click | {back}: Back",
                 f"{tab}: Tab | {favorite}: Favorites in Play Games | {prev} / {following}: Tabs | Triggers: Store pages",
                 f"{typing}: On-screen keyboard | {enter}: Enter | {escape}: Escape",
                 f"{start}: Close this guide")
        for i, line in enumerate(lines):
            marquee(screen, _font, line, color, pygame.Rect(32, rect.y + 10 + 34 * i, width - 64, 28), center=True)
    elif _keyboard:
        size = min(62, (width - 40) // 10)
        top = max(10, height - 245)
        left = (width - size * 10) // 2
        pygame.draw.rect(screen, (17, 11, 32), (left - 6, top - 6, size * 10 + 12, 210), border_radius=7)
        for i, letter in enumerate(_KEYS):
            rect = pygame.Rect(left + i % 10 * size, top + i // 10 * 30, size - 2, 28)
            if i == _key_index:
                pygame.draw.rect(screen, (78, 50, 111), rect, border_radius=4)
            marquee(screen, _font, letter.upper() if _upper and len(letter) == 1 else letter, color, rect, center=True)
    if _pointer and not (_guide or _keyboard):
        x, y = pygame.mouse.get_pos()
        pygame.draw.circle(screen, (17, 11, 32), (x, y), 11)
        pygame.draw.circle(screen, color, (x, y), 8, 2)
        pygame.draw.line(screen, color, (x - 11, y), (x + 11, y))
        pygame.draw.line(screen, color, (x, y - 11), (x, y + 11))
