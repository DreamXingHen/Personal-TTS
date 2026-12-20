"""Hidden Tk smoke test, with isolated settings and no active audio devices."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import time
import unittest
from unittest.mock import patch


class DummyHotkey:
    def __init__(self, callback):
        self.callback = callback
        self.spec = ''

    def bind(self, spec):
        from windows_input import parse_hotkey
        _, _, canonical = parse_hotkey(spec)
        self.spec = canonical
        return canonical

    def close(self):
        pass


class CommunicationPanelTests(unittest.TestCase):
    def test_modes_volume_and_saved_preferences(self):
        import tkinter as tk
        import lan_audio
        import panel
        with TemporaryDirectory() as directory, patch.dict(os.environ, XINGMENG_PORT='9880'), \
                patch.object(panel, 'OUT_DIR', Path(directory)), patch.object(panel.Panel, 'refresh'), \
                patch.object(lan_audio.LanWindow, 'load_devices'), \
                patch.object(lan_audio.LanWindow, 'refresh_local_ip'), \
                patch.object(lan_audio.LanWindow, '_stop_preview_playback'), \
                patch('dictation_panel.GlobalHotkey', DummyHotkey):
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
            tabs = [ui.main_tabs.tab(tab, 'text') for tab in ui.main_tabs.tabs()]
            self.assertIn('语音输入', tabs)
            self.assertNotIn('音频路由', tabs)
            self.assertEqual(tuple(ui.play_mode['values']), ('本机播放', '局域网播放', '互连 · 远端', '互连 · 两端'))
            ui.duplex_playback.current(2)
            ui.dictation.source_box.current(1)
            ui.dictation.change_source()
            self.assertEqual(ui.dictation.controller.source, 'remote')
            ui.dictation.hotkey_var.set('Ctrl+Shift+F8')
            ui.dictation.save_hotkey()
            self.assertEqual(ui.dictation.bound_hotkey, 'Ctrl+Shift+F8')
            ui.dictation.hotkey_var.set('F12')
            with patch.object(panel.messagebox, 'showerror') as error:
                self.assertFalse(ui.dictation.save_hotkey())
                error.assert_called_once()
            self.assertEqual(ui.dictation.bound_hotkey, 'Ctrl+Shift+F8')
            ui.dictation.hotkey_var.set('Ctrl+Shift+F8')
            with patch('environment_panel.venv_status', return_value=('missing', '尚未创建 .venv')):
                ui.show_requirements()
            self.assertIsNotNone(ui.requirements_window)
            self.assertTrue(ui.requirements_window.window.winfo_exists())
            self.assertEqual(ui.requirements_window.setup_button.cget('text'), '自动创建 .venv')
            with patch('environment_panel.messagebox.askokcancel', return_value=False) as confirm:
                ui.requirements_window.setup_button.invoke()
                confirm.assert_called_once()
            self.assertFalse(ui.requirements_window.busy)
            ui.dictation.model_error = '刚才缺少模型'
            with patch('dictation_panel.model_issues', return_value=[]), \
                    patch.object(ui.dictation.controller, 'toggle') as toggle:
                ui.dictation.toggle()
                toggle.assert_called_once()
                self.assertEqual(ui.dictation.model_error, '')
            def fake_setup(_root, *, log=None, progress=None, cancel_event=None):
                progress(None, '准备中')
                log('模拟安装完成')
                progress(100, '.venv 已就绪')
                return Path(directory) / '.venv/Scripts/python.exe'
            with patch('environment_panel.messagebox.askokcancel', return_value=True), \
                    patch('environment_panel.configure'), \
                    patch('environment_panel.messagebox.showinfo') as done, \
                    patch('environment_panel.setup_environment', side_effect=fake_setup):
                ui.requirements_window.setup_button.invoke()
                deadline = time.monotonic() + 2
                while ui.requirements_window.busy and time.monotonic() < deadline:
                    root.update()
                    time.sleep(0.01)
                self.assertFalse(ui.requirements_window.busy)
                done.assert_called_once()
            with patch('dictation_panel.main_key_down', return_value=False), patch.object(
                    ui.dictation, 'toggle') as toggle, patch.object(ui.dictation.controller, 'finish') as finish:
                ui.dictation.hold.set(True)
                ui.dictation.controller.state = 'recording'
                ui.dictation.held_key = ui.dictation.bound_hotkey
                ui.dictation.parent.after_cancel(ui.dictation.poll_id)
                ui.dictation.poll()
                finish.assert_called_once()
                toggle.assert_not_called()
                ui.dictation.controller.state = 'idle'
            ui.lan.secret.set('transient-code')
            ui.close()
            saved = (Path(directory) / 'lan_settings.json').read_text(encoding='utf-8')
            self.assertNotIn('transient-code', saved)
            audio = json.loads(saved)['duplex_audio']
            self.assertTrue(audio['split'] and audio['retry'])
            self.assertEqual(audio['mode'], 2)
            self.assertNotIn('vm_gain', audio)
            self.assertNotIn('hear_mic', audio)
            voice = json.loads((Path(directory) / 'dictation_settings.json').read_text(encoding='utf-8'))
            self.assertEqual(voice['source_label'], '远端麦克风')
            self.assertEqual(voice['hotkey'], 'Ctrl+Shift+F8')

    @staticmethod
    def destroy_window(root):
        import tkinter as tk
        try:
            root.destroy()
        except tk.TclError:
            pass
