"""Local Chinese-English dictation with an ONNX Zipformer transducer."""
from array import array
from contextlib import suppress
import importlib.util
import json
from math import gcd
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

from windows_input import InjectionError, foreground_window, send_unicode_text
from requirements_status import present, usable_base

ROOT = Path(__file__).resolve().parents[1]
MODEL_NAME = 'X-ASR-ZH-EN-INT8'
MODEL_DIR = ROOT / 'models' / MODEL_NAME
MODEL_FILES = (
    'encoder-epoch-99-avg-1.int8.onnx',
    'decoder-epoch-99-avg-1.onnx',
    'joiner-epoch-99-avg-1.int8.onnx',
    'tokens.txt',
)
MAX_SECONDS = 60
CAPTURE_RATE = 48000
RUNTIME_MODULES = ('numpy', 'scipy', 'onnxruntime')


def _site_has(site, name):
    return present(site / name / '__init__.py') or present(site / (name + '.py'))


def runtime_environment(root=ROOT):
    """Return current, a full virtual-environment Python, or a clear error."""
    if all(importlib.util.find_spec(name) is not None for name in RUNTIME_MODULES):
        return 'current', Path(sys.executable), ''
    root = Path(root)
    for folder in (root / '.venv', root / 'python'):
        executable = folder / ('Scripts/python.exe' if folder.name == '.venv' else 'python.exe')
        if not present(executable) or (folder.name == '.venv' and not usable_base(folder)):
            continue
        site = folder / 'Lib/site-packages'
        if all(_site_has(site, name) for name in RUNTIME_MODULES):
            return 'subprocess', executable, ''
    return None, None, '语音输入缺少 .venv，请在「环境与模型」点击「自动创建 .venv」'


def model_issues(root=ROOT, model_dir=None):
    root = Path(root)
    directory = Path(model_dir) if model_dir else root / 'models' / MODEL_NAME
    result = []
    mode, _, problem = runtime_environment(root)
    if mode is None:
        result.append(problem)
    missing = [name for name in MODEL_FILES if not present(directory / name)]
    if missing:
        result.append('缺少语音输入模型 %s（缺 %s）' % (MODEL_NAME, missing[0]))
    return result


