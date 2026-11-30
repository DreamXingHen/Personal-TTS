import concurrent.futures
import socket
import threading
import time
import unittest
import lan_audio

class StreamWaitTests(unittest.TestCase):
    def setUp(self):
        self.entered = threading.Event()
        self.received = []
        self.lock = threading.Lock()
        self.receiver = lan_audio.Receiver('127.0.0.1', 0, 'test')
        def play(conn):
            with self.lock:
                self.received.append(('timeout', conn.gettimeout()))
                if len(self.received) >= 2: self.entered.set()
            while True:
                data = lan_audio.recv_frame(conn, 1920)
                if not data: return
                with self.lock: self.received.append(('data', data))
        self.receiver.play_live = play
        self.receiver.start()

    def tearDown(self): self.receiver.stop()

    def test_both_live_modes_survive_eleven_second_generation_gap(self):
        target = ('127.0.0.1', self.receiver.port, 'test')
        with lan_audio.connect(*target, 'live') as legacy, lan_audio.connect(*target, 'live_ack') as confirmed:
            self.assertTrue(self.entered.wait(3))
            time.sleep(11)
            lan_audio.send_frame(legacy, b'old')
            lan_audio.send_frame(legacy, b'')
            lan_audio.send_frame(confirmed, b'new')
            lan_audio.send_frame(confirmed, b'')
            confirmed.settimeout(5)
            self.assertEqual(lan_audio.recv_frame(confirmed, 32), b'ok')
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                with self.lock:
                    if ('data', b'old') in self.received and ('data', b'new') in self.received: break
                time.sleep(.02)
            self.assertIn(('data', b'old'), self.received)
            self.assertIn(('data', b'new'), self.received)
            self.assertEqual([value for kind, value in self.received if kind == 'timeout'], [None, None])

    def test_stopping_receiver_closes_idle_connection(self):
        with lan_audio.connect('127.0.0.1', self.receiver.port, 'test', 'live_ack') as sock:
            deadline = time.monotonic() + 2
            while not self.received and time.monotonic() < deadline: time.sleep(.02)
            self.assertTrue(self.received)
            self.receiver.stop()
            sock.settimeout(3)
            try: result = sock.recv(1)
            except (ConnectionError, OSError): result = b''
            self.assertEqual(result, b'')
