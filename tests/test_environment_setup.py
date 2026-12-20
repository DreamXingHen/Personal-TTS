from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import io
import threading
import unittest
from unittest.mock import Mock, patch
import wave

import environment_setup
from environment_setup import (installer_command, download_installer, probe_python,
                               setup_environment, venv_status)
from lan_audio import decode_wav


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
        self.headers = {'Content-Length': str(len(payload))}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def read(self, size=-1):
        if size < 0 or size >= len(self.payload):
            data, self.payload = self.payload, b''
            return data
        data, self.payload = self.payload[:size], self.payload[size:]
        return data


class EnvironmentSetupTests(unittest.TestCase):
    def test_probe_requires_python_313_64_bit(self):
        with TemporaryDirectory() as directory:
            executable = Path(directory) / 'python.exe'
            executable.write_bytes(b'x')
            ok = Mock(returncode=0, stdout='3 13\n64\n%s\n' % executable)
            with patch('environment_setup.subprocess.run', return_value=ok):
                self.assertEqual(probe_python(executable), executable)
            old = Mock(returncode=0, stdout='3 14\n64\n%s\n' % executable)
            with patch('environment_setup.subprocess.run', return_value=old):
                self.assertIsNone(probe_python(executable))

    def test_installer_command_is_per_user_and_app_local(self):
        command = installer_command('python.exe', r'D:\App\runtime\python313')
        self.assertIn('/quiet', command)
        self.assertIn('InstallAllUsers=0', command)
        self.assertIn(r'TargetDir=D:\App\runtime\python313', command)
        self.assertIn('PrependPath=0', command)
        self.assertIn('Include_launcher=0', command)
        self.assertIn('Include_pip=1', command)
        self.assertIn('Include_tcltk=1', command)
        self.assertIn('Include_test=0', command)

    def test_download_installer_verifies_pinned_hash(self):
        payload = b'official python installer bytes'
        digest = hashlib.sha256(payload).hexdigest()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            with patch('environment_setup.urllib.request.urlopen', return_value=FakeResponse(payload)), \
                    patch('environment_setup.PYTHON_SHA256', digest):
                path = download_installer(root)
            self.assertEqual(path.read_bytes(), payload)
            self.assertEqual(path.parent.name, '.setup')
            path.unlink()
            with patch('environment_setup.urllib.request.urlopen', return_value=FakeResponse(b'bad')), \
                    patch('environment_setup.PYTHON_SHA256', digest):
                with self.assertRaisesRegex(RuntimeError, '校验失败'):
                    download_installer(root)
            self.assertFalse(list((root / '.setup').glob('*.part')))

    def test_cancel_after_detection_does_not_start_download(self):
        stop = threading.Event()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'requirements-tts.txt').touch()
            with patch('environment_setup.find_official_python', side_effect=lambda _: stop.set()), \
                    patch('environment_setup.download_installer') as download:
                with self.assertRaises(environment_setup.SetupCancelled):
                    setup_environment(root, cancel_event=stop)
                download.assert_not_called()

    def test_rebuild_preserves_previous_files_even_if_creation_fails(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'requirements-tts.txt').touch()
            (root / '.venv').mkdir()
            (root / '.venv/keep.txt').write_bytes(b'old')
            with patch('environment_setup.find_official_python', return_value='python.exe'), \
                    patch('environment_setup.run_streaming', side_effect=RuntimeError('failed')) as run:
                with self.assertRaisesRegex(RuntimeError, 'failed'):
                    setup_environment(root)
            self.assertNotIn('--clear', run.call_args.args[0])
            self.assertEqual([p.read_bytes() for p in (root / '.setup').glob('venv-backup-*/keep.txt')], [b'old'])

    def test_ready_environment_is_verified_without_downloading(self):
        with TemporaryDirectory() as directory, \
                patch('environment_setup.venv_status', return_value=('ready', 'ok')), \
                patch('environment_setup._valid_venv_python', return_value=True), \
                patch('environment_setup.run_streaming') as run, \
                patch('environment_setup.find_official_python') as find:
            result = setup_environment(Path(directory))
            self.assertIn('import numpy', run.call_args.args[0][-1])
            self.assertEqual(result, Path(directory) / '.venv/Scripts/python.exe')
            find.assert_not_called()

    def test_partial_venv_repairs_missing_pip_without_installing_python(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'requirements-tts.txt').touch()
            exe = root / '.venv/Scripts/python.exe'
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b'x')
            with patch('environment_setup.venv_status', side_effect=[('incomplete', ''), ('ready', '')]), \
                    patch('environment_setup._valid_venv_python', return_value=True), \
                    patch('environment_setup.run_streaming') as run, \
                    patch('environment_setup.find_official_python') as find:
                self.assertEqual(setup_environment(root), exe)
            find.assert_not_called()
            self.assertEqual(run.call_args_list[0].args[0], [str(exe), '-m', 'ensurepip'])
            self.assertEqual(run.call_args_list[1].args[0][1:4], ['-m', 'pip', 'install'])

    def test_setup_orchestrates_venv_pip_and_verify(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'requirements-tts.txt').write_text('numpy>=2\n', encoding='utf-8')
            python = root / 'runtime/python313/python.exe'
            python.parent.mkdir(parents=True)
            python.write_bytes(b'x')
            commands = []

            def run(command, **_kwargs):
                commands.append(command)
                if command[1:3] == ['-m', 'venv']:
                    venv_python = root / '.venv/Scripts/python.exe'
                    venv_python.parent.mkdir(parents=True, exist_ok=True)
                    venv_python.write_bytes(b'x')

            states = iter([('missing', '尚未创建 .venv'), ('ready', '.venv 已就绪')])
            with patch('environment_setup.venv_status', side_effect=lambda _root: next(states)), \
                    patch('environment_setup.shutil.disk_usage', return_value=Mock(free=2 * 1024 ** 3)), \
                    patch('environment_setup.find_official_python', return_value=python), \
                    patch('environment_setup._valid_venv_python', return_value=False), \
                    patch('environment_setup.run_streaming', side_effect=run):
                result = setup_environment(root)
            self.assertEqual(result, root / '.venv/Scripts/python.exe')
            self.assertEqual(commands[0][:4], [str(python), '-m', 'venv', str(root / '.venv')])
            self.assertIn('-r', commands[1])
            self.assertIn('import numpy', commands[2][-1])

    def test_venv_status_ready_and_incomplete(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            venv = root / '.venv'
            exe = venv / 'Scripts/python.exe'
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b'x')
            (venv / 'pyvenv.cfg').write_text('version = 3.13.17\nhome = %s\n' % root, encoding='utf-8')
            self.assertEqual(venv_status(root)[0], 'broken')
            (root / 'python.exe').write_bytes(b'x')
            site = venv / 'Lib/site-packages'
            from requirements_status import MODULES
            for name in MODULES:
                package = site / name
                package.mkdir(parents=True)
                (package / '__init__.py').write_text('# ok', encoding='utf-8')
            self.assertEqual(venv_status(root), ('ready', '.venv 已就绪'))
            (site / 'onnxruntime/__init__.py').unlink()
            state, message = venv_status(root)
            self.assertEqual(state, 'incomplete')
            self.assertIn('onnxruntime', message)


