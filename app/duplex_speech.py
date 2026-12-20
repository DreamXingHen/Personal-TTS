"""Inject synthesized mono PCM into one paired session's playback track."""
from contextlib import ExitStack
from queue import Queue, Empty, Full
from threading import Event, Lock
from time import monotonic
from secrets import token_hex

from lan_audio import BLOCK, RATE
from playback_marker import speaking


class SpeechChannel:
    def __init__(self):
        self.identity = token_hex(16)
        self.frames = Queue(8)
        self.closed = Event()
        self.lock = Lock()

    def pull(self):
        try:
            return self.frames.get_nowait()
        except Empty:
            return None

    def push(self, frame):
        deadline = monotonic() + 5
        while not self.closed.is_set():
            if monotonic() >= deadline:
                raise TimeoutError('互连发送超时，请检查音频设备')
            try:
                self.frames.put(frame, timeout=.15)
                return
            except Full:
                continue
        raise ConnectionError('实时互连已断开，播报已停止')

    def play(self, chunks, rate, both=False):
        import numpy as np
        if rate not in (RATE, RATE // 2):
            raise ValueError('实时互连仅支持 24 或 48 kHz 合成音频')
        if self.closed.is_set():
            raise ConnectionError('实时互连已断开')
        if not self.lock.acquire(False):
            raise RuntimeError('实时互连正在播报，请稍后重试')
        try:
            with ExitStack() as stack:
                stack.enter_context(speaking())
                if both:
                    import sounddevice as sd
                    output = stack.enter_context(sd.RawOutputStream(
                        samplerate=RATE, channels=1, dtype='int16', blocksize=BLOCK))
                pending = bytearray()
                size = BLOCK * 2 // (RATE // rate)
                def write(raw):
                    frame = raw if rate == RATE else np.frombuffer(raw, '<i2').repeat(2).tobytes()
                    self.push(frame)
                    if both:
                        output.write(frame)
                received = False
                for chunk in chunks:
                    received = received or bool(chunk)
                    pending.extend(chunk)
                    while len(pending) >= size:
                        write(bytes(pending[:size]))
                        del pending[:size]
                if not received:
                    raise ValueError('没有收到生成的音频')
                if len(pending) % 2:
                    raise ValueError('合成音频不完整')
                if pending:
                    write(bytes(pending).ljust(size, b'\0'))
                deadline = monotonic() + 5
                while not self.frames.empty():
                    if monotonic() >= deadline:
                        raise TimeoutError('互连发送超时，请检查音频设备')
                    if self.closed.wait(.02):
                        raise ConnectionError('实时互连已断开')
        finally:
            self.lock.release()

    def play_wav(self, data, both=False):
        import io
        import wave
        with wave.open(io.BytesIO(data)) as f:
            if f.getsampwidth() != 2 or f.getnchannels() != 1:
                raise ValueError('需要单声道 16 位合成音频')
            self.play(iter(lambda: f.readframes(2048), b''), f.getframerate(), both)


def current(session):
    channel = getattr(session, 'speech', None)
    if channel is None or channel.closed.is_set():
        raise ConnectionError('请先在控制面板完成实时互连配对')
    return channel
