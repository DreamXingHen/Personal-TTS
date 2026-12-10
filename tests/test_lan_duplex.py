from contextlib import contextmanager
from pathlib import Path
from queue import Empty, Queue
import socket
import struct
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

from lan_audio import BLOCK, LanWindow, authenticate_server, read_exact, recv_frame
from lan_duplex import DuplexSession, FRAME_BYTES, MODE, SILENCE, mix_audio, playback_applications


class DuplexTests(unittest.TestCase):
    def setUp(self):
        self.received = {1: Queue(), 2: Queue()}
        self.states = {1: [], 2: []}
        self.sent = {device: struct.pack('<h', device * 1000) * BLOCK for device in self.received}

        @contextmanager
        def input_stream(device):
            class Input:
                def read(self, frames):
                    time.sleep(0.01)
                    return self.frame, False

            stream = Input()
            stream.frame = self.sent[device]
            yield stream

        @contextmanager
        def output_stream(device):
            class Output:
                write = self.received[device].put

            yield Output()

        self.enterContext(patch('lan_duplex.open_live_input', side_effect=input_stream))
        self.output = self.enterContext(patch('lan_duplex.open_live_output', side_effect=output_stream))

    def session(self, device, *, listen=False, port=0, secret='test code', microphone=True):
        session = DuplexSession(listen=listen, peer='127.0.0.1', port=port, secret=secret,
                                microphone=microphone, playback='', application='',
                                input_device=device, output_device=device, on_status=self.states[device].append)
        session.start()
        self.addCleanup(self.stop_session, session)
        return session

    def stop_session(self, session):
        session.stop()
        self.assertTrue(session.finished.wait(3))

    def expect_frame(self, device, expected):
        limit = time.monotonic() + 3
        while time.monotonic() < limit:
            if self.received[device].get(timeout=3) == expected:
                return
        self.fail(f'Device {device} did not receive the expected frame')

    def test_wrong_code_then_duplex_one_peer_mute_disconnect_and_restart(self):
        host = self.session(1, listen=True)
        wrong = self.session(2, port=host.port, secret='wrong code')
        self.assertTrue(wrong.finished.wait(3))
        self.assertIn('配对码', self.states[2][-1])
        self.assertFalse(host.finished.is_set())
        self.output.assert_not_called()

        guest = self.session(2, port=host.port)
        self.expect_frame(1, self.sent[2])
        self.expect_frame(2, self.sent[1])
        with self.assertRaises(OSError):
            socket.create_connection(('127.0.0.1', host.port), timeout=1).close()

        host.mic_muted.set()
        self.expect_frame(2, SILENCE)
        self.expect_frame(1, self.sent[2])
        host.mic_muted.clear()
        self.expect_frame(2, self.sent[1])

        self.stop_session(guest)
        self.assertTrue(host.finished.wait(3))
        again = self.session(1, listen=True, port=host.port)
        self.stop_session(again)

    def test_guest_requires_remote_proof_before_opening_audio(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen(1)
            listener.settimeout(3)
            guest = self.session(2, port=listener.getsockname()[1])
            conn, _ = listener.accept()
            with conn:
                conn.settimeout(3)
                self.assertTrue(authenticate_server(conn, 'test code'))
                self.assertEqual(recv_frame(conn, 16), MODE)
                read_exact(conn, 32)
                conn.sendall(bytes(32))
            self.assertTrue(guest.finished.wait(3))
            self.assertIn('无法验证', self.states[2][-1])
            self.output.assert_not_called()

    def test_waiting_side_can_start_again_after_ending_a_call(self):
        host = self.session(1, listen=True)
        guest = self.session(2, port=host.port)
        self.expect_frame(1, self.sent[2])
        self.stop_session(host)
        self.assertTrue(guest.finished.wait(3))
        again = self.session(1, listen=True, port=host.port)
        self.stop_session(again)

    def test_stop_playback_mutes_inbound_audio_and_preserves_outbound_audio(self):
        host = self.session(1, listen=True)
        self.session(2, port=host.port)
        self.expect_frame(1, self.sent[2])
        self.expect_frame(2, self.sent[1])

        window = LanWindow.__new__(LanWindow)
        window.duplex = host
        window.playback_button = Mock()
        window.status = Mock()
        with patch.object(window, '_stop_preview_playback'):
            window.toggle_playback()
        window.playback_button.configure.assert_called_with(text='恢复播放')
        self.assertTrue(host.receive_muted.is_set())
        for queue in self.received.values():
            with queue.mutex:
                queue.queue.clear()
        self.expect_frame(2, self.sent[1])
        with self.assertRaises(Empty):
            self.received[1].get(timeout=0.15)

        window.toggle_playback()
        window.playback_button.configure.assert_called_with(text='停止播放')
        self.expect_frame(1, self.sent[2])

    def test_application_picker_excludes_own_executable_when_listed_by_pid(self):
        own = Path(sys.executable).name
        other = 'game.exe [PID 43] · 游戏'
        stdout = f'{own} [PID 42]\n{other}\n'.encode('utf-8')
        with patch('lan_duplex.subprocess.run', return_value=Mock(returncode=0, stdout=stdout)):
            self.assertEqual(playback_applications(), [other])

    def test_stop_interrupts_pending_pairing(self):
        host = self.session(1, listen=True)
        with socket.create_connection(('127.0.0.1', host.port), timeout=2) as peer:
            self.assertEqual(len(read_exact(peer, 32)), 32)
            self.stop_session(host)
            self.assertEqual(peer.recv(1), b'')
        self.output.assert_not_called()

    def test_mix_clips_instead_of_wrapping_and_passes_single_source(self):
        positive = struct.pack('<h', 25000) * BLOCK
        negative = struct.pack('<h', -25000) * BLOCK
        self.assertEqual(mix_audio(SILENCE, positive), positive)
        self.assertEqual(mix_audio(negative, SILENCE), negative)
        self.assertEqual(mix_audio(positive, positive), struct.pack('<h', 32767) * BLOCK)
        self.assertEqual(mix_audio(negative, negative), struct.pack('<h', -32768) * BLOCK)
        self.assertEqual(len(mix_audio(positive, negative)), FRAME_BYTES)
