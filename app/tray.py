"""Windows notification icon attached to Tk's existing message loop."""
import ctypes as c
from ctypes import wintypes as w
import tkinter as tk

CALLBACK = c.WINFUNCTYPE(c.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM, c.c_size_t, c.c_size_t)
NOTIFY = 0x8000 + 71
user = c.windll.user32
controls = c.windll.comctl32
controls.DefSubclassProc.restype = c.c_ssize_t
controls.DefSubclassProc.argtypes = CALLBACK._argtypes_[:4]
controls.SetWindowSubclass.argtypes = [w.HWND, CALLBACK, c.c_size_t, c.c_size_t]
controls.RemoveWindowSubclass.argtypes = [w.HWND, CALLBACK, c.c_size_t]
user.GetAncestor.restype = w.HWND
user.LoadIconW.restype = w.HANDLE


class Icon(c.Structure):
    _fields_ = [('size', w.DWORD), ('window', w.HWND), ('uid', w.UINT), ('flags', w.UINT),
                ('message', w.UINT), ('icon', w.HANDLE), ('tip', w.WCHAR * 128),
                ('state', w.DWORD), ('mask', w.DWORD), ('info', w.WCHAR * 256),
                ('timeout', w.UINT), ('title', w.WCHAR * 64), ('info_flags', w.DWORD),
                ('guid', c.c_byte * 16), ('balloon', w.HANDLE)]


class Tray:
    def __init__(self, root, quit_app):
        self.root = root
        self.changed = False
        self.menu = tk.Menu(root, tearoff=False)
        self.menu.add_command(label='显示面板', command=self.show)
        self.menu.add_command(label='退出', command=quit_app)
        self.taskbar = user.RegisterWindowMessageW('TaskbarCreated')
        root.update_idletasks()
        hwnd = user.GetAncestor(w.HWND(root.winfo_id()), 2)
        self.icon = Icon(c.sizeof(Icon), hwnd, 1, 7, NOTIFY, user.LoadIconW(None, 32512), 'Personal-TTS')
        self.callback = CALLBACK(self._message)
        if not controls.SetWindowSubclass(hwnd, self.callback, 1, 0):
            raise OSError('无法绑定托盘消息')
        self.active = self.notify(0)

    def notify(self, action):
        return bool(c.windll.shell32.Shell_NotifyIconW(action, c.byref(self.icon)))

    def _message(self, hwnd, msg, wp, lp, uid, data):
        if msg == NOTIFY:
            if lp == 0x202:
                self.root.after_idle(self.show)
            elif lp == 0x205:
                self.root.after_idle(self.popup)
            return 0
        if msg == self.taskbar:
            self.active = self.notify(0)
            if not self.active:
                self.root.after_idle(self.show)
        if msg == 0x219 and wp in (7, 0x8000, 0x8004):
            self.changed = True
        return controls.DefSubclassProc(hwnd, msg, wp, lp)

    def popup(self):
        user.SetForegroundWindow(w.HWND(self.icon.window))
        self.menu.tk_popup(*self.root.winfo_pointerxy())

    def show(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def close(self):
        self.notify(2)
        controls.RemoveWindowSubclass(self.icon.window, self.callback, 1)
