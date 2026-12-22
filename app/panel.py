#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Personal-TTS控制面板。"""
import ctypes
import desktop
from appearance import BG, FIELD, FG, DIM, EDGE, ACCENT, configure_appearance
import preferences
from playback_marker import speaking
from ctypes import wintypes
import json
import os
import socket
import subprocess
import sys
import threading
import time
import logging
import urllib.error
import urllib.request
from pathlib import Path
from requirements_status import issues, require_service, allowed_executables
import tkinter as tk
from tkinter import messagebox, ttk, filedialog

APP_DIR = Path(__file__).resolve().parent
ROOT = APP_DIR.parent
SERVER = APP_DIR / 'server.py'
BIN_DIR = APP_DIR / 'qwen3_tts_gguf' / 'inference' / 'bin'
from app_log import LOG_DIR, configure, component_suffix
OUT_DIR = ROOT / 'out'
VOICE_DIR = ROOT / 'voice'
PORT = int(os.environ.get('XINGMENG_PORT', '9880'))
BASE = 'http://127.0.0.1:%d' % PORT

DUPLEX_PLAYBACK_SOURCES = ('', 'application', 'system')


def scan_local_voices(directory):
    found, skipped = [], []
    for wav in sorted(directory.glob('*.wav')):
        txt = wav.with_suffix('.txt')
        try:
            if not txt.exists():
                skipped.append('%s（缺少同名 TXT）' % wav.name)
            elif not txt.read_text(encoding='utf-8-sig').strip():
                skipped.append('%s（内容为空）' % txt.name)
            else:
                found.append(wav.stem)
        except (OSError, UnicodeError):
            skipped.append('%s（无法读取，请使用 UTF-8 编码）' % txt.name)
    return found, skipped

def usable_port(port):
    sock = socket.socket()
    try:
        sock.bind(('127.0.0.1', port))
        return True
    except OSError:
        return False
    finally:
        sock.close()

def send_stream_to_lan(response, target, rate):
    import lan_audio
    import numpy as np
    if rate not in (24000, 48000):
        raise ValueError('不支持的音频采样率：%s' % rate)
    factor = 48000 // rate
    read_bytes = 1920 // factor
    with lan_audio.connect(*target, 'live_ack') as sock:
        sock.settimeout(10)
        carry = b''
        sent = False
        while True:
            chunk = response.read(read_bytes)
            if not chunk: break
            chunk = carry + chunk
            size = len(chunk) - len(chunk) % 2
            if size:
                samples = np.frombuffer(chunk[:size], dtype='<i2')
                lan_audio.send_frame(sock, samples.repeat(factor).astype('<i2', copy=False).tobytes())
                sent = True
            carry = chunk[size:]
        if carry: raise ValueError('音频流数据不完整')
        if not sent: raise ValueError('没有收到生成的音频')
        lan_audio.send_frame(sock, b'')
        sock.settimeout(660)
        try:
            answer = lan_audio.recv_frame(sock, 1024).decode('utf-8', 'replace')
        except (EOFError, ConnectionError) as exc:
            raise RuntimeError('接收端未确认播放，请确认接收端已更新并检查设备') from exc
        if answer != 'ok':
            raise RuntimeError('接收端播放失败：' + answer.removeprefix('error:'))

def http_json(path, payload=None, timeout=5):
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(BASE + path, data=data, headers={'Content-Type': 'application/json; charset=utf-8'}, method='GET' if data is None else 'POST')
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode('utf-8'))

def get_health():
    try:
        info = http_json('/health', timeout=2)
        return info if info.get('service') == 'xingmeng-tts' else None
    except Exception:
        return None

def find_server_pid():
    out = subprocess.run(['netstat', '-ano', '-p', 'tcp'], capture_output=True, text=True, errors='replace', timeout=8, creationflags=subprocess.CREATE_NO_WINDOW, check=True).stdout
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[0].upper() == 'TCP' and parts[1].rsplit(':', 1)[-1] == str(PORT) and parts[3].upper() == 'LISTENING' and parts[4].isdigit():
            return int(parts[4])
    return None

def start_service(voice=None):
    if get_health():
        return '服务已运行'
    if find_server_pid():
        raise RuntimeError('端口 %d 已被其他程序占用，请查看日志或检查端口。' % PORT)
    env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8', PYTHONUNBUFFERED='1', XINGMENG_PORT=str(PORT))
    if voice and not env.get('XINGMENG_VOICE'):
        env['XINGMENG_VOICE'] = voice
    env['PATH'] = str(BIN_DIR) + os.pathsep + env.get('PATH', '')
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with open(LOG_DIR / ('panel-model%s.log' % component_suffix('panel')), 'wb') as logf:
        proc = subprocess.Popen([str(require_service()), str(SERVER)], cwd=str(APP_DIR), env=env, stdin=subprocess.DEVNULL, stdout=logf, stderr=logf, creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True)
    for _ in range(120):
        if proc.poll() is not None:
            raise RuntimeError('服务启动失败（退出码 %s）。端口可能被占用或被 Windows 保留，请查看日志。' % proc.returncode)
        if get_health():
            return '服务已就绪'
        time.sleep(1)
    raise RuntimeError('等待服务就绪超时，请查看日志。')

def stop_service():
    info = get_health()
    if not info or not isinstance(info.get('pid'), int):
        raise RuntimeError('未能确认服务身份，未停止任何进程。旧版服务请通过原启动窗口关闭。')
    pid = info['pid']
    if find_server_pid() != pid:
        raise RuntimeError('服务进程与监听端口不一致，未停止任何进程。')
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x1000 | 0x0001, False, pid)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buf))
        if not kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        if os.path.normcase(os.path.realpath(buf.value)) not in {os.path.normcase(os.path.realpath(p)) for p in allowed_executables()}:
            raise RuntimeError('服务进程的程序路径不匹配，未停止任何进程。')
        if not kernel.TerminateProcess(handle, 0):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(handle)
    return '已发送停止命令'

