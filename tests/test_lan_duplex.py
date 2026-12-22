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

from lan_audio import BLOCK, LanWindow, Receiver, authenticate_server, read_exact, recv_frame, send_live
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

    def session(self, device, *, listen=False, port=0, secret='test code', microphone=True, **options):
        session = DuplexSession(listen=listen, peer='127.0.0.1', port=port, secret=secret,
                                microphone=microphone, playback='', application='',
                                input_device=device, output_device=device, on_status=self.states[device].append, **options)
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

    def test_tts_reuses_connected_pair_without_starting_a_microphone(self):
        import io
        import wave
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from panel_bridge import Bridge, request
        import mcp_server
        host = self.session(1, listen=True, microphone=False)
        self.session(2, port=host.port)
        self.expect_frame(2, SILENCE)
        audio = io.BytesIO()
        with wave.open(audio, 'wb') as out:
            out.setparams((1, 2, 24000, 0, 'NONE', ''))
            out.writeframes(self.sent[1][:BLOCK])
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'bridge.json'
            bridge = Bridge(SimpleNamespace(duplex=host), path)
            try:
                def local(*args, **kwargs):
                    return request(*args, **kwargs, path=path)
                with patch('panel_bridge.request', local), patch.object(
                        mcp_server, '_synth', return_value=({}, {}, audio.getvalue(), 1)):
                    result = mcp_server.tool_play({'target': 'remote', 'text': '测试'})
                    self.assertTrue(result['sent_to_peer'])
                    self.assertFalse(result['played_on_host'])
                self.expect_frame(2, self.sent[1])
                with self.assertRaisesRegex(RuntimeError, '对象已变化'):
                    local(b'0' * 32, audio.getvalue())
                host.stop()
                with self.assertRaises(RuntimeError):
                    local()
            finally:
                bridge.close()
            self.assertFalse(path.exists())

    def test_both_plays_the_same_frames_locally(self):
        from duplex_speech import SpeechChannel
        channel = SpeechChannel()
        received = []
        with patch('sounddevice.RawOutputStream') as output:
            output.return_value.__enter__.return_value.write.side_effect = lambda data: received.append(
                (data, channel.pull()))
            channel.play([self.sent[1][:3], self.sent[1][3:]], 48000, both=True)
        self.assertEqual(received, [(self.sent[1], self.sent[1])])

    def test_duplex_stream_merges_only_into_playback_track(self):
        from duplex_speech import SpeechChannel
        from lan_duplex import send_input_frames
        channel = SpeechChannel()
        channel.push(self.sent[2])
        stop = threading.Event()
        with patch('lan_duplex.send_frame', side_effect=lambda *_: stop.set()) as send:
            send_input_frames(None, stop, microphone=True, device=1, playback='', application='',
                              speech=channel, split=True)
        self.assertEqual(send.call_args.args[1], self.sent[1] + self.sent[2])

    def test_ping_keeps_waiting_slot_and_reconnects_after_drop(self):
        from lan_audio import connect
        host = self.session(1, listen=True, retry=True)
        with connect('127.0.0.1', host.port, 'test code', 'ping') as connection:
            self.assertEqual(recv_frame(connection), b'ok')
        self.output.assert_not_called()
        guest = self.session(2, port=host.port)
        self.expect_frame(1, self.sent[2])
        self.stop_session(guest)
        end = time.monotonic() + 5
        while time.monotonic() < end and host.listener is None:
            time.sleep(.05)
        self.assertIsNotNone(host.listener)
        self.session(2, port=host.port, microphone=False)
        self.expect_frame(1, SILENCE)
        self.assertEqual(host.peer, '127.0.0.1')

    def test_split_duplex_writes_distinct_tracks_and_plays_mix(self):
        from contextlib import nullcontext
        tracks = Queue()
        with patch('lan_audio.publisher', side_effect=lambda: nullcontext(tracks.put)):
            host = self.session(1, listen=True, split=True)
            guest = self.session(2, port=host.port, split=True)
            self.expect_frame(1, self.sent[2])
            self.expect_frame(2, self.sent[1])
            data = tracks.get(timeout=2)
            self.assertIn(data[:FRAME_BYTES], self.sent.values())
            self.assertEqual(data[FRAME_BYTES:], SILENCE)
            self.stop_session(guest)

    def test_split_taps_remote_microphone_and_keeps_local_mix(self):
        from contextlib import nullcontext
        from audio_tracks import Mixer
        left, right = Mixer(), Mixer()
        left_tap, right_tap = [], []
        left.remote_microphone_listener = left_tap.append
        right.remote_microphone_listener = right_tap.append
        with patch('lan_audio.publisher', side_effect=lambda: nullcontext(lambda _: None)):
            host = self.session(1, listen=True, split=True, mixer=left)
            guest = self.session(2, port=host.port, split=True, mixer=right)
            self.expect_frame(1, self.sent[2])
            self.expect_frame(2, self.sent[1])
            self.assertTrue(left_tap)
            self.assertTrue(right_tap)
            self.assertEqual(left_tap[0], self.sent[2])
            self.assertEqual(right_tap[0], self.sent[1])
            self.stop_session(guest)

    def test_split_gains_do_not_wrap(self):
        from audio_tracks import Mixer
        mixer = Mixer()
        mixer.gains = [0, 50, 150]
        self.assertEqual(mixer.adjust(self.sent[1], 0), SILENCE)
        self.assertEqual(mixer.adjust(self.sent[2], 1), self.sent[1])
        self.assertEqual(mixer.adjust(struct.pack('<h', -30000), 2), struct.pack('<h', -32768))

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
        window.duplex_audio = {}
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

    def test_one_way_sender_uses_existing_receiver_and_can_mute_only_the_microphone(self):
        receiver = Receiver('127.0.0.1', 0, 'test code', output_device=2)
        self.enterContext(patch('lan_audio.open_live_output', self.output))
        capture = self.enterContext(patch('lan_duplex.PlaybackCapture'))
        capture.return_value.__enter__.return_value.read.return_value = self.sent[2]
        receiver.start()
        self.addCleanup(receiver.stop)
        for source, microphone in [('application', False), ('system', True), ('', True)]:
            with self.subTest(source=source):
                stop = threading.Event()
                muted = threading.Event()
                worker = threading.Thread(target=send_live, args=('127.0.0.1', receiver.port, 'test code', stop, 1),
                                          kwargs=dict(microphone=microphone, playback=source,
                                                      application='game.exe', mic_muted=muted))
                worker.start()
                try:
                    playback = self.sent[2] if source else SILENCE
                    voice = self.sent[1] if microphone else SILENCE
                    self.expect_frame(2, mix_audio(voice, playback))
                    if source:
                        capture.assert_called_with(source, 'game.exe')
                    if microphone:
                        muted.set()
                        self.expect_frame(2, playback)
                        muted.clear()
                        self.expect_frame(2, mix_audio(voice, playback))
                finally:
                    stop.set()
                    worker.join(3)
                    self.assertFalse(worker.is_alive())

    def test_send_requires_an_audio_source_and_valid_application(self):
        with patch('lan_audio.connect') as connect:
            with self.assertRaisesRegex(ValueError, '麦克风'):
                send_live('127.0.0.1', 0, 'test', threading.Event(), microphone=False)
            with self.assertRaisesRegex(ValueError, '软件音源'):
                send_live('127.0.0.1', 0, 'test', threading.Event(), playback='application')
            connect.assert_not_called()

    def test_stop_leaves_socket_close_to_network_thread(self):
        # Hold accept open so that stop() runs while Winsock is using the handle.
        waiting = threading.Event()
        release = threading.Event()
        listener = Mock()
        listener.getsockname.return_value = ('127.0.0.1', 18654)
        def accept():
            waiting.set()
            release.wait(2)
            raise TimeoutError
        listener.accept.side_effect = accept
        with patch('lan_duplex.socket.socket', return_value=listener):
            host = self.session(1, listen=True)
            try:
                self.assertTrue(waiting.wait(2))
                host.stop()
                listener.close.assert_not_called()
            finally:
                release.set()
                self.assertTrue(host.finished.wait(3))
            listener.close.assert_called_once_with()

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
