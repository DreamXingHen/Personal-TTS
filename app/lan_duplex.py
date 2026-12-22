"""A single mutually authenticated LAN connection carrying audio in both directions."""
from collections import deque
from contextlib import ExitStack
import hmac
import ipaddress
import logging
import os
from pathlib import Path
import secrets
import select
import socket
import subprocess
import sys
import threading
import time

from lan_audio import (
    BLOCK, RATE, authenticate_client, authenticate_server, open_live_input,
    open_live_output, play_live_frames, read_exact, recv_frame, send_frame,
)

logger = logging.getLogger('xingmeng.lan')
PROCESS_AUDIO = Path(__file__).with_name('process-audio.exe')
MODE = b'duplex-v1'
FRAME_BYTES = BLOCK * 2
SILENCE = bytes(FRAME_BYTES)
NETWORK_TIMEOUT = 5


class _DuplexReader:
    """Poll cancellation during silent handshakes without shortening the peer timeout."""

    def __init__(self, sock, stopped):
        self.sock = sock
        self.stopped = stopped
        self.sendall = sock.sendall

    def recv(self, size):
        deadline = time.monotonic() + NETWORK_TIMEOUT
        while not self.stopped.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('等待对端数据超时')
            if select.select([self.sock], [], [], min(remaining, 0.2))[0]:
                return self.sock.recv(size)
        raise EOFError('实时互连已停止')


