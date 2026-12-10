"""Model-independent LAN audio transport and Tk interface (Windows)."""
import hashlib
import hmac
import io
import json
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
    def __init__(self, host, port, secret, on_audio=None, output_device=None, on_status=None):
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
        import soundfile as sf
        import sounddevice as sd
        audio, rate = sf.read(io.BytesIO(data), dtype='float32', always_2d=True)
        if len(audio) > rate * 600: raise ValueError('音频超过 10 分钟')
        with self.lock: generation = self.playback_generation
        with sd.OutputStream(samplerate=rate, channels=audio.shape[1], dtype='float32', device=self.output_device) as stream:
            block = max(1, rate // 10)
            for offset in range(0, len(audio), block):
                with self.lock:
                    if self.stopped.is_set() or generation != self.playback_generation: break
                stream.write(audio[offset:offset + block])

    def play_live(self, conn):
        with open_live_output(self.output_device) as stream:
            play_live_frames(conn, stream, self.stopped)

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

def play_live_frames(sock, stream, stop, muted=None):
    while not stop.is_set():
        data = recv_frame(sock, BLOCK * 2)
        if not data: break
        if len(data) % 2: raise ValueError('音频数据不完整')
        if muted is None or not muted.is_set():
            stream.write(data)

def send_live(host, port, secret, stop, device=None):
    with connect(host, port, secret, 'live') as sock:
        sock.settimeout(3)
        with open_live_input(device) as stream:
            while not stop.is_set():
                data, overflow = stream.read(BLOCK)
                send_frame(sock, bytes(data))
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
        self.duplex = None
        self.status = tk.StringVar(value='接收已关闭')
        self.host = tk.StringVar(value='')
        self.port = tk.StringVar(value=str(PORT))
        self.secret = tk.StringVar(value='')
        try:
            saved = json.loads((self.out_dir / 'lan_settings.json').read_text(encoding='utf-8'))
            self.host.set(str(saved.get('host', '')))
            self.port.set(str(saved.get('port', PORT)))
        except (OSError, ValueError, TypeError):
            pass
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
        ttk.Label(frame, text='两台电脑填写相同配对码').grid(row=2, column=2, columnspan=2, sticky='w')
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
        ttk.Label(frame, text='两端使用相同的端口和配对码。「发送试听」使用最近一次整句合成。\n音频传输未加密，仅在可信局域网使用。', style='Muted.TLabel',
                  wraplength=540).grid(row=8, column=0, columnspan=4, sticky='w')

    def refresh_local_ip(self):
        addresses = local_addresses()
        previous = self.local_ip.get()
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

    def load_devices(self):
        try:
            import sounddevice as sd
            devices = sd.query_devices()
            self.inputs = [(i, d['name']) for i, d in enumerate(devices) if d['max_input_channels'] > 0]
            self.outputs = [(i, d['name']) for i, d in enumerate(devices) if d['max_output_channels'] > 0]
            for box, items in [(self.input, self.inputs), (self.output, self.outputs)]:
                box['values'] = ['系统默认'] + ['%d: %s' % item for item in items]
                box.current(0)
        except Exception as exc: self.set_status('音频设备不可用：%s' % exc)

    def selected_device(self, box, devices):
        index = box.current()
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
            receiver = Receiver('0.0.0.0', port, secret, output_device=self.selected_device(self.output, self.outputs), on_status=self.set_status)
            receiver.start(); self.receiver = receiver
            self.status.set('接收已开启，端口 %d' % receiver.port)
        except Exception as exc:
            logger.exception('开启接收失败')
            self.status.set('开启接收失败：%s' % exc)

    def stop_receive(self):
        if self.receiver: self.receiver.stop(); self.receiver = None
        self._stop_preview_playback()
        self.status.set('接收已关闭')

    def toggle_playback(self):
        if self.duplex and self.duplex.receive_muted.is_set():
            self.duplex.receive_muted.clear()
            self.playback_button.configure(text='停止播放')
            self.status.set('已恢复播放对方的声音')
        else:
            self.stop_playback()

    def stop_playback(self):
        if self.duplex:
            self.duplex.receive_muted.set()
            self.playback_button.configure(text='恢复播放')
            self.status.set('已停止播放对方的声音 · 互连仍在运行')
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
        self.run(test, '连接成功')

    def start_live(self):
        try:
            if self.live_stop: raise ValueError('正在讲话')
            params = self.params()
            device = self.selected_device(self.input, self.inputs)
        except Exception as exc: self.status.set(str(exc)); return
        stop = threading.Event(); self.live_stop = stop
        self.status.set('正在发送麦克风声音…')
        def work():
            try: send_live(*params, stop, device); self.set_status('讲话已停止')
            except Exception as exc: self.set_status('讲话失败：%s' % exc)
            finally: self.live_stop = None
        threading.Thread(target=work, daemon=True).start()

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
                input_device=self.selected_device(self.input, self.inputs),
                output_device=self.selected_device(self.output, self.outputs), on_status=messages.put,
            )
            session.start()
        except (OSError, ValueError) as error:
            self.status.set(f'无法启动实时互连：{error}')
            return

        self.duplex = session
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
                self.window.after(80, poll)

        self.window.after(80, poll)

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
        try:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            (self.out_dir / 'lan_settings.json').write_text(json.dumps({'host': self.host.get().strip(), 'port': self.port.get()}, ensure_ascii=False), encoding='utf-8')
        except OSError:
            pass
        self.stop_duplex(); self.stop_live(); self.stop_receive()
