"""Windows global hotkey and Unicode text injection helpers."""
import ctypes
from ctypes import wintypes
import sys
import threading
import time

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
PM_NOREMOVE = 0x0000
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
INPUT_KEYBOARD = 1

_MODIFIERS = {
    'CTRL': (MOD_CONTROL, 'Ctrl'),
    'CONTROL': (MOD_CONTROL, 'Ctrl'),
    'ALT': (MOD_ALT, 'Alt'),
    'SHIFT': (MOD_SHIFT, 'Shift'),
    'WIN': (MOD_WIN, 'Win'),
    'WINDOWS': (MOD_WIN, 'Win'),
}
_SPECIAL_KEYS = {
    'SPACE': (0x20, 'Space'),
    'ENTER': (0x0D, 'Enter'),
    'RETURN': (0x0D, 'Enter'),
    'TAB': (0x09, 'Tab'),
    'ESC': (0x1B, 'Escape'),
    'ESCAPE': (0x1B, 'Escape'),
    'BACKSPACE': (0x08, 'Backspace'),
    'DELETE': (0x2E, 'Delete'),
    'DEL': (0x2E, 'Delete'),
    'INSERT': (0x2D, 'Insert'),
    'INS': (0x2D, 'Insert'),
    'HOME': (0x24, 'Home'),
    'END': (0x23, 'End'),
    'PAGEUP': (0x21, 'PageUp'),
    'PRIOR': (0x21, 'PageUp'),
    'PAGEDOWN': (0x22, 'PageDown'),
    'NEXT': (0x22, 'PageDown'),
    'LEFT': (0x25, 'Left'),
    'UP': (0x26, 'Up'),
    'RIGHT': (0x27, 'Right'),
    'DOWN': (0x28, 'Down'),
    ',': (0xBC, ','),
    '.': (0xBE, '.'),
    'PERIOD': (0xBE, '.'),
    '/': (0xBF, '/'),
    'SLASH': (0xBF, '/'),
    ';': (0xBA, ';'),
    'SEMICOLON': (0xBA, ';'),
    '\'': (0xDE, '\''),
    'APOSTROPHE': (0xDE, '\''),
    '[': (0xDB, '['),
    'BRACKETLEFT': (0xDB, '['),
    '\\': (0xDC, '\\'),
    'BACKSLASH': (0xDC, '\\'),
    ']': (0xDD, ']'),
    'BRACKETRIGHT': (0xDD, ']'),
    '-': (0xBD, '-'),
    'MINUS': (0xBD, '-'),
    '=': (0xBB, '='),
    'EQUAL': (0xBB, '='),
    '`': (0xC0, '`'),
    'GRAVE': (0xC0, '`'),
}


class HotkeyError(ValueError):
    pass


class InjectionError(RuntimeError):
    pass


def parse_hotkey(spec):
    """Return Windows modifiers, virtual-key code and a canonical label."""
    parts = [part.strip() for part in str(spec).split('+')]
    if not parts or any(not part for part in parts):
        raise HotkeyError('快捷键格式示例：Ctrl+Alt+Space')
    key_name = parts[-1].upper()
    if key_name in _MODIFIERS:
        raise HotkeyError('快捷键还需要一个按键，例如 Ctrl+Alt+Space')
    modifiers = ordered = 0
    for part in parts[:-1]:
        item = _MODIFIERS.get(part.upper())
        if item is None:
            raise HotkeyError('不支持的修饰键：' + part)
        bit, label = item
        if ordered & bit:
            raise HotkeyError('修饰键重复：' + label)
        ordered |= bit
        modifiers |= bit
    if len(key_name) == 1 and ('A' <= key_name <= 'Z' or '0' <= key_name <= '9'):
        vk, key_label = ord(key_name), key_name
    elif key_name.startswith('F') and key_name[1:].isdigit() and 1 <= int(key_name[1:]) <= 24:
        number = int(key_name[1:])
        if number == 12:
            raise HotkeyError('F12 为 Windows 调试保留键，请换一个快捷键')
        vk, key_label = 0x70 + number - 1, 'F%d' % number
    elif key_name in _SPECIAL_KEYS:
        vk, key_label = _SPECIAL_KEYS[key_name]
    else:
        raise HotkeyError('不支持的按键：' + parts[-1])
    if not modifiers and not key_label.startswith('F'):
        raise HotkeyError('普通按键至少需要一个 Ctrl、Alt、Shift 或 Win 修饰键')
    order = (('Ctrl', MOD_CONTROL), ('Alt', MOD_ALT), ('Shift', MOD_SHIFT), ('Win', MOD_WIN))
    canonical_mods = [label for label, bit in order if modifiers & bit]
    return modifiers, vk, '+'.join(canonical_mods + [key_label])


