import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

import desktop
import preferences


class DesktopTests(unittest.TestCase):
    def test_second_instance_wakes_first_once(self):
        name = uuid4().hex
        first = desktop.Instance(name)
        self.addCleanup(first.close)
        self.assertTrue(first.primary)
        self.assertFalse(desktop.Instance(name).primary)
        self.assertTrue(first.requested())
        self.assertFalse(first.requested())

    def test_corrupt_preferences_preserved(self):
        with TemporaryDirectory() as folder, patch.object(preferences, 'warnings', []):
            path = Path(folder) / 'prefs.json'
            path.write_bytes(b'invalid')
            self.assertEqual(preferences.load(path), {})
            self.assertEqual(next(path.parent.glob('*.broken-*')).read_bytes(), b'invalid')
            preferences.save(path, {'hold': True})
            self.assertTrue(preferences.load(path)['hold'])

    def test_device_refresh_waits_for_streams(self):
        from lan_audio import LanWindow
        lan = LanWindow.__new__(LanWindow)
        lan.can_rescan = lambda: True
        lan.duplex = lan.live_stop = lan.receiver = None
        from types import SimpleNamespace
        receiver = SimpleNamespace(clients={1})
        lan.draining = [receiver]
        self.assertFalse(lan.ready_for_devices())
        receiver.clients.clear()
        self.assertTrue(lan.ready_for_devices())
        lan.duplex = object()
        self.assertFalse(lan.ready_for_devices())

    def test_startup_does_not_write_when_disabled(self):
        with patch.object(desktop, 'startup_enabled', return_value=False), patch.object(
                desktop.winreg, 'CreateKeyEx') as write:
            desktop.set_startup(False)
            write.assert_not_called()
