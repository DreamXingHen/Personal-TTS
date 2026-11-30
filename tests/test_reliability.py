import asyncio
import concurrent.futures
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
import lan_audio
import mcp_server
import server

class ReliabilityTests(unittest.TestCase):
    def test_explicit_same_filename_is_not_overwritten_under_concurrency(self):
        with tempfile.TemporaryDirectory() as d, patch.object(mcp_server, '_synth', return_value=({}, {}, b'data', 0.0)):
            existing=Path(d)/'sample.wav'; existing.write_bytes(b'original')
            def generate(_): return mcp_server.tool_speak({'text':'hi','out_dir':d,'filename':'sample.wav'})['file']
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                paths=list(pool.map(generate, range(12)))
            self.assertEqual(len(set(paths)),12)
            self.assertEqual(existing.read_bytes(),b'original')
            self.assertTrue(all(Path(path).read_bytes()==b'data' for path in paths))

    def test_two_senders_play_concurrently_and_ping_works(self):
        seen=[]; lock=threading.Lock(); entered=threading.Event(); release=threading.Event()
        def play(data):
            with lock:
                seen.append(data)
                if len(seen)==2: entered.set()
            if not release.wait(5): raise TimeoutError('test stalled')
        receiver=lan_audio.Receiver('127.0.0.1',0,'secret',on_audio=play); receiver.start()
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                a=pool.submit(lan_audio.send_audio,'127.0.0.1',receiver.port,'secret',b'a')
                b=pool.submit(lan_audio.send_audio,'127.0.0.1',receiver.port,'secret',b'b')
                try:
                    self.assertTrue(entered.wait(4))
                    with lan_audio.connect('127.0.0.1',receiver.port,'secret','ping') as s:
                        self.assertEqual(lan_audio.recv_frame(s,32),b'ok')
                finally: release.set()
                a.result(timeout=5); b.result(timeout=5)
            self.assertCountEqual(seen,[b'a',b'b'])
        finally: receiver.stop()

    def test_wav_playback_uses_independent_output_streams(self):
        import io, wave, sounddevice
        buf=io.BytesIO()
        with wave.open(buf,'wb') as wav:
            wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(24000);wav.writeframes(b'\0\0'*4800)
        streams=[]
        class Stream:
            def __init__(self,**kwargs): self.frames=0; streams.append(self)
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def write(self,data): self.frames+=len(data)
        receiver=lan_audio.Receiver('127.0.0.1',0,'secret')
        with patch.object(sounddevice,'OutputStream',Stream):
            receiver.play_wav(buf.getvalue()); receiver.play_wav(buf.getvalue())
        self.assertEqual([s.frames for s in streams],[4800,4800])

class StreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_failing_segment_interrupts_stream(self):
        def synth(text,**kwargs):
            if text=='second': raise ValueError('simulated failure')
            return np.zeros(16,dtype='float32'),{}
        with patch.dict(server._state, {'ready':True}), patch.object(server,'split_sentences',return_value=['first','second','third']), patch.object(server,'_synthesize',side_effect=synth):
            response=server.tts_stream({'text':'testing'})
            chunks=[]
            with self.assertRaisesRegex(RuntimeError,'音频可能不完整'):
                async for chunk in response.body_iterator: chunks.append(chunk)
            self.assertEqual(len(chunks),1)