def _resample_pcm16(samples, source_rate, target_rate=16000):
    import numpy as np
    values = np.frombuffer(samples, dtype='<i2').astype(np.float32) / 32768.0
    if source_rate == target_rate:
        return values
    common = gcd(int(source_rate), target_rate)
    from scipy.signal import resample_poly
    return resample_poly(values, target_rate // common, int(source_rate) // common).astype(np.float32)


def _mel_scale(freq):
    import numpy as np
    return 1127.0 * np.log1p(np.asarray(freq, dtype=np.float64) / 700.0)


def _fbank(samples, sample_rate=16000, num_bins=80):
    """Compute Kaldi-compatible 80-bin log mel features for Zipformer."""
    import numpy as np
    wave = np.asarray(samples, dtype=np.float32)
    if wave.ndim != 1 or not wave.size:
        return np.zeros((0, num_bins), dtype=np.float32)
    if sample_rate != 16000:
        common = gcd(int(sample_rate), 16000)
        from scipy.signal import resample_poly
        wave = resample_poly(wave, 16000 // common, int(sample_rate) // common).astype(np.float32)
    frame_length, frame_shift = 400, 160
    count = (len(wave) + frame_shift // 2) // frame_shift
    if count <= 0:
        return np.zeros((0, num_bins), dtype=np.float32)
    pad_left = frame_length // 2 - frame_shift // 2
    needed = pad_left + (count - 1) * frame_shift + frame_length
    pad_right = max(pad_left, needed - len(wave))
    padded = np.pad(wave, (pad_left, pad_right), mode='symmetric' if len(wave) > 1 else 'constant')
    frames = np.lib.stride_tricks.sliding_window_view(padded, frame_length)[::frame_shift][:count]
    frames = frames.astype(np.float32, copy=True)
    frames -= frames.mean(axis=1, keepdims=True)
    original = frames.copy()
    frames[:, 0] = original[:, 0] - 0.97 * original[:, 0]
    frames[:, 1:] = original[:, 1:] - 0.97 * original[:, :-1]
    window = (0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(frame_length) / (frame_length - 1))) ** 0.85
    frames *= window.astype(np.float32)
    spectrum = np.fft.rfft(frames, n=512, axis=1)
    power = (spectrum.real * spectrum.real + spectrum.imag * spectrum.imag).astype(np.float32)[:, :256]
    mel_low, mel_high = _mel_scale(20.0), _mel_scale(8000.0)
    delta = (mel_high - mel_low) / (num_bins + 1)
    cutoffs = mel_low + np.arange(num_bins + 2) * delta
    bins = _mel_scale(np.arange(256, dtype=np.float64) * 8000.0 / 256.0)
    filters = np.zeros((num_bins, 256), dtype=np.float64)
    for index in range(num_bins):
        left, center, right = cutoffs[index], cutoffs[index + 1], cutoffs[index + 2]
        weights = np.minimum((bins - left) / (center - left), (right - bins) / (right - center))
        filters[index] = np.where((bins > left) & (bins < right), np.maximum(weights, 0.0), 0.0)
    energies = power @ filters.T.astype(np.float32)
    energies = np.maximum(energies, np.finfo(np.float32).eps)
    return np.log(energies).astype(np.float32)


def _decode_tokens(tokens):
    text = ''.join(token.replace('▁', ' ') for token in tokens)
    text = re.sub(r'\s+', ' ', text).strip()
    cjk = r'\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af'
    zh_punctuation = '，。！？：；、（）《》【】“”‘’'
    text = re.sub(rf'(?<=[{cjk}])\s+(?=[{cjk}])', '', text)
    text = re.sub(rf'\s+(?=[{zh_punctuation}])', '', text)
    text = re.sub(rf'(?<=[{zh_punctuation}])\s+(?=[{cjk}])', '', text)
    text = re.sub(r'\s+([,.!?;:])', r'\1', text)
    return re.sub(r'\s+', ' ', text).strip()


class TransducerRecognizer:
    def __init__(self, model_dir=MODEL_DIR, threads=1):
        problems = model_issues(model_dir=model_dir)
        if problems:
            raise RuntimeError('；'.join(problems) + '。请将模型包解压到 models 文件夹。')
        import numpy as np
        import onnxruntime as ort
        self.np = np
        self.model_dir = Path(model_dir)
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.log_severity_level = 3
        providers = ['CPUExecutionProvider']
        self.encoder = ort.InferenceSession(str(self.model_dir / MODEL_FILES[0]), sess_options=options, providers=providers)
        self.decoder = ort.InferenceSession(str(self.model_dir / MODEL_FILES[1]), sess_options=options, providers=providers)
        self.joiner = ort.InferenceSession(str(self.model_dir / MODEL_FILES[2]), sess_options=options, providers=providers)
        self.tokens = {}
        for line in (self.model_dir / MODEL_FILES[3]).read_text(encoding='utf-8').splitlines():
            token, _, index = line.rpartition(' ')
            self.tokens[int(index)] = token
        self.context_size = int(self.decoder.get_modelmeta().custom_metadata_map.get('context_size', '2'))
        self._lock = threading.Lock()

    def _decoder_dtype(self):
        kind = self.decoder.get_inputs()[0].type
        return self.np.int64 if 'int64' in kind else self.np.int32

    def _run_decoder(self, hypothesis):
        value = self.np.asarray([hypothesis], dtype=self._decoder_dtype())
        return self.decoder.run(None, {self.decoder.get_inputs()[0].name: value})[0]

    def _run_joiner(self, encoder_frame, decoder_out):
        inputs = self.joiner.get_inputs()
        return self.joiner.run(None, {inputs[0].name: encoder_frame, inputs[1].name: decoder_out})[0]

    def transcribe(self, pcm16, sample_rate):
        if not pcm16:
            return ''
        np = self.np
        with self._lock:
            samples = _resample_pcm16(pcm16, sample_rate)
            if samples.size < 1600:
                return ''
            features = _fbank(samples)
            frames = features.shape[0]
            if frames < 8:
                return ''
            after_embed = (frames - 7) // 2
            remainder = after_embed % 8
            if remainder:
                padded_frames = (after_embed + 8 - remainder) * 2 + 7
                features = np.pad(features, ((0, padded_frames - frames), (0, 0)))
            features = np.ascontiguousarray(features[None], dtype=np.float32)
            encoder_inputs = self.encoder.get_inputs()
            encoded = self.encoder.run(None, {
                encoder_inputs[0].name: features,
                encoder_inputs[1].name: np.asarray([features.shape[1]], dtype=np.int32),
            })[0]
            hypothesis = [0] * self.context_size
            decoder_out = self._run_decoder(hypothesis)
            output = []
            for index in range(encoded.shape[1]):
                logits = self._run_joiner(encoded[0, index:index + 1], decoder_out)
                token = int(logits.reshape(-1).argmax())
                token_text = self.tokens.get(token, '')
                if token == 0 or (token_text.startswith('<') and token_text.endswith('>')):
                    continue
                output.append(token_text)
                hypothesis = hypothesis[1:] + [token]
                decoder_out = self._run_decoder(hypothesis)
            return _decode_tokens(output)


class WorkerRecognizer:
    """Keep one full-environment recognition process alive for the panel."""

    def __init__(self, python, model_dir, app_dir=None):
        app_dir = Path(app_dir or Path(__file__).parent)
        env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8', PYTHONUNBUFFERED='1')
        env['PYTHONPATH'] = str(app_dir) + os.pathsep + env.get('PYTHONPATH', '')
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        self.process = subprocess.Popen(
            [str(python), '-B', str(app_dir / 'dictation_worker.py'), '--model-dir', str(model_dir)],
            cwd=str(app_dir), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, creationflags=flags,
        )
        self.lock = threading.Lock()
        try:
            response = self._read()
        except Exception:
            self.close()
            raise
        if not response.get('ready'):
            self.close()
            raise RuntimeError(response.get('error') or '语音输入工作进程启动失败')

    def _read(self):
        line = self.process.stdout.readline()
        if not line:
            error = self.process.stderr.read().decode('utf-8', 'replace').strip()
            raise RuntimeError(error or '语音输入工作进程意外退出')
        return json.loads(line.decode('utf-8'))

    def transcribe(self, pcm16, sample_rate):
        with self.lock:
            header = json.dumps({'bytes': len(pcm16), 'rate': int(sample_rate)}).encode('utf-8') + b'\n'
            try:
                self.process.stdin.write(header)
                self.process.stdin.write(pcm16)
                self.process.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                raise RuntimeError('语音输入工作进程已退出') from exc
            response = self._read()
            if 'error' in response:
                raise RuntimeError(response['error'])
            return str(response.get('text', ''))

    def close(self):
        process, self.process = getattr(self, 'process', None), None
        if process is None:
            return
        if process.stdin is not None:
            with suppress(Exception):
                process.stdin.close()
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        else:
            with suppress(Exception):
                process.wait(timeout=1)
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                with suppress(Exception):
                    stream.close()


class AudioBuffer:
    def __init__(self):
        self.lock = threading.Lock()
        self.rate = CAPTURE_RATE
        self.active = False
        self.chunks = []
        self.size = 0
        self.started = 0.0
        self.peak = 0

    def reset(self, rate, active=True):
        with self.lock:
            self.rate = int(rate)
            self.active = active
            self.chunks = []
            self.size = 0
            self.started = time.monotonic()
            self.peak = 0

    def append(self, pcm):
        if not pcm:
            return
        with self.lock:
            if not self.active:
                return
            limit = MAX_SECONDS * self.rate * 2
            if self.size >= limit:
                return
            data = bytes(pcm[:limit - self.size])
            if len(data) % 2:
                data = data[:-1]
            if not data:
                return
            self.chunks.append(data)
            self.size += len(data)
            samples = array('h')
            samples.frombytes(data)
            if samples:
                self.peak = max(self.peak, abs(min(samples)), abs(max(samples)))

    def stop(self):
        with self.lock:
            self.active = False
            return b''.join(self.chunks), self.rate

    def cancel(self):
        with self.lock:
            self.active = False
            self.chunks = []
            self.size = 0
            self.peak = 0

    def level(self):
        with self.lock:
            value = self.peak
            self.peak = 0
            return value

    def elapsed(self):
        with self.lock:
            return time.monotonic() - self.started if self.active else 0.0


def _sounddevice():
    vendor = Path(__file__).with_name('lan_vendor')
    if str(vendor) not in sys.path:
        sys.path.insert(0, str(vendor))
    import sounddevice as sd
    return sd


class MicrophoneCapture:
    def __init__(self, buffer, device=None):
        self.buffer = buffer
        self.stream = None
        sd = _sounddevice()
        failures = []
        for rate in (CAPTURE_RATE, 16000):
            self.buffer.reset(rate)
            stream = None
            try:
                stream = sd.RawInputStream(device=device, samplerate=rate, channels=1, dtype='int16',
                                           blocksize=rate // 50, callback=self._callback)
                stream.start()
                self.rate = rate
                self.stream = stream
                return
            except Exception as exc:
                failures.append(str(exc))
                if stream is not None:
                    with suppress(Exception):
                        stream.close()
        self.buffer.cancel()
        raise RuntimeError('无法打开麦克风：' + ' / '.join(failures))

    def _callback(self, data, frames, timing, status):
        with suppress(Exception):
            self.buffer.append(bytes(data))

    def close(self):
        stream, self.stream = self.stream, None
        if stream is not None:
            with suppress(Exception):
                stream.stop()
            with suppress(Exception):
                stream.close()


class DictationController:
    def __init__(self, root, lan, *, device_provider, remote_ready, on_state, on_result,
                 model_dir=MODEL_DIR, root_dir=ROOT):
        self.root = root
        self.lan = lan
        self.device_provider = device_provider
        self.remote_ready = remote_ready
        self.on_state = on_state
        self.on_result = on_result
        self.model_dir = Path(model_dir)
        self.root_dir = Path(root_dir)
        self.buffer = AudioBuffer()
        self.source = 'local'
        self.state = 'idle'
        self.recognizer = None
        self._recognizer_lock = threading.Lock()
        self.resident = False
        self._capture = None
        self._session = 0
        self._target = 0
        self._closed = False
        lan.mixer.remote_microphone_listener = self._receive_remote

    def _post(self, callback):
        try:
            self.root.after(0, callback)
        except Exception:
            pass

    def _set_state(self, value):
        self.state = value
        self.on_state(value)

    def set_source(self, source):
        if source not in ('local', 'remote'):
            raise ValueError('未知的语音输入来源')
        self.source = source

    def prepare_async(self, done=None):
        problems = model_issues(root=self.root_dir, model_dir=self.model_dir)
        if problems:
            if done:
                done(False, '；'.join(problems))
            return
        def work():
            try:
                self._get_recognizer()
            except Exception as exc:
                message = str(exc)
                self._post(lambda: done(False, message) if done else None)
            else:
                self._post(lambda: done(True, '') if done else None)
        threading.Thread(target=work, name='dictation-model-load', daemon=True).start()

    def _get_recognizer(self):
        with self._recognizer_lock:
            if self._closed:
                raise RuntimeError('语音输入已关闭')
            if self.recognizer is None:
                mode, executable, problem = runtime_environment(self.root_dir)
                if mode is None:
                    raise RuntimeError(problem)
                if mode == 'current':
                    self.recognizer = TransducerRecognizer(self.model_dir)
                else:
                    self.recognizer = WorkerRecognizer(executable, self.model_dir)
            return self.recognizer

    def release_model(self):
        with self._recognizer_lock:
            recognizer, self.recognizer = self.recognizer, None
        close = getattr(recognizer, 'close', None)
        if callable(close):
            close()

    def _receive_remote(self, data):
        if self.state == 'recording' and self.source == 'remote':
            self.buffer.append(data)

    def toggle(self):
        if self.state == 'idle':
            self.start()
        elif self.state == 'recording':
            self.finish()

    def start(self):
        if self.state != 'idle':
            return
        self._session += 1
        if self.source == 'remote':
            if not self.remote_ready():
                self.on_result('', 'error', '远端输入需要先启动「实时互连」或「接收」，并勾选双端分轨。')
                return
            self.buffer.reset(CAPTURE_RATE)
        else:
            try:
                self._capture = MicrophoneCapture(self.buffer, self.device_provider())
            except Exception as exc:
                self.on_result('', 'error', str(exc))
                return
        self._target = foreground_window()
        self._set_state('recording')

    def finish(self):
        if self.state != 'recording':
            return
        capture, self._capture = self._capture, None
        if capture is not None:
            capture.close()
        pcm, rate = self.buffer.stop()
        if len(pcm) < rate * 2 * 0.15:
            self.buffer.cancel()
            self._set_state('idle')
            self.on_result('', 'error', '录音太短，请说出完整内容。')
            return
        self._set_state('transcribing')
        session = self._session
        threading.Thread(target=self._transcribe_worker, args=(pcm, rate, session, self._target),
                         name='dictation-transcribe', daemon=True).start()

    def _transcribe_worker(self, pcm, rate, session, target):
        try:
            try:
                text = self._get_recognizer().transcribe(pcm, rate)
            finally:
                if not self.resident:
                    self.release_model()
        except Exception as exc:
            message = str(exc)
            self._post(lambda: self._complete(session, '', 'error', message))
            return
        if not text:
            self._post(lambda: self._complete(session, '', 'empty', '没有识别到清晰语音。'))
            return
        if session != self._session:
            return
        current = foreground_window()
        if target and current != target:
            self._post(lambda: self._complete(session, text, 'focus_changed', ''))
            return
        if session != self._session:
            return
        try:
            send_unicode_text(text)
        except InjectionError as exc:
            message = str(exc)
            self._post(lambda: self._complete(session, text, 'blocked', message))
        except Exception as exc:
            message = '无法自动输入：%s' % exc
            self._post(lambda: self._complete(session, text, 'blocked', message))
        else:
            self._post(lambda: self._complete(session, text, 'inserted', ''))

    def _complete(self, session, text, status, detail):
        if session != self._session or self.state != 'transcribing':
            return
        self._set_state('idle')
        self.on_result(text, status, detail)

    def auto_stop_if_needed(self):
        if self.state == 'recording' and self.buffer.elapsed() >= MAX_SECONDS:
            self.finish()

    def cancel(self):
        self._session += 1
        capture, self._capture = self._capture, None
        if capture is not None:
            capture.close()
        self.buffer.cancel()
        if self.state != 'idle':
            self._set_state('idle')

    def close(self):
        self.cancel()
        self._closed = True
        self.release_model()
        if getattr(self.lan.mixer, 'remote_microphone_listener', None) == self._receive_remote:
            self.lan.mixer.remote_microphone_listener = None
