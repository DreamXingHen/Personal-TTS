import io
import threading
import time
import types
import unittest
from unittest.mock import patch
import lan_audio
import panel

class StreamAckTests(unittest.TestCase):
    def setUp(self):
        self.receiver=lan_audio.Receiver('127.0.0.1',0,'secret')
        self.receiver.start()
        self.target=('127.0.0.1',self.receiver.port,'secret')

    def tearDown(self): self.receiver.stop()

    def test_sender_waits_for_playback_completion(self):
        finished=threading.Event()
        def play(conn):
            self.assertTrue(lan_audio.recv_frame(conn,1920))
            self.assertEqual(lan_audio.recv_frame(conn,1920),b'')
            time.sleep(.2); finished.set()
        self.receiver.play_live=play
        panel.send_stream_to_lan(io.BytesIO(bytes(100)),self.target,24000)
        self.assertTrue(finished.is_set())

    def test_delayed_receiver_error_is_reported(self):
        def play(conn):
            time.sleep(.15)
            raise RuntimeError('device unavailable')
        self.receiver.play_live=play
        with self.assertRaisesRegex(RuntimeError, 'device unavailable'):
            panel.send_stream_to_lan(io.BytesIO(bytes(100)),self.target,24000)

    def test_previous_sender_mode_is_still_supported(self):
        received=threading.Event()
        def play(conn):
            self.assertEqual(lan_audio.recv_frame(conn,1920),b'old')
            self.assertEqual(lan_audio.recv_frame(conn,1920),b'')
            received.set()
        self.receiver.play_live=play
        with lan_audio.connect(*self.target,'live') as sock:
            lan_audio.send_frame(sock,b'old');lan_audio.send_frame(sock,b'')
        self.assertTrue(received.wait(2))

    def test_new_sender_rejects_unconfirmed_legacy_receiver(self):
        # A legacy receiver closes after reading an unknown mode without an ACK.
        legacy=self.receiver
        def no_ack(conn,addr):
            with conn:
                conn.settimeout(5)
                nonce=bytes(32);conn.sendall(nonce)
                lan_audio.read_exact(conn,32);conn.sendall(b'Y')
                lan_audio.recv_frame(conn,16)
                while lan_audio.recv_frame(conn,1920): pass
            with legacy.lock: legacy.clients.discard(conn)
            legacy.slot.release()
        legacy.handle=no_ack
        with self.assertRaisesRegex(RuntimeError,'未确认播放'):
            panel.send_stream_to_lan(io.BytesIO(bytes(100)),self.target,24000)
