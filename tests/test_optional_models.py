import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from requirements_status import issues, require_service, WEIGHTS, MODULES


class OptionalModels(unittest.TestCase):
    def test_missing_environment_and_partial_model(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            with self.assertRaisesRegex(RuntimeError, '虚拟环境'):
                require_service(root)
            for file in WEIGHTS:
                path = root / 'models/model-base-small' / file
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'x')
            self.assertFalse(any('Qwen3' in msg for msg in issues(root)))
            path.write_bytes(b'')
            self.assertTrue(any('Qwen3' in msg for msg in issues(root)))

    def test_active_venv(self):
        from requirements_status import service_environment
        with TemporaryDirectory() as folder:
            root = Path(folder)
            env = root / '.venv'
            exe = env / 'Scripts/python.exe'
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b'x')
            self.assertIsNone(service_environment(root)[0])
            site = env / 'Lib/site-packages'
            site.mkdir(parents=True)
            for name in MODULES:
                (site / (name + '.py')).write_bytes(b'x')
            self.assertIsNone(service_environment(root)[0])
            (root / 'python.exe').write_bytes(b'x')
            (env / 'pyvenv.cfg').write_text('home = %s\n' % root, encoding='utf-8')
            self.assertEqual(service_environment(root)[0], exe)
