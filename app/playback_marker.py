"""Playback marker scoped to this Windows session, without text or audio."""
import ctypes as c
from ctypes import wintypes as w

NAME = r'Local\PersonalTTS.Speaking.v1'
api = c.WinDLL('kernel32')
api.CloseHandle.argtypes = [w.HANDLE]

from contextlib import contextmanager
from threading import Timer

api.CreateEventW.restype = w.HANDLE
api.CreateEventW.argtypes = [w.LPVOID, w.BOOL, w.BOOL, w.LPCWSTR]


@contextmanager
def speaking():
    handle = api.CreateEventW(None, True, True, NAME)
    try:
        yield
    finally:
        if handle:
            tail = Timer(.65, api.CloseHandle, (handle,))
            tail.daemon = True
            tail.start()
