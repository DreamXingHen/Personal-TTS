#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""星梦语音控制面板。"""
import ctypes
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
BG, FG, DIM, ACCENT = '#0f1220', '#e8e9f3', '#8b90a8', '#5b5bd6'
FONT = ('Microsoft YaHei UI', 9)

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

def start_service():
    if get_health():
        return '服务已运行'
    if find_server_pid():
        raise RuntimeError('端口 %d 已被其他程序占用，请查看日志或检查端口。' % PORT)
    env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8', PYTHONUNBUFFERED='1', XINGMENG_PORT=str(PORT))
    env['PATH'] = str(BIN_DIR) + os.pathsep + env.get('PATH', '')
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with open(LOG_DIR / ('panel-model%s.log' % component_suffix('panel')), 'wb') as logf:
        proc = subprocess.Popen([str(ROOT / 'python' / 'python.exe'), str(SERVER)], cwd=str(APP_DIR), env=env, stdin=subprocess.DEVNULL, stdout=logf, stderr=logf, creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True)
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
        if os.path.normcase(os.path.realpath(buf.value)) != os.path.normcase(os.path.realpath(ROOT / 'python' / 'python.exe')):
            raise RuntimeError('服务进程的程序路径不匹配，未停止任何进程。')
        if not kernel.TerminateProcess(handle, 0):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(handle)
    return '已发送停止命令'

