import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import app_log

class LoggingTests(unittest.TestCase):
    def env(self, directory):
        return dict(os.environ, XINGMENG_LOG_DIR=directory, PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1',
                    PYTHONPATH=str(Path(app_log.__file__).parent))

    def test_session_overwrites_previous(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'mcp.log';path.write_text('old content',encoding='utf-8')
            code="import app_log; app_log.configure('mcp').info('new content')"
            subprocess.run([sys.executable,'-c',code],env=self.env(d),check=True,capture_output=True)
            text=path.read_text(encoding='utf-8')
            self.assertNotIn('old content',text)
            self.assertIn('new content',text)

    @unittest.skipUnless(os.name=='nt','Windows log lock')
    def test_parallel_instances_do_not_truncate_each_other(self):
        with tempfile.TemporaryDirectory() as d:
            code="import app_log,sys; app_log.configure('mcp').info('first active'); print('ready',flush=True); sys.stdin.readline()"
            proc=subprocess.Popen([sys.executable,'-c',code],env=self.env(d),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
            try:
                self.assertEqual(proc.stdout.readline().strip(),'ready')
                second="import app_log; app_log.configure('mcp').info('second active')"
                subprocess.run([sys.executable,'-c',second],env=self.env(d),check=True,capture_output=True)
                self.assertIn('first active',(Path(d)/'mcp.log').read_text(encoding='utf-8'))
                files=list(Path(d).glob('mcp-*.log'))
                self.assertEqual(len(files),1)
                self.assertIn('second active',files[0].read_text(encoding='utf-8'))
            finally:
                proc.stdin.close();proc.wait(timeout=5);proc.stdout.close();proc.stderr.close()
