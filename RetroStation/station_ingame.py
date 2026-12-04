"""Windows controller pause menu and graceful emulator handoff."""

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import os
import subprocess
from time import monotonic, sleep

START, A, B = 0x10, 0x1000, 0x2000
UP, DOWN = 1, 2
MENU_BUTTONS = {
    "Start": START, "A": A, "B": B, "X": 0x4000, "Y": 0x8000,
    "LB": 0x100, "RB": 0x200, "LS": 0x40, "RS": 0x80, "Back": 0x20,
}
DEFAULT_MENU_BINDING = ("Start", "A")
CHORD = START | A


class Gamepad(ctypes.Structure):
    _fields_ = [("buttons", wintypes.WORD), ("left_trigger", ctypes.c_ubyte),
                ("right_trigger", ctypes.c_ubyte), ("lx", ctypes.c_short), ("ly", ctypes.c_short),
                ("rx", ctypes.c_short), ("ry", ctypes.c_short)]


class XInputState(ctypes.Structure):
    _fields_ = [("packet", ctypes.c_uint32), ("pad", Gamepad)]


def xinput_reader():
    for name in ("xinput1_4", "xinput1_3", "xinput9_1_0"):
        try:
            read = ctypes.WinDLL(name).XInputGetState
        except (OSError, AttributeError):
            continue
        read.argtypes = (wintypes.DWORD, ctypes.POINTER(XInputState))
        read.restype = wintypes.DWORD
        return read
    return None


def read_buttons(read, player):
    state = XInputState()
    if read(player, ctypes.byref(state)) != 0:
        return 0
    buttons = int(state.pad.buttons)
    if state.pad.ly > 18000:
        buttons |= UP
    elif state.pad.ly < -18000:
        buttons |= DOWN
    return buttons


class HoldChord:
    def __init__(self, mask=CHORD):
        self.mask = mask
        self.started = {}

    def update(self, buttons, now):
        for player, pressed in enumerate(buttons):
            if pressed & self.mask != self.mask:
                self.started.pop(player, None)
            elif now - self.started.setdefault(player, now) >= .55:
                self.started[player] = float("inf")
                return player
        return None


