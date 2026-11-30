import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
import lan_audio
import mcp_server

class StdioConcurrencyTests(unittest.TestCase):
    def test_audio_import_does_not_hang_while_stdin_is_idle(self):
        code = "import lan_audio,mcp_server; exec('def playback(self, data):\\n import numpy\\n'); lan_audio.Receiver.play_wav=playback; mcp_server.main()"
        env = dict(os.environ, PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1')
        p = subprocess.Popen([sys.executable, '-c', code], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True, encoding='utf-8', env=env)
        output = queue.Queue()
        def read():
            for line in p.stdout: output.put(json.loads(line))
        threading.Thread(target=read, daemon=True).start()
        def send(i, name, args):
            p.stdin.write(json.dumps({'jsonrpc':'2.0','id':i,'method':'tools/call','params':{'name':name,'arguments':args}})+'\n'); p.stdin.flush()
        try:
            send(1, 'lan_receive_start', {'host':'127.0.0.1','port':0,'pairing_code':'test-code'})
            start = output.get(timeout=10)
            self.assertFalse(start['result']['isError'])
            port = json.loads(start['result']['content'][0]['text'])['port']
            with tempfile.TemporaryDirectory() as d:
                wav = Path(d) / 'sample.wav'; wav.write_bytes(b'test')
                send(2, 'lan_send_wav', {'ip':'127.0.0.1','port':port,'pairing_code':'test-code','file':str(wav)})
                result = output.get(timeout=10)
                self.assertEqual(result['id'], 2)
                self.assertFalse(result['result']['isError'])
        finally:
            p.stdin.close()
            try: p.wait(timeout=5)
            except subprocess.TimeoutExpired: p.kill(); p.wait()
            p.stdout.close()

    def test_long_send_does_not_block_status(self):
        entered, release = threading.Event(), threading.Event()
        def playback(data):
            entered.set()
            if not release.wait(8): raise TimeoutError('test timed out')
        receiver = lan_audio.Receiver('127.0.0.1', 0, 'test-code', on_audio=playback)
        receiver.start()
        env = dict(os.environ, PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1')
        process = subprocess.Popen([sys.executable, str(Path(mcp_server.__file__))],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   text=True, encoding='utf-8', env=env)
        output = queue.Queue()
        def read_lines():
            for line in process.stdout:
                output.put(json.loads(line))
        threading.Thread(target=read_lines, daemon=True).start()
        def send(payload):
            process.stdin.write(json.dumps(payload) + '\n'); process.stdin.flush()
        try:
            with tempfile.TemporaryDirectory() as d:
                wav = Path(d) / 'sample.wav'; wav.write_bytes(b'test')
                send({'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'lan_send_wav','arguments':{'ip':'127.0.0.1','port':receiver.port,'pairing_code':'test-code','file':str(wav)}}})
                self.assertTrue(entered.wait(5))
                send({'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'lan_status','arguments':{}}})
                self.assertEqual(output.get(timeout=3)['id'], 2)
                release.set()
                self.assertEqual(output.get(timeout=5)['id'], 1)
        finally:
            release.set(); receiver.stop(); process.stdin.close()
            process.wait(timeout=10)
            process.stdout.close()

if __name__ == '__main__': unittest.main()
