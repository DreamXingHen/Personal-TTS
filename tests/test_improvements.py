import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
import mcp_server as m

class Improvements(unittest.TestCase):
    def test_offline_voices(self):
        with tempfile.TemporaryDirectory() as d:
            voice = Path(d)
            (voice / 'ok.wav').write_bytes(b'')
            (voice / 'ok.txt').write_text('hi', encoding='utf-8')
            (voice / 'bad.wav').write_bytes(b'')
            with patch.object(m, 'VOICE_DIR', voice), patch.object(m, 'health', return_value=None):
                result = m.tool_voices({})
            self.assertEqual(list(result['voices']), ['ok'])
            self.assertEqual(result['source'], 'local')
            self.assertEqual(len(result['skipped']), 1)

    def test_unsupported_version_returns_supported(self):
        result = m.dispatch({'id':1,'method':'initialize','params':{'protocolVersion':'1900-01-01'}})
        self.assertEqual(result['result']['protocolVersion'], m.PROTOCOL_FALLBACK)

    def test_voice_refresh_and_switch(self):
        with patch.object(m, 'health', return_value={'ready':True}), patch.object(m, '_request', return_value=(200, {}, b'{"ok":true}')) as request:
            self.assertTrue(m.tool_set_voice({'voice':'xingmeng'})['ok'])
            request.assert_called_once_with('/voice', {'voice':'xingmeng'}, timeout=30)

    def test_start_failure_is_reported_without_long_wait(self):
        child = Mock(); child.poll.return_value = 7; child.returncode = 7
        with tempfile.TemporaryDirectory() as d, patch.object(m, 'LOG_DIR', Path(d)), patch.object(m, 'SERVER', Path(d)), patch.object(m, 'require_service', return_value='python.exe'), patch.object(m, 'health', return_value=None), patch.object(m.subprocess, 'Popen', return_value=child):
            with self.assertRaisesRegex(RuntimeError, '7'):
                m.ensure_running(wait_seconds=5)

    def test_auto_names_do_not_overwrite(self):
        with tempfile.TemporaryDirectory() as d, patch.object(m, '_synth', return_value=({}, {}, b'wave', 0.0)):
            first = m.tool_speak({'text':'hi','out_dir':d})
            second = m.tool_speak({'text':'hi','out_dir':d})
            self.assertNotEqual(first['file'], second['file'])

if __name__ == '__main__': unittest.main()
