import json
import threading
import time
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
import lan_audio
import mcp_server as mcp

def call(name, arguments):
    result = mcp.dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}})['result']
    return result, result['content'][0]['text']

class McpLanTests(unittest.TestCase):
    def tearDown(self):
        mcp.tool_lan_mic_stop({})
        mcp.tool_lan_receive_stop({})

    def test_tools_are_advertised(self):
        names = {x['name'] for x in mcp.dispatch({'jsonrpc':'2.0', 'id':1, 'method':'tools/list'})['result']['tools']}
        self.assertTrue({'lan_status','lan_receive_start','lan_receive_stop','lan_test','lan_send_wav','lan_send_tts','lan_mic_start','lan_mic_stop'} <= names)

    def test_receive_ping_and_wav_without_model(self):
        received = []
        with patch.object(lan_audio.Receiver, 'play_wav', lambda self, data: received.append(data)):
            start, text = call('lan_receive_start', {'pairing_code':'test-key', 'host':'127.0.0.1', 'port':0})
            self.assertFalse(start['isError'], text)
            port = json.loads(text)['port']
            ok, text = call('lan_test', {'ip':'127.0.0.1','port':port,'pairing_code':'test-key'})
            self.assertFalse(ok['isError'], text)
            lan_audio.send_audio('127.0.0.1', port, 'test-key', b'data')
            self.assertEqual(received, [b'data'])
            wrong, _ = call('lan_test', {'ip':'127.0.0.1','port':port,'pairing_code':'wrong'})
            self.assertTrue(wrong['isError'])

    def test_microphone_stop(self):
        def send(host, port, secret, stop, device): stop.wait(3)
        with patch.object(lan_audio, 'send_live', side_effect=send):
            result, text = call('lan_mic_start', {'ip':'127.0.0.1', 'pairing_code':'x'})
            self.assertFalse(result['isError'], text)
            self.assertTrue(mcp.tool_lan_status({})['microphone']['active'])
            result, text = call('lan_mic_stop', {})
            self.assertFalse(result['isError'], text)
            self.assertFalse(mcp.tool_lan_status({})['microphone']['active'])

    def test_wav_and_tts_send_use_same_transport(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'sample.wav'
            path.write_bytes(b'wav-data')
            with patch.object(lan_audio, 'send_audio') as send:
                result, text = call('lan_send_wav', {'ip':'192.168.1.5','pairing_code':'x','file':str(path)})
                self.assertFalse(result['isError'], text)
                send.assert_called_once_with('192.168.1.5', 18654, 'x', b'wav-data')
            with patch.object(lan_audio, 'send_audio') as send, patch.object(mcp, '_synth', return_value=({}, {}, b'wav-data', 1.0)):
                result, text = call('lan_send_tts', {'ip':'192.168.1.5','pairing_code':'x','text':'hello'})
                self.assertFalse(result['isError'], text)
                send.assert_called_once_with('192.168.1.5', 18654, 'x', b'wav-data')

    def test_rejects_non_lan_destination(self):
        result, _ = call('lan_test', {'ip':'8.8.8.8','pairing_code':'x'})
        self.assertTrue(result['isError'])

if __name__ == '__main__': unittest.main()