def emulator_window(pid):
    user32 = ctypes.windll.user32
    windows = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    @callback_type
    def collect(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            windows.append(hwnd)
        return True

    user32.EnumWindows(collect, 0)
    return windows[0] if windows else None


def focus_window(hwnd):
    if not hwnd or os.name != "nt":
        return
    user32 = ctypes.windll.user32
    handle = wintypes.HWND(hwnd)
    if user32.IsIconic(handle):
        user32.ShowWindow(handle, 9)
    user32.SetForegroundWindow(handle)


def foreground_owner():
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = wintypes.HWND
    hwnd = user32.GetForegroundWindow()
    pid = wintypes.DWORD()
    if hwnd:
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return pid.value


def request_close(pid, hwnd=None):
    hwnd = hwnd or emulator_window(pid)
    if not hwnd:
        return False
    user32 = ctypes.windll.user32
    handle = wintypes.HWND(hwnd)
    if user32.IsIconic(handle):
        user32.ShowWindowAsync(handle, 4)  # SW_SHOWNOACTIVATE, before a normal window close
    return bool(user32.PostMessageW(handle, 0x10, 0, 0))


@contextmanager
def suspended_game(pid):
    """Freeze this child process only, and resume before sending WM_CLOSE."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    nt = ctypes.WinDLL("ntdll")
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    suspend, resume = nt.NtSuspendProcess, nt.NtResumeProcess
    for operation in (suspend, resume):
        operation.argtypes = (wintypes.HANDLE,)
        operation.restype = ctypes.c_long
    handle = kernel.OpenProcess(0x0800, False, pid)  # PROCESS_SUSPEND_RESUME
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if suspend(handle) != 0:
            raise OSError("Windows could not suspend RetroArch.")
        try:
            yield
        finally:
            status = resume(handle)
            if status != 0:
                raise OSError("Windows could not resume RetroArch.")
    finally:
        kernel.CloseHandle(handle)


def choose_action(process, read, player, hwnd, mask, draw_menu, report_error):
    import pygame

    actions = ("resume", "quit", "exit")
    selected = 0
    # Discard pygame input left over from the emulator session.
    pygame.event.clear((pygame.KEYDOWN, pygame.MOUSEBUTTONDOWN))
    draw_menu(selected)
    if hwnd:
        ctypes.windll.user32.ShowWindow(wintypes.HWND(hwnd), 6)
    focus_window(pygame.display.get_wm_info().get("window"))
    previous = read_buttons(read, player)
    confirm_ready = not (previous & mask)
    clock = pygame.time.Clock()
    cursor_visible = pygame.mouse.get_visible()
    try:
        with suspended_game(process.pid):
            while process.poll() is None:
                rows = draw_menu(selected)
                try:
                    inputs = pygame.event.get()
                except SystemError:
                    inputs = ()
                for event in inputs:
                    if event.type == pygame.QUIT:
                        return "exit"
                    if event.type == pygame.KEYDOWN:
                        if event.key == pygame.K_ESCAPE:
                            return "resume"
                        if event.key in (pygame.K_RETURN, pygame.K_SPACE):
                            return actions[selected]
                        if event.key in (pygame.K_UP, pygame.K_DOWN):
                            selected = (selected + (1 if event.key == pygame.K_DOWN else -1)) % len(actions)
                    if event.type == pygame.MOUSEMOTION:
                        pygame.mouse.set_visible(True)
                    if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                        for index, row in enumerate(rows):
                            if row.collidepoint(event.pos):
                                return actions[index]
                pressed = read_buttons(read, player)
                edge = pressed & ~previous
                previous = pressed
                if not pressed & mask:
                    confirm_ready = True
                if confirm_ready:
                    if edge & B:
                        return "resume"
                    if edge & A:
                        return actions[selected]
                    if edge & UP:
                        selected = (selected - 1) % len(actions)
                    elif edge & DOWN:
                        selected = (selected + 1) % len(actions)
                clock.tick(30)
    except OSError as error:
        report_error(str(error))
    finally:
        pygame.mouse.set_visible(cursor_visible)
    return "resume"


def run_retroarch(command, cwd, pump, binding=DEFAULT_MENU_BINDING, *, draw_menu, report_error, log=None):
    process = subprocess.Popen(command, cwd=cwd, stdout=log,
                               stderr=subprocess.STDOUT if log is not None else None)
    windows = os.name == "nt"
    read = xinput_reader() if windows else None
    mask = MENU_BUTTONS[binding[0]] | MENU_BUTTONS[binding[1]]
    chord = HoldChord(mask)
    requested_exit = False
    closing_at = None
    handed_off = False
    if windows:
        ctypes.windll.user32.AllowSetForegroundWindow(process.pid)
    while (code := process.poll()) is None:
        pump()
        now = monotonic()
        if closing_at is not None and now - closing_at >= 5:
            closing_at = None
            report_error("RetroArch is still closing. You can reopen the menu and try again.")
            if windows and foreground_owner() == os.getpid():
                focus_window(emulator_window(process.pid))
        player = None
        if windows:
            owner = foreground_owner()
            if not handed_off:
                if owner == process.pid:
                    handed_off = True
                elif owner == os.getpid() and (hwnd := emulator_window(process.pid)):
                    focus_window(hwnd)
            if read and owner == process.pid and closing_at is None:
                player = chord.update([read_buttons(read, i) for i in range(4)], now)
            else:
                chord.started.clear()
        if player is not None:
            hwnd = emulator_window(process.pid)
            action = choose_action(process, read, player, hwnd, mask, draw_menu, report_error)
            if action != "resume" and request_close(process.pid, hwnd):
                requested_exit = action == "exit"
                closing_at = monotonic()
            elif process.poll() is None:
                if action != "resume":
                    report_error("RetroArch did not accept the close request.")
                focus_window(hwnd or emulator_window(process.pid))
        sleep(.025)
    return code, requested_exit
