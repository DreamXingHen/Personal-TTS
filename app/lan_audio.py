"""Model-independent LAN audio transport and Tk interface (Windows)."""
from contextlib import nullcontext
from audio_tracks import publisher, Mixer
import hashlib
import hmac
import io
import preferences
import logging
from queue import Empty, SimpleQueue
import secrets
import socket
import struct
import threading
import time
import wave
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent / 'lan_vendor'))

PORT = 18654
RATE = 48000
BLOCK = 960
MAX_AUDIO = 32 * 1024 * 1024
logger = logging.getLogger('xingmeng.lan')

def read_exact(sock, size):
    data = bytearray()
    while len(data) < size:
        part = sock.recv(size - len(data))
        if not part: raise EOFError('连接已关闭')
        data.extend(part)
    return bytes(data)

def send_frame(sock, data):
    if len(data) > MAX_AUDIO: raise ValueError('音频过大')
    sock.sendall(struct.pack('!I', len(data)) + data)

def recv_frame(sock, limit=MAX_AUDIO):
    size = struct.unpack('!I', read_exact(sock, 4))[0]
    if size > limit: raise ValueError('数据超过允许大小')
    return read_exact(sock, size)

def authenticate_client(sock, secret):
    challenge = read_exact(sock, 32)
    sock.sendall(hmac.digest(secret.encode('utf-8'), challenge, 'sha256'))
    if read_exact(sock, 1) != b'Y': raise PermissionError('配对码错误或接收端拒绝连接')

def authenticate_server(sock, secret):
    nonce = secrets.token_bytes(32)
    sock.sendall(nonce)
    good = hmac.compare_digest(read_exact(sock, 32), hmac.digest(secret.encode('utf-8'), nonce, 'sha256'))
    sock.sendall(b'Y' if good else b'N')
    return good

def connect(host, port, secret, kind):
    if not secret: raise ValueError('请先填写两端一致的配对码')
    logger.info('连接 %s:%s 类型=%s', host, port, kind)
    sock = socket.create_connection((host, int(port)), timeout=5)
    try:
        authenticate_client(sock, secret)
        send_frame(sock, kind.encode('ascii'))
        return sock
    except Exception:
        sock.close(); raise

def send_audio(host, port, secret, data):
    with connect(host, port, secret, 'wav') as sock:
        sock.settimeout(30)
        send_frame(sock, data)
        sock.settimeout(660)
        answer = recv_frame(sock, 256).decode('utf-8')
        if answer != 'ok': raise RuntimeError(answer)