class Panel:
    def __init__(self, root):
        self.root = root
        self.tray = self.bridge = None
        self.tray_timer = self.health_timer = self.lan_start_timer = None
        self.general_path = OUT_DIR / 'panel_settings.json'
        saved_panel = preferences.load(self.general_path)
        self.minimized = tk.BooleanVar(value=saved_panel.get('minimized') is True)
        self.auto_tts = tk.BooleanVar(value=saved_panel.get('auto_tts') is True)
        self.pending_tts = self.auto_tts.get()
        self.startup = tk.BooleanVar(value=desktop.startup_enabled())
        self.busy = False
        self.ready = False
        self.service_online = False
        self.awaiting_health = True
        self.health_check_id = 0
        self.last_error = None
        self.requirements_window = None
        self.offline_voices, self.skipped_voices = scan_local_voices(VOICE_DIR)
        global PORT, BASE
        self.port_fallback = False
        if 'XINGMENG_PORT' not in os.environ and not get_health() and not usable_port(PORT) and not find_server_pid():
            PORT, BASE = 19880, 'http://127.0.0.1:19880'
            self.port_fallback = True
        root.title('Personal-TTS')
        root.configure(bg=BG)
        # Tk's font scaling and window dimensions use different units.
        scale = max(1., float(root.tk.call('tk', 'scaling')) * .75)
        width = min(root.winfo_screenwidth() - 32, max(710, round(520 * scale)))
        height = min(root.winfo_screenheight() - 100, round(550 + 270 * (scale - 1)))
        saved_width, saved_height = saved_panel.get('width'), saved_panel.get('height')
        width_limit = max(width, root.winfo_screenwidth() - 32)
        height_limit = max(height, root.winfo_screenheight() - 80)
        w = saved_width if type(saved_width) is int else max(840, width)
        h = saved_height if type(saved_height) is int else max(580, height)
        root.geometry(f'{min(width_limit, max(width, w))}x{min(height_limit, max(height, h))}')
        root.minsize(width, height)
        configure_appearance(root)

        assets = ROOT / 'assets'
        try:
            self.mark = tk.PhotoImage(master=root, file=str(assets / 'mark.png'))
        except tk.TclError:
            self.mark = None
        if self.mark:
            root.iconphoto(True, self.mark)
            root.iconphoto(False, self.mark)

        header = tk.Frame(root, bg=BG)
        header.pack(fill='x', padx=20, pady=(14, 9))
        self.back_button = self.button(header, '← 返回', self.show_main)
        if self.mark:
            tk.Label(header, image=self.mark, bg=BG, bd=0).pack(side='left', padx=(0, 9))
        self.title_label = tk.Label(header, text='Personal-TTS', bg=BG, fg=FG,
                                    font=('Microsoft YaHei UI', 16, 'bold'))
        self.title_label.pack(side='left')
        self.settings_button = self.button(header, '设置', self.show_settings)
        self.tray_button = self.button(header, '收至托盘', self.hide)
        self.tray_button.pack(side='right', padx=(0, 6))
        self.button(header, '环境与模型', self.show_requirements).pack(side='right', padx=6)

        for widget in header.winfo_children():
            if isinstance(widget, ttk.Button):
                widget.configure(style='Header.TButton')

        body = tk.Frame(root, bg=BG)
        body.pack(fill='both', expand=True, padx=20, pady=(0, 16))
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)

        self.main_tabs = ttk.Notebook(body)
        tts = ttk.Frame(self.main_tabs, padding=18)
        lan = ttk.Frame(self.main_tabs, padding=18)
        dictation = ttk.Frame(self.main_tabs, padding=18)
        self.main_tabs.add(tts, text='语音合成')
        self.main_tabs.add(lan, text='局域网通讯')
        self.main_tabs.add(dictation, text='语音输入')

        self.settings = ttk.Notebook(body)
        voice_settings = ttk.Frame(self.settings, padding=18)
        lan_settings = ttk.Frame(self.settings)
        self.settings.add(voice_settings, text='语音设置')
        self.settings.add(lan_settings, text='通讯设置')
        general = ttk.Frame(self.settings, padding=18)
        self.settings.add(general, text='通用与关于')
        ttk.Label(general, text=f'Personal-TTS  {desktop.VERSION}   ·   Apache-2.0').pack(anchor='w', pady=10)
        import lan_audio
        self.lan = lan_audio.LanWindow(lan_settings, OUT_DIR)
        for label, var in (
            ('登录 Windows 时启动', self.startup),
            ('启动后收至托盘', self.minimized),
            ('打开面板时自动启动 TTS 模型', self.auto_tts),
            ('打开面板时自动启动局域网通讯', self.lan.auto_lan),
        ):
            ttk.Checkbutton(general, text=label, variable=var, command=self.save_general).pack(anchor='w', pady=5)
        ttk.Label(general, text='自动通讯使用上次的模式和音源，可能发送麦克风或软件声音。仅在可信局域网开启。'
                  '\n配对码明文保存在 out/lan_settings.json，请勿分享该文件。关闭面板不停止独立合成服务。',
                  wraplength=620, style='Muted.TLabel').pack(anchor='w', pady=10)
        self.button(general, '恢复默认设置', self.reset_preferences).pack(anchor='w')

        row = ttk.Frame(voice_settings)
        row.pack(fill='x', pady=(0, 14))
        ttk.Label(row, text='参考音色').pack(side='left')
        self.voice = ttk.Combobox(row, state='readonly', width=19, values=self.offline_voices)
        self.voice.pack(side='left', padx=(10, 6))
        if self.offline_voices:
            voice = saved_panel.get('voice')
            self.voice.set(voice if voice in self.offline_voices else self.offline_voices[0])
        for label, fn in [('切换音色', self.switch_voice), ('刷新音色', self.refresh_voices),
                          ('音色目录', lambda: self.open_dir(VOICE_DIR))]:
            self.button(row, label, fn).pack(side='left', padx=3)
        row = ttk.Frame(voice_settings)
        row.pack(fill='x', pady=(0, 14))
        ttk.Label(row, text='合成方式').pack(side='left')
        self.synthesis_mode = ttk.Combobox(row, state='readonly', values=['流式', '整句'], width=8)
        self.synthesis_mode.current(preferences.index(saved_panel.get("synthesis"), 2))
        self.synthesis_mode.pack(side='left', padx=(10, 6))
        for label, fn in [('保存 WAV', self.save_audio), ('输出目录', lambda: self.open_dir(OUT_DIR)),
                          ('日志目录', lambda: self.open_dir(LOG_DIR))]:
            self.button(row, label, fn).pack(side='left', padx=3)

        self.details = ttk.Label(voice_settings, foreground=DIM, justify='left')
        self.details.pack(fill='x', pady=(6, 0))
        self.status = ttk.Label(tts, text='检测中…', style='Banner.TLabel', wraplength=550)
        self.status.pack(fill='x', pady=(0, 12))
        editor = ttk.Frame(tts)
        editor.pack(fill='x', pady=(0, 8))
        ttk.Label(editor, text='输入文字', style='Section.TLabel').pack(side='left')
        self.counter = ttk.Label(editor, text='0 字', style='Muted.TLabel')
        self.counter.pack(side='right')
        self.text = tk.Text(tts, width=1, height=6, font=('Microsoft YaHei UI', 11), bg=FIELD,
                            fg=FG, insertbackground=FG, relief='flat', wrap='word',
                            selectbackground=ACCENT, selectforeground=BG, padx=12, pady=9,
                            highlightthickness=1, highlightbackground=EDGE, highlightcolor=ACCENT, spacing3=4)
        self.text.bind('<<Modified>>', self.update_counter)
        self.text.pack(fill='both', expand=True)
        row = ttk.Frame(tts)
        row.pack(fill='x', pady=(14, 0))
        self.play_mode = ttk.Combobox(row, state='readonly', values=['本机播放', '局域网播放', '互连 · 远端', '互连 · 两端'], width=16)
        self.play_mode.current(preferences.index(saved_panel.get("play_mode"), 4))
        self.play_mode.pack(side='left')
        self.play_button = self.button(row, '播放', self.play_audio, primary=True)
        self.play_button.configure(width=9)
        self.play_button.pack(side='right')
        self.service_button = self.button(row, '启动服务', self.toggle_service)
        self.service_button.pack(side='right', padx=(0, 8))

        row = ttk.Frame(lan)
        row.pack(fill='x')
        ttk.Label(row, text='通讯模式', style='Section.TLabel').pack(side='left')
        self.communication_mode = ttk.Combobox(row, state='readonly', values=['接收', '发送', '实时互连'], width=13)
        self.communication_mode.current(self.lan.mode)
        self.communication_mode.pack(side='left', padx=(10, 0))
        self.communication_stop = self.button(row, '暂停', self.stop_communication)
        self.communication_stop.pack(side='right')
        self.communication_start = self.button(row, '启动', self.start_communication, primary=True)
        self.communication_start.pack(side='right', padx=(0, 8))
        row = ttk.Frame(lan)
        row.pack(fill='x', pady=(8, 0))
        self.split = tk.BooleanVar()
        self.retry = tk.BooleanVar()
        self.split_check = ttk.Checkbutton(row, text='双端分轨 · 语音与播放声', variable=self.split, command=self.update_duplex_options)
        self.split_check.pack(side='left')
        self.retry_check = ttk.Checkbutton(row, text='互连断线重连', variable=self.retry)
        self.retry_check.pack(side='right')
        self.route_hint = ttk.Label(lan, foreground=DIM, wraplength=width - 100, justify='left')
        self.route_hint.pack(anchor='w', pady=(5, 0))
        levels = ttk.Frame(self.main_tabs, padding=18)
        self.main_tabs.add(levels, text='通讯音量')
        ttk.Label(levels, text='电平和音量 · 分轨供 LiveWatch 读取的声音不受本地播放音量影响', foreground=DIM).pack(anchor='w', pady=12)
        self.meters, self.level_controls = [], []
        for index, title in enumerate(('发送麦克风', '发送播放声', '本地播放')):
            row = ttk.Frame(levels)
            row.pack(fill='x', pady=12)
            ttk.Label(row, text=title, width=10).pack(side='left')
            meter = ttk.Progressbar(row, maximum=32768, length=100)
            meter.pack(side='left', padx=6)
            self.meters.append(meter)
            label = ttk.Label(row, width=5, text=f'{self.lan.mixer.gains[index]}%')
            label.pack(side='right')
            def adjust(value, i=index, target=label):
                self.lan.mixer.gains[i] = round(float(value))
                target.configure(text=f'{self.lan.mixer.gains[i]}%')
            scale = ttk.Scale(row, from_=0, to=150, command=adjust, value=self.lan.mixer.gains[index])
            scale.pack(side='left', fill='x', expand=True, padx=6)
            self.level_controls.append(scale)
        self.button(levels, '恢复 100%', self.reset_levels).pack(anchor='e', pady=(4, 12))
        ttk.Label(levels, text='调到 0% 可静音，超过 100% 可能失真。仅影响本面板的实时通讯。', foreground=DIM,
                  wraplength=580).pack(anchor='w')
        ttk.Label(levels, textvariable=self.lan.status, wraplength=580).pack(anchor='w', pady=10)
        self.refresh_meters()
        self.communication_separator = ttk.Separator(lan)
        self.communication_separator.pack(fill='x', pady=9)
        ttk.Label(lan, textvariable=self.lan.status, foreground=DIM,
                  wraplength=520, justify='left').pack(anchor='w')
        self.build_duplex_options(lan)

        from dictation_panel import DictationPanel
        self.dictation = DictationPanel(self, dictation, OUT_DIR / 'dictation_settings.json')
        self.lan.can_rescan = lambda: not self.busy and self.dictation.controller.state == 'idle'
        root.protocol('WM_DELETE_WINDOW', self.close)
        self.update_service_controls()
        self.main_tabs.select(preferences.index(saved_panel.get('tab'), len(self.main_tabs.tabs())))
        self.settings.select(preferences.index(saved_panel.get('settings_tab'), len(self.settings.tabs())))
        self.show_main()
        if self.lan.auto_lan.get():
            self.lan_start_timer = self.root.after_idle(self.auto_start_lan)
        self.refresh()

    def attach_desktop(self, instance):
        from tray import Tray
        try:
            self.tray = Tray(self.root, self.close)
        except OSError as error:
            preferences.warnings.append(str(error))
        if preferences.warnings:
            messagebox.showwarning('Personal-TTS', '\n'.join(preferences.warnings), parent=self.root)
        elif self.minimized.get():
            self.hide()

        def poll():
            if instance.requested():
                if self.tray:
                    self.tray.show()
                else:
                    self.root.deiconify()
            if self.tray and self.tray.changed and self.lan.ready_for_devices():
                self.tray.changed = False
                self.lan.load_devices()
            self.tray_timer = self.root.after(600, poll)
        poll()

    def hide(self):
        if self.tray and self.tray.active:
            self.root.withdraw()
        else:
            self.root.iconify()

    def auto_start_lan(self):
        self.lan_start_timer = None
        if not self.lan.auto_lan.get():
            return
        if not self.lan.secret.get():
            self.lan.status.set('未自动启动，请先在当前模式的通讯设置中填写配对码。')
            return
        if self.lan.mode in (1, 2) and self.duplex_playback.current() == 1:
            if ' [PID ' in self.duplex_app.get():
                if not self.refresh_duplex_apps():
                    return
            if not self.duplex_app.get():
                self.lan.status.set('未自动启动，请重新确认要发送的软件实例。')
                return
        self.start_communication()

    def remember_mode(self):
        self.lan.remember_mode(
            role=self.duplex_role.current(), split=self.split.get(), retry=self.retry.get(),
            microphone=self.duplex_mic.get(),
            playback=DUPLEX_PLAYBACK_SOURCES[self.duplex_playback.current()],
            application=self.duplex_app.get() or self.lan.duplex_audio.get('application', ''),
            **{'gain' + str(i): value for i, value in enumerate(self.lan.mixer.gains)},
        )

    def restore_mode(self):
        profile = self.lan.duplex_audio
        self.duplex_role.current(preferences.index(profile.get('role'), 2))
        self.split.set(profile.get('split') is True)
        self.retry.set(profile.get('retry') is True)
        self.duplex_mic.set(profile.get('microphone') is not False)
        source = profile.get('playback')
        self.duplex_playback.current(DUPLEX_PLAYBACK_SOURCES.index(source)
                                     if source in DUPLEX_PLAYBACK_SOURCES else 0)
        application = profile.get('application', '')
        self.duplex_app.set(application if isinstance(application, str) else '')
        for i, scale in enumerate(self.level_controls):
            gain = profile.get('gain' + str(i))
            scale.set(gain if type(gain) is int and 0 <= gain <= 150 else 100)

    def save_preferences(self):
        self.remember_mode()
        self.lan.save_settings()
        data = dict(minimized=self.minimized.get(), auto_tts=self.auto_tts.get(),
                    voice=self.voice.get(), synthesis=self.synthesis_mode.current(),
                    play_mode=self.play_mode.current(), tab=self.main_tabs.index('current'),
                    settings_tab=self.settings.index('current'))
        if self.root.winfo_width() > 1:
            data.update(width=self.root.winfo_width(), height=self.root.winfo_height())
        preferences.save(self.general_path, data)

    def save_general(self):
        try:
            desktop.set_startup(self.startup.get())
            self.save_preferences()
        except OSError as error:
            self.startup.set(desktop.startup_enabled())
            messagebox.showerror('设置保存失败', str(error), parent=self.root)

    def reset_preferences(self):
        from dictation_panel import DEFAULT_HOTKEY
        d = self.dictation
        if (self.lan.receiver or self.lan.live_stop or self.lan.duplex or self.busy
                or d.loading or d.controller.state != 'idle'):
            messagebox.showinfo('恢复默认设置', '请先结束通讯、播放或语音输入。', parent=self.root)
            return
        if not messagebox.askyesno('恢复默认设置', '重置偏好并清除所有模式的配对码？保留模型、音色和文件。', parent=self.root):
            return
        self.startup.set(False)
        self.minimized.set(False)
        self.auto_tts.set(False)
        self.pending_tts = False
        self.lan.auto_lan.set(False)
        self.lan.profiles = {0: {}}
        self.lan.select_mode(0)
        self.main_tabs.select(0)
        if self.voice['values']:
            self.voice.current(0)
        self.communication_mode.current(0)
        self.lan.restore_devices()
        self.restore_mode()
        self.play_mode.current(0)
        self.synthesis_mode.current(0)
        self.update_duplex_options()
        d.hold.set(False)
        d.resident.set(False)
        d.change_resident()
        d.source_box.current(0)
        d.apply_hotkey(DEFAULT_HOTKEY)
        d.change_source()
        self.save_general()

    def reset_levels(self):
        for control in self.level_controls:
            control.set(100)

    def refresh_meters(self):
        for meter, (peak, stamp) in zip(self.meters, self.lan.mixer.peaks):
            meter['value'] = peak if time.monotonic() - stamp < .25 else 0
        self.meter_timer = self.root.after(100, self.refresh_meters)

    def build_duplex_options(self, parent):
        self.duplex_options = ttk.Frame(parent)
        self.pairing_options = ttk.Frame(self.duplex_options)
        row = ttk.Frame(self.pairing_options)
        row.pack(fill='x', pady=(0, 8))
        ttk.Label(row, text='配对方式').pack(side='left', padx=(0, 8))
        self.duplex_role = ttk.Combobox(row, values=['等待对方', '连接对方'], state='readonly', width=12)
        self.duplex_role.pack(side='left')
        self.duplex_role.bind('<<ComboboxSelected>>', lambda _: self.update_duplex_options())
        self.duplex_role_hint = ttk.Label(self.pairing_options, foreground=DIM, wraplength=520)
        self.duplex_role_hint.pack(anchor='w', pady=(0, 12))

        row = ttk.Frame(self.duplex_options)
        self.microphone_row = row
        row.pack(fill='x', pady=(0, 8))
        self.duplex_mic = tk.BooleanVar()
        self.duplex_mic_check = ttk.Checkbutton(row, text='发送麦克风', variable=self.duplex_mic,
                                               command=self.update_duplex_options)
        self.duplex_mic_check.pack(side='left')
        self.duplex_mute_button = self.button(row, '麦克风静音', self.toggle_duplex_mute)
        self.duplex_mute_button.pack(side='left', padx=(8, 0))

        row = ttk.Frame(self.duplex_options)
        row.pack(fill='x', pady=(0, 8))
        ttk.Label(row, text='发送播放声音').pack(side='left', padx=(0, 8))
        self.duplex_playback = ttk.Combobox(row, values=['关闭', '指定软件', '所有软件播放'],
                                           state='readonly', width=15)
        self.duplex_playback.pack(side='left')
        self.duplex_playback.bind('<<ComboboxSelected>>', self.change_duplex_playback)
        self.duplex_app_row = ttk.Frame(self.duplex_options)
        self.duplex_app = ttk.Combobox(self.duplex_app_row, state='readonly', width=20)
        self.duplex_app.pack(side='left', fill='x', expand=True, padx=(0, 8))
        self.duplex_refresh = self.button(self.duplex_app_row, '刷新软件', self.refresh_duplex_apps)
        self.duplex_refresh.pack(side='left')

        self.duplex_audio_hint = ttk.Label(self.duplex_options, foreground=DIM, wraplength=520)
        self.duplex_audio_hint.pack(anchor='w')
        self.communication_mode.bind('<<ComboboxSelected>>', self.change_duplex_playback)
        self.restore_mode()
        self.update_duplex_options()

    def update_duplex_options(self):
        # Offer the local MCP route only for the lifetime of a duplex session.
        if self.lan.duplex and not self.bridge:
            from panel_bridge import Bridge
            try:
                self.bridge = Bridge(self.lan)
            except OSError as exc:
                self.lan.status.set(f'MCP 互连播报不可用：{exc}')
        elif self.bridge and not self.lan.duplex:
            self.close_bridge()
        mode = self.communication_mode.current()
        if mode != self.lan.mode:
            self.remember_mode()
            self.lan.switch_mode(mode)
            self.restore_mode()
        active = self.lan.duplex or self.lan.live_stop
        if mode in (1, 2):
            self.duplex_options.pack(fill='x', before=self.communication_separator, pady=(14, 0))
        else:
            self.duplex_options.pack_forget()
        if mode == 2:
            self.pairing_options.pack(fill='x', before=self.microphone_row)
        else:
            self.pairing_options.pack_forget()
        if self.duplex_playback.current() == 1:
            self.duplex_app_row.pack(fill='x')
        else:
            self.duplex_app_row.pack_forget()
        no_source = not self.duplex_mic.get() and self.duplex_playback.current() == 0
        if self.duplex_playback.current() == 0:
            hint = '当前只发送麦克风。'
            if no_source:
                hint = '不采集本机音源，仍可向互连对端播报。' if mode == 2 else '请勾选发送麦克风，或选择要发送的播放声音。'
            self.duplex_audio_hint.configure(text=hint)
            self.duplex_audio_hint.pack(anchor='w')
        else:
            self.duplex_audio_hint.pack_forget()
        self.duplex_role_hint.configure(text=(
            '在通讯设置填配对码。等待方可填写对方 IP 限定配对。' if self.duplex_role.current() == 0 else
            '在通讯设置填写等待方的 IP 和相同的配对码。'
        ))
        hints = ('接收对方声音。双方开启分轨后，LiveWatch 和「语音输入」可选择远端麦克风。',
                 '发送到对方的接收端。分轨需两端开启，供对方 LiveWatch 和语音输入使用。',
                 '一对一双向传输。两端分轨设置须一致，连接后 LiveWatch 和语音输入可选远端音轨。')
        plain = ('等待对方发送音频。要使用远端语音输入或接入 LiveWatch，请两端开启分轨。',
                 '按下方选择发送一路或混音。对方使用「接收」模式。',
                 '一对一双向传输。当前为混音，请确认对方也已关闭分轨。')
        self.route_hint.configure(text=(hints if self.split.get() else plain)[mode])
        self.communication_stop.configure(state='normal' if active or self.lan.receiver else 'disabled')
        self.split_check.configure(state='disabled' if active or self.lan.receiver else 'normal')
        if mode == 2:
            self.retry_check.pack(side='right')
            self.retry_check.configure(state='disabled' if active else 'normal')
        else:
            self.retry_check.pack_forget()
        self.communication_mode.configure(state='disabled' if active or self.lan.receiver else 'readonly')
        for field in (self.duplex_role, self.duplex_playback, self.duplex_app):
            field.configure(state='disabled' if active else 'readonly')
        for field in (self.duplex_mic_check, self.duplex_refresh):
            field.configure(state='disabled' if active else 'normal')
        blocked = active or self.lan.receiver or (mode == 1 and no_source)
        self.communication_start.configure(state='disabled' if blocked else 'normal')
        muted = self.lan.duplex.mic_muted if self.lan.duplex else self.lan.live_mic_muted
        self.duplex_mute_button.configure(
            state='normal' if active and self.duplex_mic.get() else 'disabled',
            text='取消静音' if active and muted.is_set() else '麦克风静音',
        )

    def change_duplex_playback(self, _event):
        self.update_duplex_options()
        if self.communication_mode.current() in (1, 2) and self.duplex_playback.current() == 1 and not self.duplex_app['values']:
            self.refresh_duplex_apps()

    def refresh_duplex_apps(self):
        from lan_duplex import playback_applications

        try:
            applications = playback_applications()
            previous = self.duplex_app.get() or self.lan.duplex_audio.get('application', '')
            self.duplex_app['values'] = applications
            self.lan.duplex_audio['application'] = previous
            # Name-based sources can wait for the application to open.
            stale_pid = ' [PID ' in previous and previous not in applications
            self.duplex_app.set('' if stale_pid else previous)
            if not applications:
                self.lan.status.set('未找到正在运行的软件音源')
            elif stale_pid:
                self.lan.status.set('上次选中的软件实例已变化，请重新选择')
            elif previous and previous not in applications:
                self.lan.status.set('已保留上次的软件音源，等待该软件运行')
            return True
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            self.lan.status.set(f'音源列表读取失败：{error}')
            return False

    def toggle_duplex_mute(self):
        if (self.lan.duplex or self.lan.live_stop) and self.duplex_mic.get():
            muted = self.lan.duplex.mic_muted if self.lan.duplex else self.lan.live_mic_muted
            if muted.is_set():
                muted.clear()
            else:
                muted.set()
            self.lan.duplex_audio['mic_muted'] = muted.is_set()
            self.update_duplex_options()

    def show_settings(self):
        self.main_tabs.grid_remove()
        self.settings_button.pack_forget()
        self.back_button.pack(side='left', before=self.title_label, padx=(0, 12))
        self.title_label.configure(text='设置')
        self.settings.grid(sticky='nsew')
        self.back_button.focus_set()

    def show_main(self):
        self.settings.grid_remove()
        self.back_button.pack_forget()
        self.title_label.configure(text='Personal-TTS')
        self.settings_button.pack(side='right', before=self.tray_button)
        self.main_tabs.grid(sticky='nsew')
        self.settings_button.focus_set()

    def update_counter(self, event):
        if self.text.edit_modified():
            length = self.text.count('1.0', 'end-1c', 'chars')
            self.counter.configure(text=f'{length[0] if length else 0} 字')
            self.text.edit_modified(False)

    def toggle_service(self):
        if self.service_online:
            self.do_stop()
        else:
            self.do_start()

    def update_service_controls(self):
        available = not self.busy and not self.awaiting_health
        self.service_button.configure(text='停止服务' if self.service_online else '启动服务',
                                      style='TButton' if self.service_online else 'Primary.TButton',
                                      state='normal' if available else 'disabled')
        self.play_button.configure(state='normal' if self.ready and available else 'disabled')

    def start_communication(self):
        self.remember_mode()
        self.lan.split, self.lan.retry = self.split.get(), self.retry.get()
        mode = self.communication_mode.current()
        if self.lan.receiver or self.lan.live_stop or self.lan.duplex:
            self.lan.status.set('请先暂停当前通讯')
            return
        if mode == 0:
            self.lan.start_receive()
            self.update_duplex_options()
            return
        options = dict(microphone=self.duplex_mic.get(),
                       playback=DUPLEX_PLAYBACK_SOURCES[self.duplex_playback.current()],
                       application=self.duplex_app.get(), on_change=self.update_duplex_options)
        if mode == 2:
            self.lan.start_duplex(listen=self.duplex_role.current() == 0, **options)
        else:
            self.lan.start_live(**options)

    def stop_communication(self):
        if self.lan.duplex:
            self.lan.stop_duplex()
        elif self.lan.live_stop:
            self.lan.stop_live()
        elif self.lan.receiver:
            self.lan.stop_receive()
            self.update_duplex_options()

    def button(self, parent, text, command, *, primary=False):
        def invoke():
            logging.getLogger('xingmeng.panel').info('界面操作: %s', text)
            return command()
        return ttk.Button(parent, text=text, command=invoke,
                          style='Primary.TButton' if primary else 'TButton')

    def async_call(self, fn, done=None, *, quiet=False):
        if self.busy or self.awaiting_health:
            return
        self.busy = True
        self.update_service_controls()
        self.last_error = None
        def work():
            try:
                result = fn()
            except Exception as exc:
                logging.getLogger('xingmeng.panel').exception('界面操作失败')
                result = None
                error = str(exc)
            else:
                error = None
            def finish():
                self.busy = False
                self.awaiting_health = True
                self.update_service_controls()
                self.refresh(False)
                if error:
                    self.last_error = error
                    self.status.config(text='操作失败：' + error)
                    if not quiet:
                        messagebox.showerror('Personal-TTS', error)
                elif done:
                    done(result)
            try:
                self.root.after(0, finish)
            except (RuntimeError, tk.TclError):
                pass
        threading.Thread(target=work, daemon=True).start()

    def refresh(self, schedule=True):
        self.health_check_id += 1
        check_id = self.health_check_id

        def work():
            info = get_health()

            def apply_result():
                if check_id == self.health_check_id:
                    self.apply(info)

            try:
                self.root.after(0, apply_result)
            except (RuntimeError, tk.TclError):
                pass
        threading.Thread(target=work, daemon=True).start()
        if schedule:
            self.health_timer = self.root.after(3000, self.refresh)

    def apply(self, info):
        self.awaiting_health = False
        self.service_online = bool(info)
        self.ready = bool(info and info.get('ready'))
        self.update_service_controls()
        if self.pending_tts:
            self.pending_tts = False
            if self.auto_tts.get() and not self.service_online:
                self.do_start(automatic=True)
        if not self.ready:
            self.update_voice_options(self.offline_voices)
            if not self.busy:
                status = '服务已连接，模型准备中' if self.service_online else '语音服务已停止'
                self.status.config(text=self.last_error or status)
            missing = issues()
            state = '；'.join('缺少合成环境' if ('依赖' in msg or '虚拟环境' in msg) else
                             '缺少 Qwen3-TTS 模型' if '模型' in msg else '缺少合成引擎' for msg in missing)
            self.details.config(text='地址：%s\n%s' % (BASE, state or '合成文件已找到'))
            return
        if not self.busy:
            self.last_error = None
            self.status.config(text='运行中 · 模型已就绪')
        gpu = info.get('gpu_used_mb', -1)
        self.details.config(text='地址：%s    当前音色：%s\n显存：%s    已处理：%s    加载：%s 秒' % (BASE, info.get('voice') or '—', ('%s MB' % gpu) if isinstance(gpu, int) and gpu >= 0 else '无法查询', info.get('requests', 0), info.get('load_seconds', 0)))
        self.update_voice_options(info.get('voices', []), info.get('voice'))

    def update_voice_options(self, available, default=None):
        old = self.voice.get()
        self.voice['values'] = available
        if old not in available:
            self.voice.set(default if default in available else (available[0] if available else ''))

    def open_dir(self, path):
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(str(path))

    def close_bridge(self):
        if self.bridge:
            try:
                self.bridge.close()
            except OSError:
                logging.getLogger('xingmeng.panel').exception('关闭播报通道失败')
            self.bridge = None

    def close(self):
        window = self.requirements_window
        if window is not None and window.busy:
            if not window.cancel_event.is_set():
                if not messagebox.askyesno('环境准备', '正在准备运行环境，停止后退出面板吗？', parent=self.root):
                    return
                window.cancel()
            self.root.after(150, self.close)
            return
        try:
            self.save_preferences()
        except OSError as exc:
            if not messagebox.askyesno('设置保存失败', f'{exc}\n仍然退出吗？', parent=self.root):
                return
        for timer in (self.tray_timer, self.health_timer, self.lan_start_timer, self.meter_timer):
            if timer:
                self.root.after_cancel(timer)
        if self.tray:
            self.tray.close()
        self.dictation.close()
        if self.requirements_window is not None:
            self.requirements_window.close_now()
        self.lan.close()
        self.close_bridge()
        self.root.destroy()

    def show_requirements(self):
        from environment_panel import EnvironmentWindow
        if self.requirements_window is not None and self.requirements_window.window.winfo_exists():
            self.requirements_window.window.deiconify()
            self.requirements_window.window.lift()
            self.requirements_window.refresh()
            return
        self.requirements_window = EnvironmentWindow(self)

    def do_start(self, automatic=False):
        self.offline_voices, self.skipped_voices = scan_local_voices(VOICE_DIR)
        self.update_voice_options(self.offline_voices)
        if not self.offline_voices:
            if automatic:
                self.last_error = '自动启动已跳过，请先添加参考音色和同名 TXT。'
                return
            self.status.config(text='请先在音色目录添加 WAV 和同名的 UTF-8 原文 TXT。局域网通讯可直接使用。')
            if messagebox.askyesno('添加音色', '尚无可用音色。请放入自己的 WAV 和同名 TXT 原文，再点「刷新音色」。现在打开音色目录吗？', parent=self.root):
                self.open_dir(VOICE_DIR)
            return
        missing = issues()
        if missing:
            if automatic:
                self.last_error = '自动启动已跳过，请检查「环境与模型」。'
                return
            self.status.config(text='请查看「环境与模型」。局域网通讯可独立使用。')
            self.show_requirements()
            return
        self.status.config(text='正在启动并加载模型…')
        voice = self.voice.get()
        self.async_call(lambda: start_service(voice), lambda msg: self.status.config(text=msg), quiet=automatic)

    def do_stop(self):
        if messagebox.askyesno('Personal-TTS', '停止服务？正在进行的合成会中断；之后 MCP 调用可能自动启动服务。'):
            self.status.config(text='正在停止…')
            self.async_call(stop_service, lambda msg: self.status.config(text=msg))

    def switch_voice(self):
        selected = self.voice.get()
        if not selected:
            messagebox.showinfo('Personal-TTS', '请先选择音色并启动服务。'); return
        self.async_call(lambda: http_json('/voice', {'voice': selected}, timeout=30), lambda _: self.status.config(text='已切换音色：' + selected))

    def refresh_voices(self):
        self.offline_voices, self.skipped_voices = scan_local_voices(VOICE_DIR)
        if not self.ready:
            self.update_voice_options(self.offline_voices)
            skipped = self.skipped_voices
            messagebox.showinfo('音色刷新', '本地找到 %d 个音色（模型未就绪）。%s' % (len(self.offline_voices), ('\n跳过：\n' + '\n'.join(skipped)) if skipped else ''))
            return
        def done(result):
            skipped = result.get('skipped', [])
            messagebox.showinfo('音色刷新', '找到 %d 个音色。%s' % (len(result.get('voices', [])), ('\n跳过：\n' + '\n'.join(skipped)) if skipped else ''))
        self.async_call(lambda: http_json('/voices/refresh', {}, timeout=30), done)

    def synthesis_input(self):
        if self.busy or self.awaiting_health:
            return None
        if not self.ready:
            messagebox.showinfo('Personal-TTS', '请先启动服务并等待模型就绪。', parent=self.root)
            return None
        text, voice = self.text.get('1.0', 'end').strip(), self.voice.get()
        if not text or not voice:
            messagebox.showinfo('Personal-TTS', '请填写文字，并在设置中选择音色。', parent=self.root)
            return None
        return text, voice

    def play_audio(self):
        if self.synthesis_mode.current() == 0:
            self.stream_audio()
        else:
            self.try_listen()

    def playback_route(self):
        from duplex_speech import current
        mode = self.play_mode.current()
        if mode >= 2:
            return None, current(self.lan.duplex), mode == 3
        return self.lan.params() if mode == 1 else None, None, False

    def try_listen(self):
        values = self.synthesis_input()
        if values is None:
            return
        text, voice = values
        try:
            target, channel, both = self.playback_route()
        except (ValueError, OSError) as exc:
            messagebox.showerror('Personal-TTS', str(exc), parent=self.root)
            return
        def work():
            data = json.dumps({'text': text, 'voice': voice}, ensure_ascii=False).encode('utf-8')
            req = urllib.request.Request(BASE + '/tts', data=data, headers={'Content-Type': 'application/json; charset=utf-8'}, method='POST')
            with urllib.request.urlopen(req, timeout=300) as response:
                audio = response.read()
            OUT_DIR.mkdir(parents=True, exist_ok=True)
            path = OUT_DIR / '_preview.wav'
            path.write_bytes(audio)
            if channel:
                channel.play_wav(audio, both)
            elif target:
                import lan_audio
                with speaking():
                    lan_audio.send_audio(*target, audio)
            else:
                import winsound
                with speaking():
                    winsound.PlaySound(str(path), winsound.SND_FILENAME)
        self.status.config(text='正在生成并发送到局域网…' if target else '正在生成试听…')
        self.async_call(work)

    def save_audio(self):
        values = self.synthesis_input()
        if values is None:
            return
        text, voice = values
        path = filedialog.asksaveasfilename(parent=self.root, title='保存语音', defaultextension='.wav', filetypes=[('WAV 音频', '*.wav')])
        if not path: return
        def work():
            data = json.dumps({'text': text, 'voice': voice}, ensure_ascii=False).encode('utf-8')
            req = urllib.request.Request(BASE + '/tts', data=data, headers={'Content-Type': 'application/json; charset=utf-8'}, method='POST')
            with urllib.request.urlopen(req, timeout=300) as response:
                audio = response.read()
            Path(path).write_bytes(audio)
        self.status.config(text='正在生成并保存…')
        self.async_call(work, lambda _: messagebox.showinfo('Personal-TTS', '音频已保存。'))

    def stream_audio(self):
        values = self.synthesis_input()
        if values is None:
            return
        text, voice = values
        try:
            target, channel, both = self.playback_route()
        except (ValueError, OSError) as exc:
            messagebox.showerror('Personal-TTS', str(exc), parent=self.root)
            return
        def work():
            data = json.dumps({'text': text, 'voice': voice}, ensure_ascii=False).encode('utf-8')
            req = urllib.request.Request(BASE + '/tts/stream', data=data, headers={'Content-Type': 'application/json; charset=utf-8'}, method='POST')
            with urllib.request.urlopen(req, timeout=300) as response:
                rate = int(response.headers.get('X-Sample-Rate', '24000'))
                if channel:
                    channel.play(iter(lambda: response.read(4096), b''), rate, both)
                    return
                if target:
                    with speaking():
                        send_stream_to_lan(response, target, rate)
                    return
                import sounddevice as sd
                with speaking(), sd.RawOutputStream(samplerate=rate, channels=1, dtype='int16') as stream:
                    carry = b''
                    while True:
                        chunk = response.read(4096)
                        if not chunk: break
                        chunk = carry + chunk
                        size = len(chunk) - len(chunk) % 2
                        if size: stream.write(chunk[:size])
                        carry = chunk[size:]
                    if carry: raise ValueError('音频流数据不完整')
        self.status.config(text='正在流式发送到局域网…' if target else '正在流式播放…')
        self.async_call(work)

def main():
    instance = desktop.Instance()
    if not instance.primary:
        return
    logger = configure('panel')
    logger.info('控制面板启动')
    try:
        root = tk.Tk()
        def report_callback_exception(exc_type, exc_value, exc_traceback):
            logger.error('界面回调失败', exc_info=(exc_type, exc_value, exc_traceback))
            messagebox.showerror('操作失败', str(exc_value), parent=root)
        root.report_callback_exception = report_callback_exception
        panel = Panel(root)
        panel.attach_desktop(instance)
        root.mainloop()
    except Exception:
        logger.exception('控制面板异常退出')
        raise
    finally:
        instance.close()
        logger.info('控制面板退出')

if __name__ == '__main__':
    main()
