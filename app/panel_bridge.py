"""Bounded, authenticated loopback bridge between the panel and its stdio MCP."""
from pathlib import Path
import hmac
import json
import os
import secrets
import socket
import threading

from desktop import IDENTITY
from duplex_speech import current
from lan_audio import send_frame, recv_frame, read_exact
from preferences import save

ENDPOINT = Path(os.environ['LOCALAPPDATA']) / 'Personal-TTS' / (IDENTITY + '.json')


class Bridge:
    def __init__(self, lan, path=ENDPOINT):
        self.path, self.lan = path, lan
        self.token = secrets.token_hex(32)
        self.sock = socket.socket()
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen(2)
        self.sock.settimeout(.3)
        save(path, dict(port=self.sock.getsockname()[1], token=self.token))
        self.worker = threading.Thread(target=self._run, daemon=True, name='panel-play')
        self.worker.start()

    def _run(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            with conn:
                conn.settimeout(5)
                try:
                    if not hmac.compare_digest(read_exact(conn, 64), self.token.encode()):
                        continue
                    mode = read_exact(conn, 1)
                    identity = read_exact(conn, 32) if mode in (b'B', b'R') else None
                    channel = current(self.lan.duplex)
                    if mode == b'?':
                        send_frame(conn, b'+' + channel.identity.encode())
                        continue
                    if identity != channel.identity.encode():
                        raise ValueError('互连对象已变化，请重新播报')
                    send_frame(conn, b'+ready')
                    channel.play_wav(recv_frame(conn), both=mode == b'B')
                    send_frame(conn, b'+')
                except Exception as exc:
                    try:
                        send_frame(conn, b'-' + str(exc).encode('utf-8')[:1000])
                    except OSError:
                        pass

    def close(self):
        self.sock.close()
        self.worker.join(timeout=.5)
        self.path.unlink(missing_ok=True)


def request(identity=None, audio=None, both=False, path=ENDPOINT):
    try:
        endpoint = json.loads(path.read_text(encoding='utf-8'))
        with socket.create_connection(('127.0.0.1', endpoint['port']), timeout=3) as sock:
            sock.settimeout(620 if identity else 5)
            sock.sendall(endpoint['token'].encode())
            if identity:
                sock.sendall((b'B' if both else b'R') + identity)
                ack = recv_frame(sock, 1024)
                if ack != b'+ready':
                    raise RuntimeError(ack[1:].decode('utf-8', 'replace'))
                send_frame(sock, audio)
            else:
                sock.sendall(b'?')
            result = recv_frame(sock, 1024)
    except (OSError, KeyError, EOFError, ValueError, TypeError) as exc:
        raise ConnectionError('请打开同一目录的 Personal-TTS 面板并完成实时互连配对') from exc
    if not result.startswith(b'+'):
        raise RuntimeError(result[1:].decode('utf-8', 'replace'))
    return result[1:]
