from pathlib import Path
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import dictation
from dictation import (AudioBuffer, DictationController, WorkerRecognizer, _decode_tokens,
                       _fbank, model_issues, runtime_environment)
from windows_input import HotkeyError, parse_hotkey


class FakeRoot:
    def __init__(self):
        self.callbacks = []

    def after(self, _delay, callback):
        self.callbacks.append(callback)

    def flush(self):
        while self.callbacks:
            self.callbacks.pop(0)()


class MixerStub:
    def __init__(self):
        self.remote_microphone_listener = None

    def deliver_remote_microphone(self, data):
        if self.remote_microphone_listener:
            self.remote_microphone_listener(data)


class LanStub:
    def __init__(self):
        self.mixer = MixerStub()


class FakeCapture:
    instances = []

    def __init__(self, buffer, device=None):
        self.buffer = buffer
        self.device = device
        self.closed = False
        buffer.reset(48000)
        self.instances.append(self)

    def close(self):
        self.closed = True


class FakeRecognizer:
    def __init__(self, text='你好 world'):
        self.text = text
        self.calls = []

    def transcribe(self, pcm, rate):
        self.calls.append((len(pcm), rate))
        return self.text


class HotkeyParsingTests(unittest.TestCase):
    def test_parse_common_and_function_hotkeys(self):
        modifiers, vk, text = parse_hotkey(' ctrl + alt + space ')
        self.assertEqual(modifiers, 0x0002 | 0x0001)
        self.assertEqual(vk, 0x20)
        self.assertEqual(text, 'Ctrl+Alt+Space')
        self.assertEqual(parse_hotkey('F8'), (0, 0x77, 'F8'))

    def test_reject_reserved_and_unsafe_hotkeys(self):
        for value in ('F12', 'A', 'Ctrl+Ctrl+A', 'Ctrl+Alt+Unknown'):
            with self.subTest(value=value), self.assertRaises(HotkeyError):
                parse_hotkey(value)