class Panel:
    def __init__(self, root):
        self.root = root
        self.busy = False
        self.ready = False
        self.last_error = None
        self.poll_id = None
        self.offline_voices, self.skipped_voices = scan_local_voices(VOICE_DIR)
        global PORT, BASE
        self.port_fallback = False
        if 'XINGMENG_PORT' not in os.environ and not get_health() and not usable_port(PORT) and not find_server_pid():
            PORT, BASE = 19880, 'http://127.0.0.1:19880'
            self.port_fallback = True
        root.title('星梦语音 · 控制面板')
        root.configure(bg=BG)
        root.geometry('680x500')
        root.resizable(False, False)
        notebook = ttk.Notebook(root)
        notebook.pack(fill='both', expand=True)
        tts = tk.Frame(notebook, bg=BG)
        lan = ttk.Frame(notebook)
        notebook.add(tts, text='语音合成')
        notebook.add(lan, text='局域网通讯')
        import lan_audio
        self.lan = lan_audio.LanWindow(lan, OUT_DIR)
        root.protocol('WM_DELETE_WINDOW', self.close)
        tk.Label(tts, text='星梦语音', font=('Microsoft YaHei UI', 15, 'bold'), bg=BG, fg=FG).pack(anchor='w', padx=18, pady=(12, 2))
        self.status = tk.Label(tts, text='检测中…', font=FONT, bg=BG, fg=FG, anchor='w')
        self.status.pack(fill='x', padx=20)
        self.details = tk.Label(tts, text='', font=FONT, bg=BG, fg=DIM, anchor='w', justify='left')
        self.details.pack(fill='x', padx=20, pady=5)
        if self.port_fallback:
            tk.Label(tts, text='默认端口 9880 不可用，已使用 19880；MCP 需重启后自动适配', font=FONT, bg=BG, fg='#ffb020', anchor='w').pack(fill='x', padx=20)
        row = tk.Frame(tts, bg=BG); row.pack(fill='x', padx=18, pady=3)
        tk.Label(row, text='参考音色', font=FONT, bg=BG, fg=FG).pack(side='left')
        self.voice = ttk.Combobox(row, state='readonly', width=22)
        self.voice.pack(side='left', padx=8)
        self.voice['values'] = self.offline_voices
        if self.offline_voices: self.voice.set(self.offline_voices[0])
        self.button(row, '切换音色', self.switch_voice).pack(side='left', padx=3)
        self.button(row, '刷新音色', self.refresh_voices).pack(side='left', padx=3)
        self.button(row, '音色目录', lambda: self.open_dir(VOICE_DIR)).pack(side='left', padx=3)
        tk.Label(tts, text='合成文字', font=FONT, bg=BG, fg=FG, anchor='w').pack(fill='x', padx=20, pady=(9, 2))
        self.text = tk.Text(tts, height=4, font=FONT, bg='#181c2e', fg=FG, insertbackground=FG, relief='flat', wrap='word')
        self.text.pack(fill='x', padx=20)
        self.text.insert('1.0', '你好，我是星梦。这是一段试听。')
        self.lan_playback = tk.BooleanVar(value=False)
        tk.Checkbutton(tts, text='局域网播放（使用通讯页的对方 IP、端口和配对码）',
                       variable=self.lan_playback, font=FONT, bg=BG, fg=FG,
                       selectcolor='#2b3050', activebackground=BG, activeforeground=FG).pack(anchor='w', padx=20, pady=(4, 0))
        row = tk.Frame(tts, bg=BG); row.pack(fill='x', padx=18, pady=10)
        for label, fn in [('启动', self.do_start), ('停止', self.do_stop), ('整句播放', self.try_listen), ('流式播放', self.stream_audio), ('保存 WAV', self.save_audio), ('输出目录', lambda: self.open_dir(OUT_DIR)), ('日志目录', lambda: self.open_dir(LOG_DIR))]:
            self.button(row, label, fn).pack(side='left', padx=3)
        tk.Label(tts, text='添加音色：将同名 WAV 和转写 TXT 放入音色目录，然后点“刷新音色”。', font=FONT, bg=BG, fg=DIM, anchor='w', wraplength=620, justify='left').pack(fill='x', padx=20)
        self.refresh()

    def button(self, parent, text, command):
        def invoke():
            logging.getLogger('xingmeng.panel').info('界面操作: %s', text)
            return command()
        return tk.Button(parent, text=text, command=invoke, font=FONT, bg='#2b3050', fg=FG, activebackground=ACCENT, activeforeground='white', relief='flat', padx=7, pady=4)

    def async_call(self, fn, done=None):
        if self.busy:
            return
        self.busy = True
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
                if error:
                    self.last_error = error
                    self.status.config(text='操作失败：' + error)
                    messagebox.showerror('星梦语音', error)
                elif done:
                    done(result)
                self.refresh(False)
            self.root.after(0, finish)
        threading.Thread(target=work, daemon=True).start()

    def refresh(self, schedule=True):
        def work():
            info = get_health()
            try:
                self.root.after(0, lambda: self.apply(info))
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True).start()
        if schedule:
            self.root.after(3000, self.refresh)

    def apply(self, info):
        self.ready = bool(info and info.get('ready'))
        if not self.ready:
            old = self.voice.get()
            self.voice['values'] = self.offline_voices
            if old not in self.offline_voices:
                self.voice.set(self.offline_voices[0] if self.offline_voices else '')
            if not self.busy:
                self.status.config(text=('启动或操作失败：' + self.last_error) if self.last_error else '已停止或服务未就绪')
            model = ROOT / 'models' / 'model-base-small' / 'qwen3_tts_talker.q5_k.gguf'
            self.details.config(text='地址：%s    模型：%s' % (BASE, '未就绪' if model.exists() else '未安装'))
            return
        if not self.busy:
            self.last_error = None
            self.status.config(text='运行中 · 模型已就绪')
        gpu = info.get('gpu_used_mb', -1)
        self.details.config(text='地址：%s    当前音色：%s\n显存：%s    已处理：%s    加载：%s 秒' % (BASE, info.get('voice') or '—', ('%s MB' % gpu) if isinstance(gpu, int) and gpu >= 0 else '无法查询', info.get('requests', 0), info.get('load_seconds', 0)))
        available = info.get('voices', [])
        old = self.voice.get()
        self.voice['values'] = available
        if old not in available:
            self.voice.set(info.get('voice') if info.get('voice') in available else (available[0] if available else ''))

    def open_dir(self, path):
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(str(path))

    def close(self):
        self.lan.close()
        self.root.destroy()

    def do_start(self):
        self.status.config(text='正在启动并加载模型…')
        self.async_call(start_service, lambda msg: self.status.config(text=msg))

    def do_stop(self):
        if messagebox.askyesno('星梦语音', '停止服务？正在进行的合成会中断；之后 MCP 调用可能自动启动服务。'):
            self.status.config(text='正在停止…')
            self.async_call(stop_service, lambda msg: self.status.config(text=msg))

    def switch_voice(self):
        selected = self.voice.get()
        if not selected:
            messagebox.showinfo('星梦语音', '请先选择音色并启动服务。'); return
        self.async_call(lambda: http_json('/voice', {'voice': selected}, timeout=30), lambda _: self.status.config(text='已切换音色：' + selected))

    def refresh_voices(self):
        self.offline_voices, self.skipped_voices = scan_local_voices(VOICE_DIR)
        if not self.ready:
            self.apply(None)
            skipped = self.skipped_voices
            messagebox.showinfo('音色刷新', '本地找到 %d 个音色（模型未启动）。%s' % (len(self.offline_voices), ('\n跳过：\n' + '\n'.join(skipped)) if skipped else ''))
            return
        def done(result):
            skipped = result.get('skipped', [])
            messagebox.showinfo('音色刷新', '找到 %d 个音色。%s' % (len(result.get('voices', [])), ('\n跳过：\n' + '\n'.join(skipped)) if skipped else ''))
        self.async_call(lambda: http_json('/voices/refresh', {}, timeout=30), done)

    def try_listen(self):
        text, voice = self.text.get('1.0', 'end').strip(), self.voice.get()
        if not text or not voice:
            messagebox.showinfo('星梦语音', '请填写试听文字并选择音色。'); return
        target = None
        if self.lan_playback.get():
            try: target = self.lan.params()
            except Exception as exc:
                messagebox.showerror('星梦语音', '请先在局域网通讯页配置对方：%s' % exc); return
        def work():
            data = json.dumps({'text': text, 'voice': voice}, ensure_ascii=False).encode('utf-8')
            req = urllib.request.Request(BASE + '/tts', data=data, headers={'Content-Type': 'application/json; charset=utf-8'}, method='POST')
            with urllib.request.urlopen(req, timeout=300) as response:
                audio = response.read()
            OUT_DIR.mkdir(parents=True, exist_ok=True)
            path = OUT_DIR / '_preview.wav'
            path.write_bytes(audio)
            if target:
                import lan_audio
                lan_audio.send_audio(*target, audio)
            else:
                import winsound
                winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
        self.status.config(text='正在生成并发送到局域网…' if target else '正在生成试听…')
        self.async_call(work)

    def save_audio(self):
        text, voice = self.text.get('1.0', 'end').strip(), self.voice.get()
        if not text or not voice:
            messagebox.showinfo('星梦语音', '请填写文字并选择音色。'); return
        path = filedialog.asksaveasfilename(parent=self.root, title='保存语音', defaultextension='.wav', filetypes=[('WAV 音频', '*.wav')])
        if not path: return
        def work():
            data = json.dumps({'text': text, 'voice': voice}, ensure_ascii=False).encode('utf-8')
            req = urllib.request.Request(BASE + '/tts', data=data, headers={'Content-Type': 'application/json; charset=utf-8'}, method='POST')
            with urllib.request.urlopen(req, timeout=300) as response:
                audio = response.read()
            Path(path).write_bytes(audio)
        self.status.config(text='正在生成并保存…')
        self.async_call(work, lambda _: messagebox.showinfo('星梦语音', '音频已保存。'))

    def stream_audio(self):
        text, voice = self.text.get('1.0', 'end').strip(), self.voice.get()
        if not text or not voice:
            messagebox.showinfo('星梦语音', '请填写文字并选择音色。'); return
        target = None
        if self.lan_playback.get():
            try: target = self.lan.params()
            except Exception as exc:
                messagebox.showerror('星梦语音', '请先在局域网通讯页配置对方：%s' % exc); return
        def work():
            data = json.dumps({'text': text, 'voice': voice}, ensure_ascii=False).encode('utf-8')
            req = urllib.request.Request(BASE + '/tts/stream', data=data, headers={'Content-Type': 'application/json; charset=utf-8'}, method='POST')
            with urllib.request.urlopen(req, timeout=300) as response:
                rate = int(response.headers.get('X-Sample-Rate', '24000'))
                if target:
                    send_stream_to_lan(response, target, rate)
                    return
                import sounddevice as sd
                with sd.RawOutputStream(samplerate=rate, channels=1, dtype='int16') as stream:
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
    logger = configure('panel')
    logger.info('控制面板启动')
    try:
        root = tk.Tk()
        def report_callback_exception(exc_type, exc_value, exc_traceback):
            logger.error('界面回调失败', exc_info=(exc_type, exc_value, exc_traceback))
        root.report_callback_exception = report_callback_exception
        Panel(root)
        root.mainloop()
    except Exception:
        logger.exception('控制面板异常退出')
        raise
    finally:
        logger.info('控制面板退出')

if __name__ == '__main__':
    main()