class WavDecodeTests(unittest.TestCase):
    def wav_bytes(self, width, channels=1, rate=48000, frames=10):
        output = io.BytesIO()
        with wave.open(output, 'wb') as wav:
            wav.setnchannels(channels)
            wav.setsampwidth(width)
            wav.setframerate(rate)
            if width == 2:
                data = b''.join(int(1000 * i).to_bytes(2, 'little', signed=True) for i in range(frames * channels))
            else:
                data = bytes(frames * channels * width)
            wav.writeframes(data)
        return output.getvalue()

    def test_decode_common_pcm_wav_without_soundfile(self):
        audio, rate = decode_wav(self.wav_bytes(2, channels=2))
        self.assertEqual((audio.shape, rate), ((10, 2), 48000))
        self.assertAlmostEqual(float(audio[1, 0]), 2000 / 32768)
        self.assertEqual(decode_wav(self.wav_bytes(3))[0].shape, (10, 1))
        self.assertEqual(decode_wav(self.wav_bytes(1))[0].shape, (10, 1))
        self.assertEqual(decode_wav(self.wav_bytes(4))[0].shape, (10, 1))

    def test_reject_invalid_wav(self):
        with self.assertRaisesRegex(ValueError, 'PCM WAV'):
            decode_wav(b'not a wave file')
        with self.assertRaisesRegex(ValueError, 'PCM WAV'):
            decode_wav(b'')
        with self.assertRaisesRegex(ValueError, '不完整'):
            decode_wav(self.wav_bytes(2)[:-2])
