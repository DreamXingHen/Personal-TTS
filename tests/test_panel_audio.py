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
            self.assertEqual(json.loads(saved)['duplex_audio']['pairing_code'], 'transient-code')
            audio = json.loads(saved)['duplex_audio']
            self.assertTrue(audio['split'] and audio['retry'])
            self.assertEqual(audio['mode'], 2)
            self.assertNotIn('vm_gain', audio)
            self.assertNotIn('hear_mic', audio)
            voice = json.loads((Path(directory) / 'dictation_settings.json').read_text(encoding='utf-8'))
            self.assertEqual(voice['source_label'], '远端麦克风')
            self.assertEqual(voice['hotkey'], 'Ctrl+Shift+F8')

    def open_panel(self, directory):
        import tkinter as tk
        import lan_audio
        import panel
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(self.destroy_window, root)
        def devices(lan):
            lan.inputs = [(2, 'A'), (4, 'B')]
            lan.outputs = [(5, 'C')]
            lan.restore_devices()
        with patch.dict(os.environ, XINGMENG_PORT='9880'), patch.object(panel, 'OUT_DIR', directory), \
                patch.object(panel.Panel, 'refresh'), patch.object(lan_audio.LanWindow, 'load_devices', devices), \
                patch.object(lan_audio.LanWindow, 'refresh_local_ip'), \
                patch('panel.scan_local_voices', return_value=(['one', 'two'], [])), \
                patch('dictation_panel.GlobalHotkey', DummyHotkey):
            return panel.Panel(root)

    def test_header_keeps_button_order_after_settings(self):
        ui = self.open_panel(Path(self.enterContext(TemporaryDirectory())))
        header = ui.settings_button.master
        original = header.pack_slaves()
        self.assertLess(original.index(ui.settings_button), original.index(ui.tray_button))
        for _ in range(3):
            ui.settings_button.invoke()
            self.assertNotIn(ui.settings_button, header.pack_slaves())
            ui.back_button.invoke()
            self.assertEqual(header.pack_slaves(), original)
        with patch('lan_audio.LanWindow._stop_preview_playback'):
            ui.close()

    def test_editor_counter_and_brand(self):
        ui = self.open_panel(Path(self.enterContext(TemporaryDirectory())))
        self.assertIsNotNone(ui.mark)
        ui.text.insert('1.0', '你好 TTS')
        ui.root.update()
        self.assertEqual(ui.counter['text'], '6 字')
        ui.text.delete('1.0', 'end')
        ui.root.update()
        self.assertEqual(ui.counter['text'], '0 字')
        with patch('lan_audio.LanWindow._stop_preview_playback'):
            ui.close()

    def test_reopen_three_profiles_and_start_only_last_mode(self):
        from unittest.mock import Mock
        from threading import Event
        import panel
        path = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch('lan_audio.LanWindow._stop_preview_playback'))
        ui = self.open_panel(path)
        self.assertFalse(ui.auto_tts.get() or ui.lan.auto_lan.get())
        for i in range(3):
            ui.communication_mode.current(i)
            ui.update_duplex_options()
            if i:
                self.assertEqual(ui.lan.secret.get(), 'code-' + str(i - 1))
            ui.lan.secret.set('code-' + str(i))
            ui.lan.host.set(f'192.168.1.{i + 1}')
            ui.lan.port.set(str(18000 + i))
            ui.lan.input.current(i)
            ui.level_controls[0].set(60 + i)
            ui.duplex_playback.current(i)
            ui.duplex_mic.set(i != 1)
            ui.split.set(i == 2)
        ui.duplex_role.current(1)
        ui.lan.duplex_audio.update(mic_muted=True, receive_muted=True)
        ui.retry.set(True)
        ui.lan.auto_lan.set(True)
        ui.auto_tts.set(True)
        ui.voice.current(1)
        ui.play_mode.current(3)
        ui.synthesis_mode.current(1)
        ui.main_tabs.select(1)
        ui.settings.select(2)
        ui.text.insert('1.0', 'not persisted')
        ui.close()

        ui = self.open_panel(path)
        self.assertEqual(ui.voice.get(), 'two')
        self.assertEqual(ui.text.get('1.0', 'end').strip(), '')
        self.assertEqual((ui.play_mode.current(), ui.synthesis_mode.current()), (3, 1))
        self.assertEqual((ui.main_tabs.index('current'), ui.settings.index('current')), (1, 2))
        self.assertEqual(ui.communication_mode.current(), 2)
        self.assertTrue(ui.split.get() and ui.retry.get())
        session = Mock(mic_muted=Event(), receive_muted=Event())
        def check_before_start():
            self.assertTrue(session.mic_muted.is_set())
            self.assertTrue(session.receive_muted.is_set())
        session.start.side_effect = check_before_start
        with patch('lan_duplex.DuplexSession', return_value=session) as ctor, patch('panel_bridge.Bridge'):
            ui.root.update_idletasks()
            ctor.assert_called_once()
            session.start.assert_called_once()
            self.assertEqual(ctor.call_args.kwargs['secret'], 'code-2')
            self.assertFalse(ctor.call_args.kwargs['listen'])
            self.assertEqual(ctor.call_args.kwargs['input_device'], 4)
            self.assertEqual(ctor.call_args.kwargs['playback'], 'system')
        ui.lan.duplex = None
        with patch.object(panel, 'issues', return_value=[]), patch.object(ui, 'do_start') as start:
            ui.apply(None)
            ui.apply(None)
            start.assert_called_once_with(automatic=True)
        for i in (0, 2, 1):
            ui.communication_mode.current(i)
            ui.update_duplex_options()
            self.assertEqual(ui.lan.port.get(), str(18000 + i))
            self.assertEqual(ui.lan.secret.get(), 'code-' + str(i))
            self.assertEqual(ui.lan.host.get(), f'192.168.1.{i + 1}')
            self.assertEqual(ui.lan.input.current(), i)
            self.assertEqual(ui.lan.mixer.gains[0], 60 + i)
            self.assertEqual(ui.duplex_mic.get(), i != 1)
            self.assertEqual(ui.duplex_playback.current(), i)
        ui.lan.secret.set('')
        ui.close()
        ui = self.open_panel(path)
        with patch.object(ui, 'start_communication') as start:
            ui.root.update_idletasks()
            start.assert_not_called()
        self.assertIn('配对码', ui.lan.status.get())
        self.assertEqual(ui.lan.secret.get(), '')
        with patch.object(panel.messagebox, 'askyesno', return_value=True), patch('desktop.set_startup'):
            ui.reset_preferences()
        ui.close()
        self.assertNotIn('code-', (path / 'lan_settings.json').read_text(encoding='utf-8'))
        self.assertFalse(json.loads((path / 'lan_settings.json').read_text())['auto_lan'])

    def test_auto_model_skips_online_and_missing_files(self):
        path = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch('lan_audio.LanWindow._stop_preview_playback'))
        (path / 'panel_settings.json').write_text('{"auto_tts":true}')
        ui = self.open_panel(path)
        with patch('panel.issues', return_value=['缺少模型']), patch.object(ui, 'show_requirements') as show, \
                patch('panel.scan_local_voices', return_value=(['one'], [])), patch.object(ui, 'async_call') as run:
            ui.apply(None)
            self.assertIn('已跳过', ui.status.cget('text'))
            show.assert_not_called()
            run.assert_not_called()
        ui.close()
        ui = self.open_panel(path)
        with patch.object(ui, 'do_start') as start:
            ui.apply({'ready': True, 'voices': ['one']})
            ui.apply(None)
            start.assert_not_called()
        ui.close()

    def test_lan_start_does_not_require_tts_and_send_stays_muted(self):
        import panel
        import preferences
        from threading import Event
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch('lan_audio.LanWindow._stop_preview_playback'))
        preferences.save(folder / 'panel_settings.json', {'auto_tts': True})
        settings = folder / 'lan_settings.json'
        profile = dict(host='127.0.0.1', port='18654', pairing_code='test', mic_muted=True)
        preferences.save_modes(settings, 1, {1: profile}, True)
        ui = self.open_panel(folder)
        sent = Event()
        def send(*args, **kwargs):
            if kwargs['mic_muted'].is_set():
                sent.set()
        with patch('lan_audio.send_live', side_effect=send), patch('panel.scan_local_voices', return_value=([], [])), \
                patch.object(panel.messagebox, 'askyesno') as prompt, patch.object(ui, 'async_call') as start:
            ui.root.update_idletasks()
            ui.apply(None)
            self.assertTrue(sent.wait(2))
            prompt.assert_not_called()
            start.assert_not_called()
        ui.close()
        preferences.save_modes(settings, 0, {0: profile}, True)
        ui = self.open_panel(folder)
        with patch.object(ui.lan, 'start_receive') as receive:
            ui.root.update_idletasks()
            receive.assert_called_once()
        ui.close()

    def test_requested_model_starts_once_with_selected_voice(self):
        import panel
        import preferences
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch('lan_audio.LanWindow._stop_preview_playback'))
        preferences.save(folder / 'panel_settings.json', {'auto_tts': True, 'voice': 'two'})
        ui = self.open_panel(folder)
        with patch('panel.scan_local_voices', return_value=(['one', 'two'], [])), \
                patch.object(panel, 'issues', return_value=[]), patch.object(panel, 'start_service') as start, \
                patch.object(ui, 'async_call', side_effect=lambda fn, done, quiet: fn()):
            ui.apply(None)
            ui.apply(None)
            start.assert_called_once_with('two')
        ui.close()

    def test_legacy_profile_and_disabled_autostart(self):
        import preferences
        path = Path(self.enterContext(TemporaryDirectory())) / 'lan_settings.json'
        preferences.save(path, dict(host='10.0.0.1', port='18654', duplex_audio=dict(mode=1, split=True)))
        mode, profiles, auto = preferences.load_modes(path)
        self.assertEqual(mode, 1)
        self.assertEqual(profiles[mode]['host'], '10.0.0.1')
        self.assertTrue(profiles[mode]['split'])
        self.assertFalse(auto)
        self.assertEqual(profiles[mode]['pairing_code'], '')

    @staticmethod
    def destroy_window(root):
        import tkinter as tk
        try:
            root.destroy()
        except tk.TclError:
            pass
