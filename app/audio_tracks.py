"""20 ms split PCM, with a single publisher per Windows login session."""
from contextlib import contextmanager
import mmap
import struct
import threading
import time

NAME = r'Local\PersonalTTS.Tracks.v1'
SIZE, COUNT = 3840, 25
SLOT = SIZE + 8
HEADER = struct.Struct('<QQd')
TOTAL = HEADER.size + COUNT * SLOT
_publisher = threading.Lock()


class Mixer:
    def __init__(self):
        self.gains = [100, 100, 100]
        self.peaks = [(0, 0)] * 3
        self.remote_microphone_listener = None

    def deliver_remote_microphone(self, data):
        listener = self.remote_microphone_listener
        if listener is None:
            return
        try:
            listener(bytes(data))
        except Exception:
            pass

    def adjust(self, data, channel):
        import numpy as np
        samples = np.frombuffer(data, '<i2')
        gain = self.gains[channel]
        if gain != 100:
            samples = (samples * (gain / 100)).clip(-32768, 32767).astype('<i2')
            data = samples.tobytes()
        self.peaks[channel] = (max(int(samples.max()), -int(samples.min())), time.monotonic())
        return data


@contextmanager
def publisher():
    if not _publisher.acquire(False):
        raise RuntimeError('已有分轨音源，请先断开上一台设备')
    try:
        with mmap.mmap(-1, TOTAL, tagname=NAME) as ring:
            epoch = time.monotonic_ns()
            seq = 0

            def push(data):
                nonlocal seq
                seq += 1
                start = HEADER.size + (seq % COUNT) * SLOT
                struct.pack_into('<Q', ring, start, 0)
                ring[start + 8:start + SLOT] = data
                struct.pack_into('<Q', ring, start, seq)
                HEADER.pack_into(ring, 0, epoch, seq, time.monotonic())

            try:
                yield push
            finally:
                ring[:] = bytes(TOTAL)
    finally:
        _publisher.release()