if sys.platform == 'win32':
    class POINT(ctypes.Structure):
        _fields_ = [('x', wintypes.LONG), ('y', wintypes.LONG)]

    class MSG(ctypes.Structure):
        _fields_ = [
            ('hwnd', wintypes.HWND),
            ('message', wintypes.UINT),
            ('wParam', wintypes.WPARAM),
            ('lParam', wintypes.LPARAM),
            ('time', wintypes.DWORD),
            ('pt', POINT),
            ('lPrivate', wintypes.DWORD),
        ]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ('dx', wintypes.LONG),
            ('dy', wintypes.LONG),
            ('mouseData', wintypes.DWORD),
            ('dwFlags', wintypes.DWORD),
            ('time', wintypes.DWORD),
            ('dwExtraInfo', ctypes.c_void_p),
        ]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ('wVk', wintypes.WORD),
            ('wScan', wintypes.WORD),
            ('dwFlags', wintypes.DWORD),
            ('time', wintypes.DWORD),
            ('dwExtraInfo', ctypes.c_void_p),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [('uMsg', wintypes.DWORD), ('wParamL', wintypes.WORD), ('wParamH', wintypes.WORD)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [('mi', MOUSEINPUT), ('ki', KEYBDINPUT), ('hi', HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [('type', wintypes.DWORD), ('u', _INPUTUNION)]


def _win_dlls():
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    user32.RegisterHotKey.restype = wintypes.BOOL
    user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wintypes.BOOL
    user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = wintypes.BOOL
    user32.PeekMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
    user32.PeekMessageW.restype = wintypes.BOOL
    user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostThreadMessageW.restype = wintypes.BOOL
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    return user32, kernel32


class GlobalHotkey:
    """Register one system-wide hotkey without installing a keyboard hook."""

    def __init__(self, callback):
        self.callback = callback
        self.spec = ''
        self.thread = None
        self.thread_id = 0
        self._ready = threading.Event()
        self._error = None
        self._lock = threading.Lock()

    def bind(self, spec):
        if sys.platform != 'win32':
            raise HotkeyError('全局快捷键仅支持 Windows')
        modifiers, vk, canonical = parse_hotkey(spec)
        self.close()
        with self._lock:
            self._ready.clear()
            self._error = None
            self.thread = threading.Thread(target=self._run, args=(modifiers | MOD_NOREPEAT, vk),
                                           name='dictation-hotkey', daemon=True)
            self.thread.start()
        if not self._ready.wait(3):
            self.close()
            raise HotkeyError('注册快捷键超时，请重新选择')
        if self._error:
            self.close()
            raise HotkeyError(self._error)
        self.spec = canonical
        return canonical

    def _run(self, modifiers, vk):
        user32, kernel32 = _win_dlls()
        self.thread_id = int(kernel32.GetCurrentThreadId())
        msg = MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)
        ctypes.set_last_error(0)
        if not user32.RegisterHotKey(None, 1, modifiers, vk):
            code = ctypes.get_last_error()
            self._error = ('这个快捷键已被其他程序占用' if code == 1409 else
                           '注册快捷键失败（Windows 错误 %s）' % code)
            self._ready.set()
            return
        self._ready.set()
        try:
            while True:
                result = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if result <= 0:
                    break
                if msg.message == WM_HOTKEY and msg.wParam == 1:
                    try:
                        self.callback()
                    except Exception:
                        pass
        finally:
            user32.UnregisterHotKey(None, 1)

    def close(self):
        with self._lock:
            thread = self.thread
            thread_id = self.thread_id
            self.thread = None
            self.thread_id = 0
        if thread is not None and thread.is_alive():
            if thread_id and sys.platform == 'win32':
                user32, _ = _win_dlls()
                user32.PostThreadMessageW(thread_id, WM_QUIT, 0, 0)
            thread.join(timeout=1)


def main_key_down(spec):
    _, key, _ = parse_hotkey(spec)
    user32, _ = _win_dlls()
    return bool(user32.GetAsyncKeyState(key) & 0x8000)


def foreground_window():
    if sys.platform != 'win32':
        return 0
    user32, _ = _win_dlls()
    return int(user32.GetForegroundWindow() or 0)


def pressed_modifiers():
    if sys.platform != 'win32':
        return []
    user32, _ = _win_dlls()
    result = []
    for name, key in (('Ctrl', 0x11), ('Alt', 0x12), ('Shift', 0x10)):
        if user32.GetAsyncKeyState(key) & 0x8000:
            result.append(name)
    if (user32.GetAsyncKeyState(0x5B) | user32.GetAsyncKeyState(0x5C)) & 0x8000:
        result.append('Win')
    return result


def show_without_activation(window):
    """Show a Tk toplevel without taking foreground focus from the target app."""
    if sys.platform != 'win32':
        window.deiconify()
        return
    user32, _ = _win_dlls()
    hwnd = int(window.winfo_id() or 0)
    root = int(user32.GetAncestor(hwnd, 2) or hwnd)
    ex_style = int(user32.GetWindowLongPtrW(root, -20))
    user32.SetWindowLongPtrW(root, -20, ex_style | 0x08000000 | 0x00000080)
    user32.ShowWindow(root, 4)


def _send_input_struct(user32, items):
    buffer = (INPUT * len(items))(*items)
    sent = user32.SendInput(len(items), buffer, ctypes.sizeof(INPUT))
    if sent != len(items):
        raise InjectionError('目标窗口阻止了自动输入（可能是管理员窗口或安全控件）')


def _key_event(scan, flags):
    item = INPUT()
    item.type = INPUT_KEYBOARD
    item.u.ki = KEYBDINPUT(0, scan, flags, 0, None)
    return item


def _modifiers_released(user32, timeout=0.8):
    deadline = time.monotonic() + timeout
    keys = (0x10, 0x11, 0x12, 0x5B, 0x5C)
    while time.monotonic() < deadline:
        if not any(user32.GetAsyncKeyState(key) & 0x8000 for key in keys):
            return True
        time.sleep(0.02)
    return False


def send_unicode_text(text):
    """Type UTF-16 text into the current foreground window using SendInput."""
    if sys.platform != 'win32':
        raise InjectionError('自动输入仅支持 Windows')
    if not text:
        return
    user32, _ = _win_dlls()
    if not _modifiers_released(user32):
        raise InjectionError('快捷键仍被按住，请松开后重试')
    encoded = text.encode('utf-16-le')
    units = [int.from_bytes(encoded[i:i + 2], 'little') for i in range(0, len(encoded), 2)]
    for offset in range(0, len(units), 128):
        items = []
        for unit in units[offset:offset + 128]:
            items.append(_key_event(unit, KEYEVENTF_UNICODE))
            items.append(_key_event(unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
        _send_input_struct(user32, items)