class FeatureAndBufferTests(unittest.TestCase):
    def test_fbank_shape_and_finite_values(self):
        import numpy as np
        wave = np.sin(2 * np.pi * 440 * np.arange(16000) / 16000).astype(np.float32)
        features = _fbank(wave)
        self.assertEqual(features.shape, (100, 80))
        self.assertTrue(np.isfinite(features).all())

    def test_decode_restores_chinese_and_english_spacing(self):
        tokens = ['▁昨', '▁天', '▁是', '▁', 'M', 'on', 'da', 'y', '▁,', '▁today',
                  '▁礼', '▁拜', '▁二', '▁，', '▁the']
        self.assertEqual(_decode_tokens(tokens), '昨天是 Monday, today 礼拜二， the')

    def test_audio_buffer_level_and_stop(self):
        buffer = AudioBuffer()
        buffer.reset(48000)
        samples = struct.pack('<h', 1200) * 4800
        buffer.append(samples)
        self.assertEqual(buffer.level(), 1200)
        pcm, rate = buffer.stop()
        self.assertEqual((len(pcm), rate), (len(samples), 48000))
        buffer.append(samples)
        self.assertEqual(buffer.stop()[0], pcm)

    def test_model_issues_distinguishes_missing_files(self):
        with tempfile.TemporaryDirectory() as directory:
            issues = model_issues(model_dir=Path(directory))
            self.assertTrue(any('X-ASR-ZH-EN-INT8' in item for item in issues))
            for name in dictation.MODEL_FILES:
                (Path(directory) / name).write_bytes(b'x')
            self.assertFalse(any('X-ASR-ZH-EN-INT8' in item for item in model_issues(model_dir=Path(directory))))

    def test_runtime_environment_finds_full_venv(self):
        import sys
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / '.venv/Scripts/python.exe'
            executable.parent.mkdir(parents=True)
            executable.write_bytes(b'x')
            (root / '.venv/pyvenv.cfg').write_text('home = %s\n' % root, encoding='utf-8')
            (root / 'python.exe').write_bytes(b'x')
            site = root / '.venv/Lib/site-packages'
            for name in ('numpy', 'scipy', 'onnxruntime'):
                package = site / name
                package.mkdir(parents=True)
                (package / '__init__.py').write_text('# ok', encoding='utf-8')
            with patch('dictation.importlib.util.find_spec', return_value=None):
                mode, found, problem = runtime_environment(root)
            self.assertEqual((mode, found, problem), ('subprocess', executable, ''))
            (root / 'python.exe').unlink()
            with patch('dictation.importlib.util.find_spec', return_value=None):
                self.assertIsNone(runtime_environment(root)[0])

    def test_persistent_worker_protocol(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory)
            (app / 'dictation_worker.py').write_text('''import json, sys
print(json.dumps({"ready": True}), flush=True)
line = sys.stdin.buffer.readline()
request = json.loads(line)
data = sys.stdin.buffer.read(int(request["bytes"]))
print(json.dumps({"text": f"{len(data)}@{request['rate']}"}), flush=True)
''', encoding='utf-8')
            worker = WorkerRecognizer(Path(sys.executable), app, app)
            try:
                self.assertEqual(worker.transcribe(b'abc', 48000), '3@48000')
            finally:
                worker.close()


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.root = FakeRoot()
        self.lan = LanStub()
        self.states = []
        self.results = []
        self.device = 7

    def controller(self, *, remote_ready=True):
        controller = DictationController(
            self.root, self.lan,
            device_provider=lambda: self.device,
            remote_ready=lambda: remote_ready,
            on_state=self.states.append,
            on_result=lambda *args: self.results.append(args),
            model_dir=Path(tempfile.gettempdir()),
        )
        controller.recognizer = FakeRecognizer()
        return controller

    def wait_result(self, controller, count=1):
        deadline = time.monotonic() + 3
        while len(self.results) < count and time.monotonic() < deadline:
            self.root.flush()
            time.sleep(0.01)
        self.root.flush()

    def test_local_dictation_inserts_text_into_original_window(self):
        controller = self.controller()
        self.addCleanup(controller.close)
        FakeCapture.instances.clear()
        with patch('dictation.MicrophoneCapture', FakeCapture), \
                patch('dictation.foreground_window', return_value=101), \
                patch('dictation.send_unicode_text') as send:
            controller.start()
            self.assertEqual(controller.state, 'recording')
            self.assertEqual(FakeCapture.instances[-1].device, 7)
            controller.buffer.append(struct.pack('<h', 1000) * 10000)
            controller.finish()
            self.assertEqual(controller.state, 'transcribing')
            self.wait_result(controller)
            self.assertIsNone(controller.recognizer)
        send.assert_called_once_with('你好 world')
        self.assertEqual(self.states[-1], 'idle')
        self.assertEqual(self.results[-1], ('你好 world', 'inserted', ''))
        self.assertTrue(FakeCapture.instances[-1].closed)

    def test_focus_change_copies_instead_of_inserting(self):
        controller = self.controller()
        self.addCleanup(controller.close)
        with patch('dictation.MicrophoneCapture', FakeCapture), \
                patch('dictation.foreground_window', side_effect=[101, 202]), \
                patch('dictation.send_unicode_text') as send:
            controller.start()
            controller.buffer.append(struct.pack('<h', 1000) * 10000)
            controller.finish()
            self.wait_result(controller)
        send.assert_not_called()
        self.assertEqual(self.results[-1], ('你好 world', 'focus_changed', ''))

    def test_remote_input_uses_realtime_microphone_track(self):
        controller = self.controller(remote_ready=True)
        controller.resident = True
        self.addCleanup(controller.close)
        controller.set_source('remote')
        with patch('dictation.foreground_window', return_value=101), \
                patch('dictation.send_unicode_text') as send:
            controller.start()
            self.lan.mixer.deliver_remote_microphone(struct.pack('<h', 900) * 10000)
            controller.finish()
            self.wait_result(controller)
        send.assert_called_once_with('你好 world')
        self.assertEqual(controller.recognizer.calls[-1][1], 48000)

    def test_remote_input_requires_active_split_connection(self):
        controller = self.controller(remote_ready=False)
        self.addCleanup(controller.close)
        controller.set_source('remote')
        controller.start()
        self.assertEqual(controller.state, 'idle')
        self.assertEqual(self.results[-1][1], 'error')
        self.assertIn('双端分轨', self.results[-1][2])

    def test_cancel_discards_recording(self):
        controller = self.controller()
        self.addCleanup(controller.close)
        with patch('dictation.MicrophoneCapture', FakeCapture):
            controller.start()
            controller.cancel()
        self.assertEqual(controller.state, 'idle')
        self.assertFalse(controller.buffer.active)

    def test_cancel_during_transcription_does_not_insert_text(self):
        controller = self.controller()
        self.addCleanup(controller.close)
        entered, release = threading.Event(), threading.Event()

        class BlockingRecognizer:
            def transcribe(self, _pcm, _rate):
                entered.set()
                release.wait(3)
                return '不应输入'

        controller.recognizer = BlockingRecognizer()
        with patch('dictation.MicrophoneCapture', FakeCapture), \
                patch('dictation.foreground_window', return_value=101), \
                patch('dictation.send_unicode_text') as send:
            controller.start()
            controller.buffer.append(struct.pack('<h', 1000) * 10000)
            controller.finish()
            self.assertTrue(entered.wait(2))
            controller.cancel()
            release.set()
            time.sleep(0.1)
            self.root.flush()
        send.assert_not_called()
        self.assertEqual(controller.state, 'idle')


class UnicodeInputTests(unittest.TestCase):
    def test_send_input_receives_unicode_code_units(self):
        from windows_input import INPUT, send_unicode_text

        class User32:
            def __init__(self):
                self.units = []

            def GetAsyncKeyState(self, _key):
                return 0

            def SendInput(self, count, buffer, size):
                self.units.extend((buffer[i].u.ki.wScan, buffer[i].u.ki.dwFlags) for i in range(count))
                return count

        fake = User32()
        with patch('windows_input._win_dlls', return_value=(fake, object())):
            send_unicode_text('中A')
        self.assertEqual(fake.units[0], (ord('中'), 0x0004))
        self.assertEqual(fake.units[1], (ord('中'), 0x0006))
        self.assertEqual(fake.units[2], (ord('A'), 0x0004))
        self.assertEqual(fake.units[3], (ord('A'), 0x0006))
