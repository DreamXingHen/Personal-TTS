"""Hidden Tk smoke test, with isolated settings and no active audio devices."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import unittest
from unittest.mock import patch


class CommunicationPanelTests(unittest.TestCase):
    def test_modes_volume_and_saved_preferences(self):
        import tkinter as tk
        import lan_audio
        import panel
        with TemporaryDirectory() as directory, patch.dict(os.environ, XINGMENG_PORT='9880'), \
                patch.object(panel, 'OUT_DIR', Path(directory)), patch.object(panel.Panel, 'refresh'), \
                patch.object(lan_audio.LanWindow, 'load_devices'), \
                patch.object(lan_audio.LanWindow, 'refresh_local_ip'), \
                patch.object(lan_audio.LanWindow, '_stop_preview_playback'):
            root = tk.Tk()
            root.withdraw()
            self.addCleanup(self.destroy_window, root)
            ui = panel.Panel(root)
            with patch.object(panel, 'VOICE_DIR', Path(directory)), \
                    patch.object(panel.messagebox, 'askyesno', return_value=False) as prompt, \
                    patch.object(ui, 'async_call') as start:
                ui.do_start()
                prompt.assert_called_once()
                start.assert_not_called()
            for mode in range(3):
                ui.communication_mode.current(mode)
                ui.update_duplex_options()
                self.assertEqual(bool(ui.retry_check.winfo_manager()), mode == 2)
                self.assertEqual(bool(ui.duplex_options.winfo_manager()), mode != 0)
                self.assertTrue(ui.communication_stop.instate(['disabled']))
            ui.split.set(True)
            ui.retry.set(True)
            ui.update_duplex_options()
            self.assertIn('一对一', ui.route_hint.cget('text'))
            ui.level_controls[0].set(75)
            self.assertEqual(ui.lan.mixer.gains, [75, 100, 100])
            ui.reset_levels()
            self.assertEqual(ui.lan.mixer.gains, [100, 100, 100])
            ui.lan.secret.set('transient-code')
            ui.close()
            saved = (Path(directory) / 'lan_settings.json').read_text(encoding='utf-8')
            self.assertNotIn('transient-code', saved)
            audio = json.loads(saved)['duplex_audio']
            self.assertTrue(audio['split'] and audio['retry'])
            self.assertEqual(audio['mode'], 2)

    @staticmethod
    def destroy_window(root):
        import tkinter as tk
        try:
            root.destroy()
        except tk.TclError:
            pass
