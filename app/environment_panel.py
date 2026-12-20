"""Environment and model window with automatic .venv setup."""
from queue import Empty, SimpleQueue
import threading
import tkinter as tk
from tkinter import ttk, messagebox
import webbrowser

from environment_setup import ROOT, SetupCancelled, setup_environment, venv_status
from requirements_status import issues
from app_log import LOG_DIR, configure

BG, FIELD, FG, DIM, EDGE = '#0f1220', '#111525', '#e8e9f3', '#a6aec6', '#323b58'
FONT = ('Microsoft YaHei UI', 9)


class EnvironmentWindow:
    def __init__(self, panel):
        self.panel = panel
        self.root = panel.root
        self.busy = False
        self.cancel_event = None
        self.worker = None
        self.events = SimpleQueue()
        self.poll_id = None
        self.window = tk.Toplevel(self.root)
        self.window.title('环境与模型')
        self.window.transient(self.root)
        self.window.configure(bg=BG)
        self.window.protocol('WM_DELETE_WINDOW', self.on_close)
        self.status = tk.StringVar()
        self.progress_text = tk.StringVar(value='等待操作')
        self.progress_value = tk.DoubleVar(value=0)

        ttk.Label(self.window, textvariable=self.status, justify='left', wraplength=600,
                  font=FONT).pack(fill='x', padx=20, pady=(18, 12))
        progress_row = ttk.Frame(self.window)
        progress_row.pack(fill='x', padx=20, pady=(0, 6))
        self.progress = ttk.Progressbar(progress_row, mode='determinate', maximum=100,
                                        variable=self.progress_value)
        self.progress.pack(side='left', fill='x', expand=True)
        ttk.Label(progress_row, textvariable=self.progress_text, style='Muted.TLabel',
                  width=34).pack(side='left', padx=(10, 0))

        log_frame = ttk.Frame(self.window)
        log_frame.pack(fill='both', expand=True, padx=20, pady=(0, 10))
        scroll = ttk.Scrollbar(log_frame, orient='vertical')
        self.log = tk.Text(log_frame, height=8, width=72, bg=FIELD, fg=FG, relief='flat',
                           font=('Consolas', 9), wrap='word', state='disabled',
                           highlightthickness=1, highlightbackground=EDGE, padx=8, pady=6,
                           yscrollcommand=scroll.set)
        scroll.configure(command=self.log.yview)
        scroll.pack(side='right', fill='y')
        self.log.pack(side='left', fill='both', expand=True)

        row = ttk.Frame(self.window)
        row.pack(fill='x', padx=16, pady=(0, 16))
        self.setup_button = ttk.Button(row, text='自动创建 .venv', command=self.start_setup,
                                       style='Primary.TButton')
        self.setup_button.pack(side='left', padx=4)
        self.stop_button = ttk.Button(row, text='停止', command=self.cancel, state='disabled')
        self.stop_button.pack(side='left', padx=4)
        ttk.Button(row, text='重新检测', command=self.refresh).pack(side='left', padx=4)
        ttk.Button(row, text='打开模型目录', command=self.open_models).pack(side='left', padx=4)
        ttk.Button(row, text='打开日志目录', command=self.open_logs).pack(side='left', padx=4)
        ttk.Button(row, text='Python 官网', command=self.open_python).pack(side='right', padx=4)
        self.refresh()
        self.poll_id = self.window.after(50, self._poll)

    def refresh(self):
        missing = issues()
        from dictation import model_issues
        voice_missing = model_issues()
        state, detail = venv_status(ROOT)
        synthesis = '\n'.join(missing) if missing else '语音合成依赖和模型文件均已找到。'
        voice = '\n'.join(voice_missing) if voice_missing else '中英文语音输入模型已找到。'
        self.status.set(
            '局域网收发、实时互连、快捷键和录音不依赖 .venv。\n\n'
            '运行环境：%s\n合成：%s\n语音输入：%s\n\n'
            '模型操作与 TTS 相同：将模型 ZIP 解压或复制到软件目录的 models 文件夹。' %
            (detail, synthesis, voice)
        )
        if self.busy:
            self.setup_button.configure(state='disabled', text='正在准备环境…')
        elif state == 'ready':
            self.setup_button.configure(state='normal', text='校验并修复 .venv')
        elif state == 'incomplete':
            self.setup_button.configure(state='normal', text='修复 .venv')
        elif state == 'broken':
            self.setup_button.configure(state='normal', text='重建 .venv')
        else:
            self.setup_button.configure(state='normal', text='自动创建 .venv')

    def append_log(self, message):
        if not self._exists():
            return
        self.log.configure(state='normal')
        self.log.insert('end', str(message) + '\n')
        lines = int(self.log.index('end-1c').split('.')[0])
        if lines > 500:
            self.log.delete('1.0', '%d.0' % (lines - 450))
        self.log.see('end')
        self.log.configure(state='disabled')

    def _post(self, callback, *args):
        self.events.put((callback, args))

    def _poll(self):
        while True:
            try:
                callback, args = self.events.get_nowait()
            except Empty:
                break
            try:
                callback(*args)
            except tk.TclError:
                pass
        if self._exists():
            self.poll_id = self.window.after(50, self._poll)

    def _thread_log(self, message):
        self._post(self.append_log, message)

    def _thread_progress(self, percent, message):
        self._post(self.update_progress, percent, message)

    def update_progress(self, percent, message):
        if not self._exists():
            return
        self.progress_text.set(message or '')
        if percent is None:
            self.progress.stop()
            self.progress.configure(mode='indeterminate')
            self.progress.start(12)
        else:
            self.progress.stop()
            self.progress.configure(mode='determinate')
            self.progress_value.set(max(0, min(100, float(percent))))

    def start_setup(self):
        if self.busy:
            return
        confirmed = messagebox.askokcancel(
            '自动创建 .venv',
            '将自动准备语音合成和语音输入所需的运行环境：\n\n'
            '1. 本机没有官方 Python 3.13 x64 时，从 python.org 下载约 30 MB 安装包，'
            '并安装到软件目录的 runtime\\python313，不修改系统 PATH。\n'
            '2. 创建 .venv，并从 PyPI 安装 requirements-tts.txt 中的依赖，预计占用 300–400 MB。\n'
            '3. 重建时旧环境保存在 .setup 目录，不会清空模型或音色。\n'
            '局域网、实时互连、快捷键和录音不依赖 .venv。\n\n继续吗？',
            parent=self.window,
        )
        if not confirmed:
            return
        self.busy = True
        self.cancel_event = threading.Event()
        self.setup_button.configure(state='disabled', text='正在准备环境…')
        self.stop_button.configure(state='normal')
        self.log.configure(state='normal')
        self.log.delete('1.0', 'end')
        self.log.configure(state='disabled')
        self.append_log('开始自动准备 .venv')
        self.update_progress(None, '检测 Python 3.13 x64…')
        self.worker = threading.Thread(target=self._run_setup, name='environment-setup', daemon=True)
        self.worker.start()

    def _run_setup(self):
        logger = configure('environment', 'xingmeng.environment')
        def record(message):
            logger.info('%s', message)
            self._thread_log(message)
        try:
            setup_environment(ROOT, log=record, progress=self._thread_progress,
                              cancel_event=self.cancel_event)
        except SetupCancelled:
            logger.info('已停止环境准备')
            self._post(self._finished, False, '', True)
        except Exception as exc:
            logger.exception('环境准备失败')
            self._post(self._finished, False, str(exc), False)
        else:
            self._post(self._finished, True, '', False)

    def _finished(self, ok, error, cancelled):
        if not self._exists():
            return
        self.busy = False
        self.stop_button.configure(state='disabled')
        self.progress.stop()
        if ok:
            self.progress.configure(mode='determinate')
            self.progress_value.set(100)
            self.progress_text.set('.venv 已就绪')
            self.append_log('环境准备完成')
            self.refresh()
            dictation = getattr(self.panel, 'dictation', None)
            if dictation:
                dictation.refresh_model()
            self.panel.refresh(False)
            messagebox.showinfo('自动创建 .venv', '运行环境已准备完成。将所需模型解压到 models 后即可使用。',
                                parent=self.window)
        elif cancelled:
            self.progress_text.set('已停止')
            self.append_log('已停止环境准备')
            self.refresh()
        else:
            self.progress_text.set('准备失败')
            self.append_log('失败：' + error)
            self.refresh()
            messagebox.showerror('自动创建 .venv', error, parent=self.window)

    def cancel(self):
        if self.busy and self.cancel_event is not None:
            self.cancel_event.set()
            self.stop_button.configure(state='disabled')
            self.progress_text.set('正在停止…')
            self.append_log('正在停止环境准备。如 Windows 正在安装 Python，将等待本次安装完成。')

    def on_close(self):
        if self.busy:
            if not messagebox.askyesno('环境准备', '环境准备仍在进行，停止并关闭吗？', parent=self.window):
                return
            self.cancel()
            self.window.after(150, self._close_when_idle)
            return
        self.close_now()

    def _close_when_idle(self):
        if self._exists():
            if self.busy:
                self.window.after(150, self._close_when_idle)
            else:
                self.close_now()

    def close_now(self):
        if self.busy and self.cancel_event is not None:
            self.cancel_event.set()
            if self.worker is not None and self.worker.is_alive():
                self.worker.join(timeout=2)
        if self.poll_id is not None:
            try:
                self.window.after_cancel(self.poll_id)
            except tk.TclError:
                pass
            self.poll_id = None
        if self._exists():
            self.window.destroy()
        if getattr(self.panel, 'requirements_window', None) is self:
            self.panel.requirements_window = None

    def _exists(self):
        try:
            return bool(self.window.winfo_exists())
        except tk.TclError:
            return False

    def open_models(self):
        self.panel.open_dir(ROOT / 'models')

    def open_logs(self):
        self.panel.open_dir(LOG_DIR)

    def open_python(self):
        webbrowser.open('https://www.python.org/downloads/windows/')
