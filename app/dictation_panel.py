"""Tk controls and non-activating overlay for local speech-to-text input."""
from pathlib import Path
from queue import Empty, SimpleQueue
import preferences
from windows_input import main_key_down
import tkinter as tk
from tkinter import ttk, messagebox

from dictation import DictationController, MODEL_DIR, MODEL_NAME, model_issues
from windows_input import GlobalHotkey, HotkeyError, parse_hotkey, pressed_modifiers, show_without_activation

DEFAULT_HOTKEY = 'Ctrl+Alt+Space'
SOURCE_LABELS = {'本机麦克风': 'local', '远端麦克风': 'remote'}


class HotkeyCaptureDialog(tk.Toplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.title('录制快捷键')
        self.configure(bg='#181c2e')
        self.resizable(False, False)
        self.transient(parent)
        self.result = None
        self.note = tk.StringVar(value='请按下 Ctrl / Alt / Shift 加一个按键。Esc 取消。')
        tk.Label(self, textvariable=self.note, bg='#181c2e', fg='#e8e9f3',
                 font=('Microsoft YaHei UI', 10), padx=24, pady=22).pack()
        self.bind('<KeyPress>', self.capture)
        self.protocol('WM_DELETE_WINDOW', self.destroy)
        self.after(20, self.focus_force)
        self.grab_set()

    @staticmethod
    def key_name(event):
        names = {
            'space': 'Space', 'Return': 'Enter', 'Escape': 'Escape', 'Tab': 'Tab',
            'BackSpace': 'Backspace', 'Delete': 'Delete', 'Insert': 'Insert',
            'Home': 'Home', 'End': 'End', 'Prior': 'PageUp', 'Next': 'PageDown',
            'Left': 'Left', 'Right': 'Right', 'Up': 'Up', 'Down': 'Down',
        }
        if event.keysym in names:
            return names[event.keysym]
        if event.keysym.startswith('F') and event.keysym[1:].isdigit():
            return event.keysym.upper()
        if len(event.keysym) == 1:
            return event.keysym.upper() if event.keysym.isalnum() else event.keysym
        return ''

    def capture(self, event):
        if event.keysym.startswith(('Control_', 'Alt_', 'Shift_', 'Win_', 'Super_', 'Meta_')):
            self.note.set('已按下修饰键，继续按最终按键…')
            return
        modifiers = pressed_modifiers()
        if event.keysym == 'Escape' and not modifiers:
            self.destroy()
            return
        key = self.key_name(event)
        if not key:
            self.note.set('这个按键不受支持，请换一个组合。')
            return
        spec = '+'.join(modifiers + [key])
        try:
            _, _, canonical = parse_hotkey(spec)
        except HotkeyError as exc:
            self.note.set(str(exc))
            return
        self.result = canonical
        self.destroy()


class DictationOverlay:
    def __init__(self, root, hotkey, on_cancel=None, on_close=None):
        self.root = root
        self.on_cancel = on_cancel
        self.on_close = on_close
        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.attributes('-topmost', True)
        self.window.configure(bg='#5459cc')
        frame = tk.Frame(self.window, bg='#181c2e', padx=14, pady=10,
                         highlightbackground='#5459cc', highlightthickness=1)
        frame.pack(fill='both', expand=True, padx=1, pady=1)
        top = tk.Frame(frame, bg='#181c2e')
        top.pack(fill='x')
        self.title = tk.Label(top, bg='#181c2e', fg='#e8e9f3', font=('Microsoft YaHei UI', 10, 'bold'))
        self.title.pack(side='left')
        self.timer = tk.Label(top, bg='#181c2e', fg='#a6aec6', font=('Consolas', 9))
        self.timer.pack(side='right')
        self.meter = ttk.Progressbar(frame, maximum=32768, length=250)
        self.meter.pack(fill='x', pady=(8, 5))
        bottom = tk.Frame(frame, bg='#181c2e')
        bottom.pack(fill='x')
        self.hint = tk.Label(bottom, text=('松开 %s 结束' if hold else '再按 %s 结束') % hotkey, bg='#181c2e', fg='#a6aec6',
                             font=('Microsoft YaHei UI', 8))
        self.hint.pack(side='left')
        if on_cancel:
            ttk.Button(bottom, text='取消', command=self.cancel).pack(side='right')
        self.close_id = None
        self.window.update_idletasks()
        width = max(300, self.window.winfo_reqwidth())
        height = max(108, self.window.winfo_reqheight())
        x = max(0, (self.window.winfo_screenwidth() - width) // 2)
        y = max(0, self.window.winfo_screenheight() - height - 90)
        self.window.geometry('%dx%d+%d+%d' % (width, height, x, y))
        show_without_activation(self.window)

    def recording(self, hotkey, hold=False):
        self._cancel_close()
        self.title.configure(text='正在聆听')
        self.hint.configure(text=('松开 %s 结束' if hold else '再按 %s 结束') % hotkey)
        self.meter.configure(value=0)
        self.timer.configure(text='00:00')
        self._show()

    def transcribing(self):
        self._cancel_close()
        self.title.configure(text='正在转录')
        self.hint.configure(text='正在本地识别，请稍候…')
        self.meter.configure(value=0)
        self.timer.configure(text='')
        self._show()

    def update_level(self, level, elapsed):
        self.meter['value'] = level
        self.timer.configure(text='%02d:%02d' % (int(elapsed) // 60, int(elapsed) % 60))

    def result(self, message, duration=1500):
        self._cancel_close()
        self.title.configure(text=message)
        self.hint.configure(text='Personal-TTS 语音输入')
        self.meter.configure(value=0)
        self.timer.configure(text='')
        self._show()
        self.close_id = self.window.after(duration, self.close)

    def _show(self):
        if self.window.winfo_exists():
            show_without_activation(self.window)

    def _cancel_close(self):
        if self.close_id is not None:
            try:
                self.window.after_cancel(self.close_id)
            except tk.TclError:
                pass
            self.close_id = None

    def cancel(self):
        if self.on_cancel:
            self.on_cancel()
        self.close()

    def close(self):
        callback, self.on_close = self.on_close, None
        self._cancel_close()
        if self.window is not None and self.window.winfo_exists():
            self.window.destroy()
        if callback:
            callback(self)


class DictationPanel:
    def __init__(self, panel, parent, settings_path):
        self.panel = panel
        self.parent = parent
        self.root = panel.root
        self.lan = panel.lan
        self.settings_path = Path(settings_path)
        self.overlay = None
        self.hotkey_events = SimpleQueue()
        self.model_error = ''
        self.bound_hotkey = ''
        saved = preferences.load(self.settings_path)
        self.hold = tk.BooleanVar(value=saved.get('hold') is True)
        self.resident = tk.BooleanVar(value=saved.get('resident') is True)
        self.loading = False
        self.held_key = None
        self.hotkey_var = tk.StringVar(value=saved.get('hotkey') or DEFAULT_HOTKEY)
        self.source_var = tk.StringVar(value=saved.get('source_label', '本机麦克风'))
        if self.source_var.get() not in SOURCE_LABELS:
            self.source_var.set('本机麦克风')
        self.status_var = tk.StringVar(value='待命。点击任意文本框后按全局快捷键开始。')
        self.model_var = tk.StringVar()
        self.source_hint = tk.StringVar()
        self.hotkey = GlobalHotkey(self._hotkey_triggered)
        self.controller = DictationController(
            self.root, self.lan,
            device_provider=lambda: self.lan.selected_device(self.lan.input, self.lan.inputs),
            remote_ready=lambda: bool(self.lan.split and (self.lan.duplex or self.lan.receiver)),
            on_state=self._state_changed,
            on_result=self._result_ready,
        )
        self.controller.set_source(SOURCE_LABELS[self.source_var.get()])
        self._build(parent)
        self._last_device = self.lan.input.get()
        self.update_source_hint()
        self.refresh_model()
        self.apply_hotkey(self.hotkey_var.get(), initial=True)
        self.poll_id = parent.after(50, self.poll)

    def _build(self, parent):
        ttk.Label(parent, text='全局语音输入', font=('Microsoft YaHei UI', 12, 'bold')).pack(anchor='w')
        ttk.Label(parent, text='选中文本框后按快捷键。默认再按一次结束，也可以选择按住说话。',
                  style='Muted.TLabel', wraplength=580).pack(anchor='w', pady=(3, 12))
        row = ttk.Frame(parent)
        row.pack(fill='x', pady=(0, 9))
        ttk.Label(row, text='全局快捷键').pack(side='left')
        self.hotkey_entry = ttk.Entry(row, textvariable=self.hotkey_var, width=22)
        self.hotkey_entry.pack(side='left', padx=(8, 6))
        self.panel.button(row, '录制按键', self.record_hotkey).pack(side='left', padx=2)
        self.panel.button(row, '保存快捷键', self.save_hotkey).pack(side='left', padx=2)
        row = ttk.Frame(parent)
        row.pack(fill='x', pady=(0, 9))
        self.hold_box = ttk.Checkbutton(row, text='按住说话', variable=self.hold, command=self.save_settings)
        self.hold_box.pack(side='right')
        ttk.Label(row, text='录音来源').pack(side='left')
        self.source_box = ttk.Combobox(row, textvariable=self.source_var, state='readonly', width=14,
                                       values=list(SOURCE_LABELS))
        self.source_box.pack(side='left', padx=(8, 10))
        self.source_box.bind('<<ComboboxSelected>>', self.change_source)
        ttk.Label(row, textvariable=self.source_hint, style='Muted.TLabel', wraplength=390).pack(side='left', fill='x')
        ttk.Label(parent, textvariable=self.model_var, wraplength=580).pack(anchor='w', pady=(4, 7))
        row = ttk.Frame(parent)
        row.pack(fill='x', pady=(0, 12))
        self.panel.button(row, '重新检测模型', self.refresh_model).pack(side='left')
        self.resident_box = ttk.Checkbutton(row, text='转录模型常驻', variable=self.resident, command=self.change_resident)
        self.resident_box.pack(side='left', padx=6)
        self.panel.button(row, '准备运行环境', self.panel.show_requirements).pack(side='left')
        self.panel.button(row, '打开模型目录', lambda: self.panel.open_dir(MODEL_DIR.parent)).pack(side='left')
        ttk.Separator(parent).pack(fill='x', pady=(0, 10))
        ttk.Label(parent, textvariable=self.status_var, wraplength=580,
                  foreground='#e8e9f3').pack(anchor='w')
        ttk.Label(parent, text=(
            '本机来源使用「设置 → 通讯设置」中选择的麦克风。远端来源读取实时互连的远端麦克风分轨，'
            '需要先启动「实时互连」或「接收」并勾选「双端分轨」。\n'
            '管理员窗口和安全控件可能阻止自动输入，此时文字会复制到剪贴板，可手动粘贴。'),
            style='Muted.TLabel', wraplength=580, justify='left').pack(anchor='w', pady=(14, 0))

    def save_settings(self):
        try:
            self.settings_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                'hotkey': self.bound_hotkey or self.hotkey_var.get().strip(),
                'source_label': self.source_var.get(),
                'hold': self.hold.get(), 'resident': self.resident.get(),
            }
            preferences.save(self.settings_path, payload)
        except OSError as exc:
            self.status_var.set('保存设置失败：' + str(exc))

    def _hotkey_triggered(self):
        self.hotkey_events.put(True)

    def poll(self):
        try:
            self.hotkey_events.get_nowait()
        except Empty:
            triggered = False
        else:
            triggered = True
        if triggered and self.loading:
            self.notify('转录模型加载中，请稍后再试')
        if triggered and not self.loading:
            if not self.hold.get():
                self.toggle()
            elif self.controller.state == 'idle':
                self.toggle()
                if self.controller.state == 'recording':
                    self.held_key = self.bound_hotkey
        if self.held_key and not main_key_down(self.held_key):
            self.held_key = None
            self.controller.finish()
        self.controller.auto_stop_if_needed()
        if self.overlay and self.controller.state == 'recording':
            self.overlay.update_level(self.controller.buffer.level(), self.controller.buffer.elapsed())
        device = self.lan.input.get()
        if device != self._last_device:
            self._last_device = device
            self.update_source_hint()
        try:
            self.poll_id = self.parent.after(50, self.poll)
        except tk.TclError:
            pass

    def toggle(self):
        if self.controller.state == 'idle' and self.model_error:
            # The user may have copied a model in while the panel was open.
            self.refresh_model()
            if self.model_error:
                self.notify(self.model_error)
                return
        if not self.loading:
            self.controller.toggle()

    def _state_changed(self, state):
        if state != 'recording':
            self.held_key = None
        for box in (self.resident_box, self.hold_box):
            box.configure(state='normal' if state == 'idle' else 'disabled')
        if hasattr(self, 'source_box'):
            self.source_box.configure(state='readonly' if state == 'idle' else 'disabled')
        if state == 'recording':
            self._ensure_overlay()
            self.overlay.recording(self.bound_hotkey or self.hotkey_var.get(), self.hold.get())
            self.status_var.set('松开主键结束。' if self.hold.get() else f'再按一次 {self.bound_hotkey} 结束。')
        elif state == 'transcribing':
            self._ensure_overlay()
            self.overlay.transcribing()
            self.status_var.set('正在本地转录…')

    def _result_ready(self, text, status, detail):
        if status == 'inserted':
            message = '已输入'
            self.status_var.set('已输入 %d 个字符。' % len(text))
        elif status == 'focus_changed':
            self._copy_text(text)
            message = '焦点已切换，文字已复制'
            self.status_var.set('开始时的窗口已失去焦点，文字已复制到剪贴板。')
        elif status == 'blocked':
            self._copy_text(text)
            message = '无法自动输入，已复制文字'
            self.status_var.set((detail + '。文字已复制到剪贴板。').strip())
        else:
            message = '未识别到文字' if status == 'empty' else '语音输入失败'
            self.status_var.set(detail or '没有识别到清晰语音。')
        if self.overlay:
            self.overlay.result(message, 1500 if status == 'inserted' else 2200)
        else:
            self.notify(message)

    def _ensure_overlay(self):
        if self.overlay and self.overlay.window.winfo_exists():
            return
        self.overlay = DictationOverlay(
            self.root, self.bound_hotkey or self.hotkey_var.get(), on_cancel=self.cancel_recording,
            on_close=self._overlay_closed)

    def _overlay_closed(self, overlay=None):
        if overlay is None or self.overlay is overlay:
            self.overlay = None

    def cancel_recording(self):
        self.controller.cancel()
        self.status_var.set('已取消语音输入。')

    def notify(self, message):
        self.status_var.set(message)
        if self.overlay:
            self.overlay.close()
        overlay = DictationOverlay(self.root, self.bound_hotkey or self.hotkey_var.get(),
                                   on_close=self._overlay_closed)
        self.overlay = overlay
        overlay.result(message, 2200)

    def _copy_text(self, text):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update_idletasks()
        except tk.TclError:
            pass

    def record_hotkey(self):
        dialog = HotkeyCaptureDialog(self.root)
        self.root.wait_window(dialog)
        if dialog.result:
            self.hotkey_var.set(dialog.result)
            if self.apply_hotkey(dialog.result):
                self.save_settings()

    def save_hotkey(self):
        if self.apply_hotkey(self.hotkey_var.get()):
            self.save_settings()

    def apply_hotkey(self, value, initial=False):
        previous = self.hotkey.spec
        try:
            canonical = self.hotkey.bind(value)
        except HotkeyError as exc:
            if previous:
                try:
                    self.hotkey.bind(previous)
                except HotkeyError:
                    pass
            self.bound_hotkey = self.hotkey.spec
            self.status_var.set('快捷键未启用：' + str(exc))
            if not initial:
                messagebox.showerror('语音输入', str(exc), parent=self.root)
            return False
        self.bound_hotkey = canonical
        self.hotkey_var.set(canonical)
        self.status_var.set('快捷键已启用：%s' % canonical)
        return True

    def change_source(self, _event=None):
        self.controller.set_source(SOURCE_LABELS[self.source_var.get()])
        self.update_source_hint()
        self.save_settings()

    def update_source_hint(self):
        if SOURCE_LABELS[self.source_var.get()] == 'local':
            device = self.lan.input.get() or '系统默认'
            self.source_hint.set('当前本机设备：' + device)
        else:
            self.source_hint.set('需要实时互连/接收并开启双端分轨')

    def refresh_model(self):
        problems = model_issues()
        self.model_error = '；'.join(problems)
        if self.model_error:
            self.model_var.set('语音输入状态：' + self.model_error)
        else:
            if self.loading:
                return
            loaded = self.controller.resident and self.controller.recognizer is not None
            self.model_var.set(f'{MODEL_NAME} · ' + ('已常驻' if loaded else '按需加载，用后释放'))
            if self.resident.get() and not self.controller.recognizer and not self.loading:
                self.preload_model()

    def change_resident(self):
        self.save_settings()
        if not self.resident.get():
            self.controller.resident = False
            self.controller.release_model()
        self.refresh_model()

    def preload_model(self):
        problems = model_issues()
        self.model_error = '；'.join(problems)
        if problems:
            self.refresh_model()
            self.panel.show_requirements()
            return
        self.loading = True
        self.controller.resident = True
        self.resident_box.configure(state='disabled')
        self.model_var.set('语音输入模型：正在加载…')
        def done(ok, error):
            self.loading = False
            self.resident_box.configure(state='normal')
            if ok:
                self.model_var.set('语音输入模型：已加载，保持常驻')
                self.status_var.set('中英文转录模型已就绪。')
            else:
                self.model_var.set('语音输入模型加载失败：' + error)
        self.controller.prepare_async(done)

    def close(self):
        self.save_settings()
        try:
            self.parent.after_cancel(self.poll_id)
        except tk.TclError:
            pass
        self.hotkey.close()
        self.controller.close()
        if self.overlay:
            self.overlay.close()