class Receiver:
    def __init__(self, host, port, secret, on_audio=None, output_device=None, on_status=None, *, split=False, mixer=None):
        self.split, self.mixer = split, mixer
        if not secret: raise ValueError('配对码不能为空')
        self.host, self.port, self.secret = host, port, secret
        self.on_audio = on_audio or self.play_wav
        self.output_device = output_device
        self.on_status = on_status or (lambda _: None)
        self.stopped = threading.Event()
        self.clients = set()
        self.lock = threading.Lock()
        self.slot = threading.BoundedSemaphore(32)
        self.playback_generation = 0

    def start(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self.sock.bind((self.host, self.port)); self.sock.listen(32); self.sock.settimeout(0.5)
        except Exception:
            self.sock.close(); raise
        self.port = self.sock.getsockname()[1]
        logger.info('接收服务已启动 端口=%s', self.port)
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while not self.stopped.is_set():
            try: conn, addr = self.sock.accept()
            except socket.timeout: continue
            except OSError: break
            if not self.slot.acquire(blocking=False): conn.close(); continue
            with self.lock: self.clients.add(conn)
            threading.Thread(target=self.handle, args=(conn, addr), daemon=True).start()

    def handle(self, conn, addr):
        try:
            with conn:
                conn.settimeout(10)
                if not authenticate_server(conn, self.secret): return
                mode = recv_frame(conn, 16)
                logger.info('接收连接 地址=%s 类型=%s', addr[0], mode.decode('ascii', 'replace'))
                if mode == b'ping':
                    self.on_status('连接测试通过 · %s' % addr[0])
                elif mode == b'live_split':
                    self.on_status('分轨接收 · %s · 麦克风与播放声独立' % addr[0])
                elif mode == b'live' and self.split:
                    self.on_status('收到普通音频 · LiveWatch 无法单独选轨，请在发送端开启分轨')
                else:
                    self.on_status('来自 %s 的音频' % addr[0])
                if mode in (b'live', b'live_ack'):
                    # A TTS stream can pause while the model generates its next
                    # segment; do not apply the authentication read timeout.
                    conn.settimeout(None)
                    conn.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                    if hasattr(socket, 'SIO_KEEPALIVE_VALS'):
                        try:
                            conn.ioctl(socket.SIO_KEEPALIVE_VALS, (1, 120000, 1000))
                        except OSError:
                            pass  # OS keepalive defaults remain active.
                if mode == b'wav':
                    data = recv_frame(conn)
                    self.on_audio(data)
                    send_frame(conn, b'ok')
                elif mode == b'live_split':
                    if not self.split:
                        raise ValueError('请在接收端开启分轨')
                    with open_live_output(self.output_device) as stream:
                        play_live_frames(conn, stream, self.stopped, split=True, mixer=self.mixer, acknowledge=True)
                elif mode == b'live':
                    self.play_live(conn)
                elif mode == b'live_ack':
                    try:
                        self.play_live(conn)
                    except Exception as exc:
                        try:
                            send_frame(conn, ('error:' + str(exc)).encode('utf-8')[:1024])
                            # Drain pending sender data briefly so TCP does not reset
                            # the connection before the error reply is received.
                            conn.shutdown(socket.SHUT_WR)
                            conn.settimeout(2)
                            while conn.recv(65536):
                                pass
                        except OSError:
                            pass
                        raise
                    send_frame(conn, b'ok')
                elif mode == b'ping':
                    send_frame(conn, b'ok')
                else: raise ValueError('未知音频类型')
        except Exception as exc:
            if not self.stopped.is_set():
                logger.warning('接收连接失败 地址=%s: %s', addr[0], exc)
                self.on_status('接收结束：%s' % exc)
        finally:
            with self.lock: self.clients.discard(conn)
            self.slot.release()

    def play_wav(self, data):
        import sounddevice as sd
        audio, rate = decode_wav(data)
        with self.lock: generation = self.playback_generation
        with sd.OutputStream(samplerate=rate, channels=audio.shape[1], dtype='float32', device=self.output_device) as stream:
            block = max(1, rate // 10)
            for offset in range(0, len(audio), block):
                with self.lock:
                    if self.stopped.is_set() or generation != self.playback_generation: break
                stream.write(audio[offset:offset + block])

    def play_live(self, conn):
        with open_live_output(self.output_device) as stream:
            play_live_frames(conn, stream, self.stopped, mixer=self.mixer)

    def stop(self):
        self.stopped.set()
        logger.info('接收服务停止')
        self.sock.close()
        self.stop_clients()

    def stop_clients(self):
        with self.lock:
            self.playback_generation += 1
            for conn in list(self.clients):
                try: conn.shutdown(socket.SHUT_RDWR)
                except OSError: pass
                conn.close()

def open_live_input(device):
    import sounddevice as sd
    return sd.RawInputStream(samplerate=RATE, channels=1, dtype='int16', device=device, blocksize=BLOCK)

def open_live_output(device):
    import sounddevice as sd
    return sd.RawOutputStream(samplerate=RATE, channels=1, dtype='int16', device=device, blocksize=BLOCK)


def _decode_extended_wav(data):
    """Use the panel's bundled libsndfile only for WAVs outside wave's PCM support."""
    riff = data[:4] in (b'RIFF', b'RIFX', b'RF64') and data[8:12] == b'WAVE'
    wave64 = data[:4] == b'riff' and data[24:28] == b'wave'
    if not (riff or wave64):
        raise ValueError('无法识别 PCM WAV 或扩展 WAV 文件')
    if riff:
        size = int.from_bytes(data[4:8], 'big' if data[:4] == b'RIFX' else 'little')
        if size != 0xffffffff and size + 8 > len(data):
            raise ValueError('WAV 数据不完整')
    try:
        import soundfile as sf
    except (ImportError, OSError) as exc:
        raise RuntimeError('缺少内置 WAV 解码组件，请完整解压新版主程序包') from exc
    try:
        with sf.SoundFile(io.BytesIO(data), mode='r') as source:
            if source.format not in ('WAV', 'WAVEX', 'RF64', 'W64'):
                raise ValueError('仅支持 WAV 文件')
            rate, channels, frames = source.samplerate, source.channels, source.frames
            if rate < 1 or channels < 1 or frames < 1:
                raise ValueError('WAV 参数无效或没有音频数据')
            if frames > rate * 600:
                raise ValueError('音频超过 10 分钟')
            # Check the decoded float32 size before allocating from an untrusted header.
            if frames * channels * 4 > 16 * MAX_AUDIO:
                raise ValueError('WAV 解码后超过 512 MiB')
            audio = source.read(frames=frames, dtype='float32', always_2d=True)
    except sf.SoundFileError as exc:
        raise ValueError('WAV 文件损坏或编码不受支持') from exc
    if len(audio) != frames:
        raise ValueError('WAV 数据不完整')
    return audio, rate


def decode_wav(data):
    """Return float32 frames by channel, preserving the original sample rate."""
    if len(data) > MAX_AUDIO:
        raise ValueError('WAV 文件超过 32 MiB')
    try:
        with wave.open(io.BytesIO(data), 'rb') as wav:
            # Python 3.15+ can open IEEE float WAVs as well as integer PCM.
            if hasattr(wav, 'getformat') and wav.getformat() != wave.WAVE_FORMAT_PCM:
                return _decode_extended_wav(data)
            channels = wav.getnchannels()
            width = wav.getsampwidth()
            rate = wav.getframerate()
            frames = wav.getnframes()
            if channels < 1 or rate < 1:
                raise ValueError('WAV 参数无效')
            if frames > rate * 600:
                raise ValueError('音频超过 10 分钟')
            raw = wav.readframes(frames)
    except (wave.Error, EOFError):
        return _decode_extended_wav(data)
    if len(raw) != frames * channels * width:
        raise ValueError('WAV 数据不完整')
    import numpy as np
    if width == 1:
        samples = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif width == 2:
        samples = np.frombuffer(raw, dtype='<i2').astype(np.float32) / 32768.0
    elif width == 3:
        if len(raw) % 3:
            raise ValueError('24 位 WAV 数据不完整')
        octets = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        values = octets[:, 0] | (octets[:, 1] << 8) | (octets[:, 2] << 16)
        values = np.where(values & 0x800000, values - 0x1000000, values)
        samples = values.astype(np.float32) / 8388608.0
    elif width == 4:
        samples = np.frombuffer(raw, dtype='<i4').astype(np.float32) / 2147483648.0
    else:
        raise ValueError('仅支持 8/16/24/32 位 PCM WAV')
    usable = len(samples) - len(samples) % channels
    if usable <= 0:
        raise ValueError('WAV 没有音频数据')
    return samples[:usable].reshape(-1, channels), rate


def play_live_frames(sock, stream, stop, muted=None, *, split=False, mixer=None, acknowledge=False):
    from lan_duplex import mix_audio
    with publisher() if split else nullcontext() as publish:
        if acknowledge:
            send_frame(sock, b'ready')
        while not stop.is_set():
            data = recv_frame(sock, BLOCK * (4 if split else 2))
            if not data:
                break
            if len(data) % 2 or (split and len(data) != BLOCK * 4):
                raise ValueError('音频数据不完整')
            if split:
                publish(data)
                if mixer is not None:
                    mixer.deliver_remote_microphone(data[:BLOCK * 2])
                data = mix_audio(data[:BLOCK * 2], data[BLOCK * 2:])
            if muted is None or not muted.is_set():
                stream.write(mixer.adjust(data, 2) if mixer else data)

def send_live(host, port, secret, stop, device=None, *, microphone=True, playback='', application='', mic_muted=None, split=False, mixer=None):
    from lan_duplex import send_input_frames, validate_playback

    validate_playback(playback, application)
    if not microphone and not playback:
        raise ValueError('请勾选发送麦克风，或选择要发送的播放声音')
    with connect(host, port, secret, 'live_split' if split else 'live') as sock:
        if split:
            try:
                if recv_frame(sock, 16) != b'ready':
                    raise ValueError('接收端未准备好')
            except EOFError as error:
                raise ValueError('请确认接收端已更新并启用分轨，且音频设备可用') from error
        sock.settimeout(3)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        send_input_frames(sock, stop, microphone=microphone, device=device, playback=playback,
                          application=application, mic_muted=mic_muted, split=split, mixer=mixer)
        send_frame(sock, b'')

def local_addresses():
    try:
        addresses = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
        values = {entry[4][0] for entry in addresses if not entry[4][0].startswith('127.')}
        return sorted(values, key=lambda ip: (not ip.startswith('192.168.'), ip))
    except OSError:
        return []

class LanWindow:
    def __init__(self, parent, out_dir):
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk, self.out_dir = tk, ttk, Path(out_dir)
        self.window = parent
        self.receiver = None
        self.live_stop = None
        self.poll_timer = None
        self.live_mic_muted = threading.Event()
        self.duplex = None
        self.status = tk.StringVar(value='接收已关闭')
        self.host = tk.StringVar(value='')
        self.port = tk.StringVar(value=str(PORT))
        self.secret = tk.StringVar(value='')
        self.mixer = Mixer()
        self.split = False
        self.retry = False
        self.settings_path = self.out_dir / 'lan_settings.json'
        self.mode, self.profiles, auto = preferences.load_modes(self.settings_path)
        self.auto_lan = tk.BooleanVar(value=auto)
        self.mode_label = tk.StringVar()
        self.select_mode(self.mode)
        self.draining = []
        self.can_rescan = lambda: False
        frame = ttk.Frame(self.window, padding=18)
        frame.pack(fill='both', expand=True)
        address_row = ttk.Frame(frame); address_row.grid(row=0, column=0, columnspan=4, sticky='w', pady=(0, 12))
        ttk.Label(address_row, text='本机 IPv4：').pack(side='left')
        self.local_ip = ttk.Combobox(address_row, state='readonly', width=19)
        self.local_ip.pack(side='left', padx=(0, 5))
        ttk.Button(address_row, text='复制', command=self.copy_local_ip).pack(side='left', padx=3)
        ttk.Button(address_row, text='刷新 IP', command=self.refresh_local_ip).pack(side='left', padx=3)
        self.refresh_local_ip()
        ttk.Label(frame, text='对方 IP').grid(row=1, column=0, sticky='w')
        ttk.Entry(frame, textvariable=self.host, width=20).grid(row=1, column=1, sticky='w')
        ttk.Label(frame, text='端口').grid(row=1, column=2)
        ttk.Entry(frame, textvariable=self.port, width=8).grid(row=1, column=3, sticky='w')
        ttk.Label(frame, text='配对码').grid(row=2, column=0, sticky='w', pady=6)
        ttk.Entry(frame, textvariable=self.secret, show='*', width=20).grid(row=2, column=1, sticky='w')
        ttk.Label(frame, textvariable=self.mode_label).grid(row=2, column=2, columnspan=2, sticky='w')
        ttk.Label(frame, text='麦克风').grid(row=3, column=0, sticky='w', pady=4)
        self.input = ttk.Combobox(frame, state='readonly', width=45); self.input.grid(row=3, column=1, columnspan=3, sticky='w', pady=4)
        ttk.Label(frame, text='扬声器').grid(row=4, column=0, sticky='w', pady=4)
        self.output = ttk.Combobox(frame, state='readonly', width=45); self.output.grid(row=4, column=1, columnspan=3, sticky='w', pady=4)
        self.inputs, self.outputs = [], []
        self.load_devices()
        row = ttk.Frame(frame); row.grid(row=5, column=0, columnspan=4, sticky='w', pady=(6, 4))
        for name, action in [('测试连接', self.ping), ('刷新设备', self.load_devices)]:
            ttk.Button(row, text=name, command=action).pack(side='left', padx=3)
        row = ttk.Frame(frame); row.grid(row=6, column=0, columnspan=4, sticky='w', pady=(3, 0))
        for name, action in [('发送 WAV', self.file_send), ('发送试听', self.preview_send)]:
            ttk.Button(row, text=name, command=action).pack(side='left', padx=3)
        self.playback_button = ttk.Button(row, text='停止播放', command=self.toggle_playback)
        self.playback_button.pack(side='left', padx=3)
        ttk.Label(frame, textvariable=self.status, wraplength=540).grid(row=7, column=0, columnspan=4, sticky='w', pady=(7, 5))
        ttk.Label(frame, text='配对码按模式明文保存在本机，清空后退出可忘记该码。两端端口和配对码须一致。\n音频传输未加密，仅在可信局域网使用。', style='Muted.TLabel',
                  wraplength=540).grid(row=8, column=0, columnspan=4, sticky='w')

    def select_mode(self, mode):
        self.mode = mode
        self.duplex_audio = profile = self.profiles[mode]
        self.host.set(str(profile.get('host', '')))
        self.port.set(str(profile.get('port', PORT)))
        self.secret.set(profile.get('pairing_code', ''))
        label = ('接收', '发送', '实时互连')[mode]
        self.mode_label.set(f'{label} · 当前模式单独保存')

    def remember_mode(self, **options):
        profile = self.duplex_audio
        profile.update(options, host=self.host.get().strip(), port=self.port.get(), pairing_code=self.secret.get(),
                       local_ip=self.local_ip.get())
        for key, box in (('input', self.input), ('output', self.output)):
            if box.current() >= 0:
                profile[key] = box.get()

    def switch_mode(self, mode):
        if mode not in self.profiles:
            keys = ('host', 'port', 'pairing_code', 'input', 'output', 'local_ip')
            self.profiles[mode] = {k: self.duplex_audio[k] for k in keys if k in self.duplex_audio}
        self.select_mode(mode)
        local = self.duplex_audio.get('local_ip')
        if local and local in self.local_ip['values']:
            self.local_ip.set(local)
        self.restore_devices()
        self.status.set('已切换通讯设置 · 尚未启动')

    def save_settings(self):
        preferences.save_modes(self.settings_path, self.mode, self.profiles, self.auto_lan.get())

    def refresh_local_ip(self):
        addresses = local_addresses()
        previous = self.local_ip.get() or self.duplex_audio.get('local_ip', '')
        self.local_ip['values'] = addresses
        self.local_ip.set(previous if previous in addresses else (addresses[0] if addresses else '未检测到 IPv4'))

    def copy_local_ip(self):
        address = self.local_ip.get()
        if address not in self.local_ip['values']:
            self.status.set('没有可复制的本机 IP'); return
        self.window.clipboard_clear()
        self.window.clipboard_append(address)
        self.status.set('已复制本机 IP：' + address)

    def set_status(self, message):
        logger.info('通讯状态: %s', message)
        try: self.window.after(0, lambda: self.status.set(message))
        except RuntimeError: pass

    def ready_for_devices(self):
        self.draining = [receiver for receiver in self.draining if receiver.clients]
        return not (self.draining or self.duplex or self.live_stop or self.receiver) and self.can_rescan()

    def load_devices(self):
        try:
            import sounddevice as sd
            if self.ready_for_devices():
                # PortAudio caches device indices. Never terminate an active stream.
                if sd._initialized:
                    sd._terminate()
                sd._initialize()
            devices = sd.query_devices()
            self.inputs = [(i, d['name']) for i, d in enumerate(devices) if d['max_input_channels'] > 0]
            self.outputs = [(i, d['name']) for i, d in enumerate(devices) if d['max_output_channels'] > 0]
            self.restore_devices(refresh=True)
        except Exception as exc:
            self.set_status('音频设备不可用：%s' % exc)

    def restore_devices(self, refresh=False):
        for key, box, items in (('input', self.input, self.inputs), ('output', self.output, self.outputs)):
            selected = box.get() if refresh and box.current() >= 0 else self.duplex_audio.get(key, '')
            box['values'] = ['系统默认'] + ['%d: %s' % item for item in items]
            if selected in box['values']:
                box.set(selected)
            elif not selected:
                box.current(0)
            else:
                name = str(selected).partition(': ')[2]
                matches = [n for n, item in enumerate(items, 1) if item[1] == name]
                if len(matches) == 1:
                    box.current(matches[0])
                else:
                    self.duplex_audio[key] = selected
                    box.set('请重新选择设备')

    def selected_device(self, box, devices):
        index = box.current()
        if index < 0:
            raise ValueError('上次选定的设备已变化，请重新选择')
        return devices[index - 1][0] if index > 0 else None

    def params(self):
        host, secret = self.host.get().strip(), self.secret.get()
        port = int(self.port.get())
        if not host: raise ValueError('请输入对方 IP')
        if not secret: raise ValueError('请输入配对码')
        if not 1 <= port <= 65535: raise ValueError('端口应为 1–65535')
        return host, port, secret

    def run(self, operation, success):
        def worker():
            try: operation(); self.set_status(success)
            except Exception as exc: self.set_status('失败：%s' % exc)
        threading.Thread(target=worker, daemon=True).start()

    def start_receive(self):
        try:
            if self.receiver: raise ValueError('接收已经开启')
            secret, port = self.secret.get(), int(self.port.get())
            if not 1 <= port <= 65535: raise ValueError('端口应为 1–65535')
            receiver = Receiver('0.0.0.0', port, secret, output_device=self.selected_device(self.output, self.outputs), on_status=self.set_status, split=self.split, mixer=self.mixer)
            receiver.start(); self.receiver = receiver
            self.status.set('接收已开启，端口 %d' % receiver.port)
        except Exception as exc:
            logger.exception('开启接收失败')
            self.status.set('开启接收失败：%s' % exc)

    def stop_receive(self):
        if self.receiver:
            self.receiver.stop()
            self.draining.append(self.receiver)
            self.receiver = None
        self._stop_preview_playback()
        self.status.set('接收已关闭')

    def toggle_playback(self):
        if self.duplex and self.duplex.receive_muted.is_set():
            self.duplex.receive_muted.clear()
            self.duplex_audio['receive_muted'] = False
            self.playback_button.configure(text='停止播放')
            self.status.set('已恢复播放对方的声音')
        else:
            self.stop_playback()

    def stop_playback(self):
        if self.duplex:
            self.duplex.receive_muted.set()
            self.duplex_audio['receive_muted'] = True
            self.playback_button.configure(text='恢复播放')
            self.status.set('已停止本地监听 · 互连和远端语音输入继续')
        elif self.receiver:
            self.receiver.stop_clients()
        self._stop_preview_playback()

    def _stop_preview_playback(self):
        try:
            import sounddevice as sd
            sd.stop()
        except Exception: pass

    def ping(self):
        try: params = self.params()
        except Exception as exc: self.status.set(str(exc)); return
        def test():
            with connect(*params, 'ping') as sock:
                if recv_frame(sock, 32) != b'ok': raise RuntimeError('接收端无响应')
        self.run(test, '连接测试通过 · 请确认双方通讯模式与分轨选项匹配')

    def start_live(self, *, microphone=True, playback='', application='', on_change=None):
        from lan_duplex import validate_playback

        try:
            if self.receiver or self.live_stop or self.duplex:
                raise ValueError('请先暂停当前通讯')
            validate_playback(playback, application)
            if not microphone and not playback:
                raise ValueError('请勾选发送麦克风，或选择要发送的播放声音')
            params = self.params()
            device = self.selected_device(self.input, self.inputs) if microphone else None
        except ValueError as exc:
            self.status.set(str(exc))
            return
        stop = threading.Event()
        self.live_input_device = device
        self.live_stop = stop
        if self.duplex_audio.get('mic_muted') is True:
            self.live_mic_muted.set()
        else:
            self.live_mic_muted.clear()
        result = SimpleQueue()
        sources = ['麦克风'] if microphone else []
        if playback:
            sources.append('所有软件播放' if playback == 'system' else application)
        self.status.set('正在发送：' + ' + '.join(sources))
        if on_change:
            on_change()

        def work():
            try:
                send_live(*params, stop, device, microphone=microphone, playback=playback,
                          application=application, mic_muted=self.live_mic_muted, split=self.split, mixer=self.mixer)
                result.put('发送已停止')
            except Exception as exc:
                result.put(f'发送失败：{exc}')

        def poll():
            try:
                message = result.get_nowait()
            except Empty:
                self.poll_timer = self.window.after(80, poll)
                return
            self.live_stop = None
            self.live_mic_muted.clear()
            self.status.set(message)
            if on_change:
                on_change()

        threading.Thread(target=work, daemon=True).start()
        self.poll_timer = self.window.after(80, poll)

    def stop_live(self):
        if self.live_stop: self.live_stop.set()

    def start_duplex(self, *, listen, microphone, playback, application, on_change):
        from lan_duplex import DuplexSession

        if self.receiver or self.live_stop or self.duplex:
            self.status.set('请先暂停当前通讯')
            return
        messages = SimpleQueue()
        try:
            port = int(self.port.get())
            if not 1 <= port <= 65535:
                raise ValueError('端口应为 1–65535')
            session = DuplexSession(
                listen=listen, peer=self.host.get().strip(), port=port, secret=self.secret.get(),
                microphone=microphone, playback=playback, application=application,
                input_device=self.selected_device(self.input, self.inputs) if microphone else None,
                output_device=self.selected_device(self.output, self.outputs), on_status=messages.put,
                split=self.split, mixer=self.mixer, retry=self.retry,
            )
            if self.duplex_audio.get('mic_muted') is True:
                session.mic_muted.set()
            if self.duplex_audio.get('receive_muted') is True:
                session.receive_muted.set()
            session.start()
        except (OSError, ValueError) as error:
            self.status.set(f'无法启动实时互连：{error}')
            return

        self.duplex = session
        self.playback_button.configure(text='恢复播放' if session.receive_muted.is_set() else '停止播放')
        self.status.set('正在启动实时互连…')
        on_change()

        def poll():
            # Read the completion flag first so the final status cannot be left unread.
            finished = session.finished.is_set()
            try:
                while True:
                    message = messages.get_nowait()
                    logger.info('通讯状态: %s', message)
                    self.status.set(message)
            except Empty:
                pass
            if finished:
                self.duplex = None
                self.playback_button.configure(text='停止播放')
                on_change()
            else:
                self.poll_timer = self.window.after(80, poll)

        self.poll_timer = self.window.after(80, poll)

    def stop_duplex(self):
        if self.duplex:
            self.duplex.stop()

    def send_path(self, path):
        try:
            params = self.params()
            path = Path(path)
            if path.stat().st_size > MAX_AUDIO: raise ValueError('WAV 文件超过 32 MB')
        except Exception as exc: self.status.set(str(exc)); return
        self.status.set('正在发送音频…')
        self.run(lambda: send_audio(*params, path.read_bytes()), '音频发送并播放完成')

    def file_send(self):
        from tkinter import filedialog
        path = filedialog.askopenfilename(parent=self.window, filetypes=[('WAV 音频', '*.wav')])
        if path: self.send_path(path)

    def preview_send(self):
        self.send_path(self.out_dir / '_preview.wav')

    def close(self):
        if self.poll_timer:
            self.window.after_cancel(self.poll_timer)
        self.stop_duplex()
        self.stop_live()
        self.stop_receive()
        if self.duplex:
            self.duplex.finished.wait(timeout=1)