def _shutdown_socket(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _close_socket(sock):
    _shutdown_socket(sock)
    sock.close()


def _lan_address(value):
    address = ipaddress.IPv4Address(value)
    if not address.is_private or address.is_unspecified or address.is_reserved:
        raise ValueError('请输入对方的局域网 IPv4 地址')
    return str(address)


def _server_proof(secret, nonce, split=False):
    if split:
        return hmac.digest(secret.encode('utf-8'), b'personal-tts-duplex-v2\x00' + nonce, 'sha256')
    return hmac.digest(secret.encode('utf-8'), b'personal-tts-duplex-v1\x00' + nonce, 'sha256')


def _is_own_application(selection):
    return selection.partition(' [PID ')[0].casefold() == Path(sys.executable).name.casefold()


def playback_applications():
    result = subprocess.run([str(PROCESS_AUDIO), '--list'], capture_output=True,
                            creationflags=subprocess.CREATE_NO_WINDOW, timeout=5)
    if result.returncode:
        raise RuntimeError(result.stderr.decode('utf-8', 'replace').strip())
    applications = {name for name in result.stdout.decode('utf-8').splitlines() if not _is_own_application(name)}
    return sorted(applications, key=str.casefold)


class PlaybackCapture:
    def __init__(self, source, application):
        self.source, self.application = source, application
        self.frames = deque(maxlen=4)
        self.ended = threading.Event()
        self.error = ''
        self.next_retry = 0

    def __enter__(self):
        if self.source == 'system':
            target = ['--exclude', str(os.getpid())]
        else:
            target = [self.application]
        self.process = subprocess.Popen([str(PROCESS_AUDIO), '--rate', str(RATE), *target],
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, bufsize=FRAME_BYTES,
                                        creationflags=subprocess.CREATE_NO_WINDOW)
        self.worker = threading.Thread(target=self._read, name='duplex-playback-capture', daemon=True)
        self.worker.start()
        return self

    def _read(self):
        try:
            while len(data := self.process.stdout.read(FRAME_BYTES)) == FRAME_BYTES:
                self.frames.append(data)
            self.error = self.process.stderr.read().decode('utf-8', 'replace').strip()
        except OSError as error:
            self.error = str(error)
        finally:
            self.ended.set()

    def read(self):
        if self.ended.is_set():
            if self.source != 'application' or ' [PID ' in self.application:
                raise RuntimeError(self.error or '软件音源已停止')
            if time.monotonic() >= self.next_retry:
                self.next_retry = time.monotonic() + 3
                logger.info('等待同名软件重新启动 %s: %s', self.application, self.error)
                self.__exit__()
                self.frames.clear()
                self.ended.clear()
                self.__enter__()
            return SILENCE
        try:
            return self.frames.popleft()
        except IndexError:
            return SILENCE

    def __exit__(self, *exc):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()
        self.worker.join()
        self.process.stdout.close()
        self.process.stderr.close()


def mix_audio(microphone, playback):
    if microphone is SILENCE:
        return playback
    if playback is SILENCE:
        return microphone
    import numpy as np
    samples = np.frombuffer(microphone, dtype='<i2').astype(np.int32)
    samples += np.frombuffer(playback, dtype='<i2')
    return samples.clip(-32768, 32767).astype('<i2').tobytes()


def validate_playback(playback, application):
    if playback not in ('', 'application', 'system'):
        raise ValueError('请选择有效的播放音源')
    if playback == 'application' and (not application or application.startswith('-') or _is_own_application(application)):
        raise ValueError('请选择要发送的软件音源')


def send_input_frames(conn, stop, *, microphone, device, playback, application, mic_muted=None, split=False, mixer=None, speech=None):
    with ExitStack() as inputs:
        mic = inputs.enter_context(open_live_input(device)) if microphone else None
        playing = inputs.enter_context(PlaybackCapture(playback, application)) if playback else None
        next_frame = time.monotonic()
        while not stop.is_set():
            voice = SILENCE
            if mic is not None:
                data, _ = mic.read(BLOCK)
                if mic_muted is None or not mic_muted.is_set():
                    voice = bytes(data)
            else:
                next_frame += BLOCK / RATE
                now = time.monotonic()
                if stop.wait(max(0, next_frame - now)):
                    return
                next_frame = max(now, next_frame)
            if stop.is_set():
                return
            audio = playing.read() if playing is not None else SILENCE
            if speech:
                frame = speech.pull()
                if frame:
                    audio = mix_audio(audio, frame)
            if mixer:
                voice, audio = mixer.adjust(voice, 0), mixer.adjust(audio, 1)
            if not stop.is_set():
                send_frame(conn, voice + audio if split else mix_audio(voice, audio))


class DuplexSession:
    def __init__(self, *, listen, peer, port, secret, microphone, playback, application,
                 input_device, output_device, on_status, split=False, mixer=None, retry=False):
        self.split, self.mixer, self.retry = split, mixer, retry
        self.mode = b'duplex-v2' if split else MODE
        if not secret:
            raise ValueError('请在通讯设置中填写两端相同的配对码')
        if not listen and not peer:
            raise ValueError('请在通讯设置中填写等待方的 IP')
        validate_playback(playback, application)
        self.listen, self.peer, self.port = listen, _lan_address(peer) if peer else '', port
        self.secret = secret
        self.microphone, self.playback, self.application = microphone, playback, application
        self.input_device, self.output_device = input_device, output_device
        self.on_status = on_status
        self.mic_muted = threading.Event()
        self.receive_muted = threading.Event()
        self.stopped = threading.Event()
        self.speech = None
        self.finished = threading.Event()
        self.lock = threading.Lock()
        self.listener = self.connection = None

    def _listen(self):
        listener = None
        if self.listen:
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                listener.bind(('0.0.0.0', self.port))
                listener.listen(4)
                listener.settimeout(0.25)
            except OSError:
                listener.close()
                raise
            self.port = listener.getsockname()[1]
            with self.lock:
                if self.stopped.is_set():
                    listener.close()
                    raise EOFError('实时互连已停止')
                self.listener = listener
        return listener

    def start(self):
        listener = self._listen()
        threading.Thread(target=self._run, args=(listener,), name='lan-duplex', daemon=True).start()

    def stop(self):
        self.stopped.set()
        channel = self.speech
        if channel:
            channel.closed.set()
        # Only the network thread closes handles. Its accept loop polls every
        # 250 ms. Interrupt connected I/O without closing a socket in use.
        with self.lock:
            if self.connection is not None:
                _shutdown_socket(self.connection)

    def _close_transport(self):
        with self.lock:
            listener, self.listener = self.listener, None
            conn, self.connection = self.connection, None
        if listener is not None:
            listener.close()
        if conn is not None:
            _close_socket(conn)

    def _register_connection(self, conn):
        conn.settimeout(NETWORK_TIMEOUT)
        with self.lock:
            if self.stopped.is_set():
                conn.close()
                raise EOFError('实时互连已停止')
            self.connection = conn

    def _accept_peer(self, listener):
        self.on_status(f'等待配对 · 端口 {self.port}')
        while not self.stopped.is_set():
            try:
                conn, (peer, _) = listener.accept()
            except TimeoutError:
                continue
            self._register_connection(conn)
            try:
                _lan_address(peer)
                if self.peer and peer != self.peer:
                    raise PermissionError('对方 IP 与设置不符')
                reader = _DuplexReader(conn, self.stopped)
                if not authenticate_server(reader, self.secret):
                    raise PermissionError('配对码错误')
                mode = recv_frame(reader, 16)
                if mode == b'ping':
                    send_frame(conn, b'ok')
                    with self.lock:
                        self.connection = None
                    _close_socket(conn)
                    continue
                if mode != self.mode:
                    raise PermissionError('配对码或通讯模式不匹配')
                nonce = read_exact(reader, 32)
                with self.lock:
                    self.listener = None
                    listener.close()
                conn.sendall(_server_proof(self.secret, nonce, self.split))
                return conn, peer
            except (OSError, ValueError, EOFError) as error:
                if self.stopped.is_set() or self.listener is None:
                    raise
                logger.info('拒绝实时互连配对 地址=%s: %s', peer, error)
                with self.lock:
                    self.connection = None
                _close_socket(conn)
        raise EOFError('实时互连已停止')

    def _connect_peer(self):
        self.on_status(f'正在连接 {self.peer}…')
        conn = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._register_connection(conn)
        conn.connect((self.peer, self.port))
        reader = _DuplexReader(conn, self.stopped)
        authenticate_client(reader, self.secret)
        send_frame(conn, self.mode)
        nonce = secrets.token_bytes(32)
        conn.sendall(nonce)
        if not hmac.compare_digest(read_exact(reader, 32), _server_proof(self.secret, nonce, self.split)):
            raise PermissionError('无法验证对方的配对码')
        return conn, self.peer

    def _run(self, listener):
        status = '实时互连已断开'
        try:
            while not self.stopped.is_set():
                try:
                    if self.listen and listener is None:
                        listener = self._listen()
                    conn, peer = self._accept_peer(listener) if self.listen else self._connect_peer()
                    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    self.peer = peer  # Retain the first paired IP across network interruptions.
                    self._exchange(conn, peer)
                except PermissionError:
                    raise
                except (EOFError, OSError) as error:
                    if not self.retry:
                        raise
                    logger.info('连接中断 %s', error)
                finally:
                    self._close_transport()
                    listener = None
                if not self.retry or self.stopped.is_set():
                    break
                self.on_status('已断开，2 秒后重连 · 请确认两端分轨设置一致')
                if self.stopped.wait(2):
                    break
        except EOFError:
            if self.split and not self.stopped.is_set():
                status = '分轨连接已断开，请确认两端均已启用分轨'
        except Exception as error:
            if not self.stopped.is_set():
                logger.warning('实时互连结束: %s', error)
                status = f'实时互连结束：{error}'
        finally:
            self._close_transport()
            self.on_status('实时互连已停止' if self.stopped.is_set() else status)
            self.finished.set()

    def _exchange(self, conn, peer):
        from duplex_speech import SpeechChannel
        speech = SpeechChannel()
        ending = threading.Event()
        outgoing_error = []

        def send():
            try:
                send_input_frames(conn, ending, microphone=self.microphone, device=self.input_device,
                                  playback=self.playback, application=self.application, mic_muted=self.mic_muted,
                                  split=self.split, mixer=self.mixer, speech=speech)
            except Exception as error:
                if not ending.is_set() and not self.stopped.is_set():
                    outgoing_error.append(error)
                    _shutdown_socket(conn)

        with open_live_output(self.output_device) as output:
            worker = threading.Thread(target=send, name='duplex-audio-send', daemon=True)
            self.speech = speech
            worker.start()
            try:
                self.on_status(f'实时互连已配对 · {peer}')
                play_live_frames(_DuplexReader(conn, self.stopped), output, self.stopped, self.receive_muted,
                                 split=self.split, mixer=self.mixer)
            except (OSError, EOFError):
                if not outgoing_error:
                    raise
            finally:
                speech.closed.set()
                self.speech = None
                ending.set()
                _shutdown_socket(conn)
                worker.join(timeout=NETWORK_TIMEOUT + 1)
            if outgoing_error:
                raise outgoing_error[0]
