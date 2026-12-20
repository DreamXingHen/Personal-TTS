#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""星梦语音 MCP 服务器（stdio · 纯标准库实现）

把本机「星梦语音」HTTP 服务（默认 127.0.0.1:9880）包装成 MCP 工具，
供 DeepSeek Harness 等 MCP 客户端直接调用。

- 传输：stdio，JSON-RPC 2.0，按换行分帧（MCP 标准）
- 依赖：仅 Python 标准库（用包内 python\python.exe 即可运行）
- 自动拉起：服务未就绪时自动后台启动 app\server.py（日志 log\mcp-model.log）

协议入口（MCP 2024-11-05 / 2025-03-26 / 2025-06-18 通用子集）：
  initialize → 回显客户端协议版本
  tools/list / tools/call / ping
"""
import json
import os
import sys
import time
import subprocess
import socket
import ipaddress
import threading
import logging
import urllib.request
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
ROOT = APP_DIR.parent
SERVER = APP_DIR / "server.py"
BIN_DIR = APP_DIR / "qwen3_tts_gguf" / "inference" / "bin"
from requirements_status import require_service
from app_log import LOG_DIR, configure, component_suffix

HOST = os.environ.get("XINGMENG_HOST", "127.0.0.1")
def port_reserved(port):
    with socket.socket() as sock:
        try:
            sock.bind(('127.0.0.1', port))
            return False
        except OSError as exc:
            return getattr(exc, 'winerror', None) == 10013

def effective_port(host, port):
    if host == '127.0.0.1' and port == 9880 and port_reserved(port):
        return 19880
    return port

PORT = effective_port(HOST, int(os.environ.get("XINGMENG_PORT", "9880")))
BASE = "http://%s:%d" % (HOST, PORT)
OUT_DIR = Path(os.environ.get("XINGMENG_OUT") or (ROOT / "out"))
VOICE_DIR = ROOT / 'voice'

SERVER_NAME = "xingmeng-tts"
from desktop import VERSION as SERVER_VERSION
PROTOCOL_FALLBACK = "2025-06-18"
SUPPORTED_PROTOCOL_VERSIONS = {'2024-11-05', '2025-03-26', '2025-06-18'}
_start_lock = threading.Lock()


def log(msg):
    """所有诊断信息只写 stderr —— stdout 专供 JSON-RPC。"""
    logging.getLogger('xingmeng.mcp').info(str(msg))
    print("[mcp] " + str(msg), file=sys.stderr, flush=True)


# --------------------------------------------------------------------------
# HTTP 客户端
# --------------------------------------------------------------------------
def _request(path, payload=None, timeout=600):
    url = BASE + path
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, dict(resp.headers), resp.read()


def health(timeout=5):
    try:
        _, _, body = _request("/health", timeout=timeout)
        return json.loads(body.decode("utf-8"))
    except Exception:
        return None


def ensure_running(wait_seconds=180):
    """服务没起来就后台拉起它，然后等 /health ready。"""
    with _start_lock:
        return _ensure_running_locked(wait_seconds)

def _ensure_running_locked(wait_seconds=180):
    info = health()
    if info and info.get("ready"):
        return info

    if not SERVER.exists():
        raise RuntimeError("找不到服务主程序: %s" % SERVER)

    python = require_service()
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / ('mcp-model%s.log' % component_suffix('mcp'))
    log("服务未就绪，正在后台拉起 %s（端口 %d）" % (SERVER.name, PORT))

    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    env["XINGMENG_PORT"] = str(PORT)
    # Only MCP-launched model services get an idle timeout by default.
    env.setdefault("XINGMENG_IDLE_SECONDS", "900")
    env["PATH"] = str(BIN_DIR) + os.pathsep + env.get("PATH", "")

    flags = 0
    if os.name == "nt":  # DETACHED_PROCESS | CREATE_NO_WINDOW
        flags = 0x00000008 | 0x08000000

    with open(log_path, "wb") as logf:
        process = subprocess.Popen([str(python), str(SERVER)], cwd=str(APP_DIR), env=env,
                         stdin=subprocess.DEVNULL, stdout=logf, stderr=logf,
                         creationflags=flags, close_fds=True)

    t0 = time.time()
    while time.time() - t0 < wait_seconds:
        info = health()
        if info and info.get("ready"):
            log("服务就绪，用时 %.1fs" % (time.time() - t0))
            return info
        if process.poll() is not None:
            raise RuntimeError('服务启动失败（退出码 %s），详见 %s' % (process.returncode, log_path))
        time.sleep(1.0)
    raise RuntimeError("服务拉起超时（%ds），详见 %s" % (wait_seconds, log_path))


# --------------------------------------------------------------------------
# 工具实现
# --------------------------------------------------------------------------
def tool_health(_args):
    info = health()
    if not info:
        return {"running": False, "hint": "调用任意合成工具会自动拉起服务"}
    info["running"] = True
    info["endpoint"] = BASE
    return info


def tool_voices(_args):
    if health():
        _, _, body = _request("/voices", timeout=10)
        data = json.loads(body.decode("utf-8"))
        return {"count": len(data), "voices": data, "source": "service"}
    found, skipped = {}, []
    for wav in sorted(VOICE_DIR.glob('*.wav')):
        txt = wav.with_suffix('.txt')
        try:
            text = txt.read_text(encoding='utf-8-sig').strip()
            if not text: raise ValueError('内容为空')
            found[wav.stem] = {'file': wav.name, 'text': text}
        except (OSError, UnicodeError, ValueError) as exc:
            skipped.append('%s: %s' % (wav.name, str(exc)))
    return {'count': len(found), 'voices': found, 'skipped': skipped, 'source': 'local'}

def tool_refresh_voices(_args):
    if not health():
        return tool_voices({})
    _, _, body = _request('/voices/refresh', {}, timeout=30)
    return json.loads(body.decode('utf-8'))

def tool_set_voice(args):
    name = args.get('voice')
    if not isinstance(name, str) or not name.strip(): raise ValueError('voice 不能为空')
    if not health(): ensure_running()
    _, _, body = _request('/voice', {'voice': name}, timeout=30)
    return json.loads(body.decode('utf-8'))

def tool_tts_start(_args):
    return {'running': True, 'endpoint': BASE, 'health': ensure_running()}

def tool_tts_stop(_args):
    if HOST != '127.0.0.1': raise RuntimeError('仅允许停止本机服务')
    if not health(): return {'running': False, 'message': '服务未运行'}
    import panel
    panel.PORT, panel.BASE = PORT, BASE
    message = panel.stop_service()
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if not health(): return {'running': False, 'message': message}
        time.sleep(0.2)
    raise RuntimeError('停止命令已发出，但服务仍在响应')


def _synth(text, args):
    payload = {"text": text}
    for key in ("voice", "language", "temperature", "seed", "max_steps"):
        if args.get(key) is not None:
            payload[key] = args[key]
    ensure_running()
    t0 = time.time()
    _, headers, body = _request("/tts", payload, timeout=1800)
    wall = time.time() - t0
    return payload, headers, body, wall


def tool_speak(args):
    text = (args.get("text") or "").strip()
    if not text:
        raise ValueError("text 不能为空")
    payload, headers, body, wall = _synth(text, args)

    out_dir = Path(args["out_dir"]) if args.get("out_dir") else OUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    name = args.get("filename") or "tts-%s.wav" % time.strftime("%Y%m%d-%H%M%S")
    if not name.lower().endswith(".wav"):
        name += ".wav"
    base = out_dir / name
    for index in range(100000):
        path = base if index == 0 else base.with_name('%s_%d%s' % (base.stem, index, base.suffix))
        try:
            with path.open('xb') as output:
                output.write(body)
            break
        except FileExistsError:
            continue
    else:
        raise RuntimeError('无法生成不重名的输出文件')

    return {
        "file": str(path),
        "bytes": len(body),
        "voice": payload.get("voice") or headers.get("x-voice"),
        "audio_seconds": float(headers.get("x-audio-seconds", 0) or 0),
        "first_audio_ms": float(headers.get("x-first-audio-ms", 0) or 0),
        "rtf": float(headers.get("x-rtf", 0) or 0),
        "wall_seconds": round(wall, 2),
        "text_chars": len(text),
        "sample_rate": 24000,
    }


def tool_play(args):
    text = (args.get("text") or "").strip()
    if not text:
        raise ValueError("text 不能为空")
    target = args.get("target", "local")
    if target not in ("local", "remote", "both"):
        raise ValueError("target 应为 local、remote 或 both")
    if target != "local":
        from panel_bridge import request
        identity = request()
        started = time.monotonic()
        _, _, audio, _ = _synth(text, args)
        request(identity, audio, both=target == "both")
        return dict(played_on_host=target == "both", sent_to_peer=True, target=target,
                    wall_seconds=round(time.monotonic() - started, 2))
    payload = {"text": text}
    for key in ("voice", "language", "temperature", "seed"):
        if args.get(key) is not None:
            payload[key] = args[key]
    ensure_running()
    t0 = time.time()
    _, _, body = _request("/speak", payload, timeout=1800)
    try:
        result = json.loads(body.decode("utf-8"))
    except Exception:
        result = {"raw": body[:200].decode("utf-8", "replace")}
    if not result.get("played"):
        raise RuntimeError("播放失败：%s" % result.get("play_error", "服务未确认播放成功"))
    result["played_on_host"] = True
    result["wall_seconds"] = round(time.time() - t0, 2)
    return result


# LAN operation is deliberately independent of the model server and the GUI.
import lan_audio
_lan_lock = threading.RLock()
_lan_state = {'receiver': None, 'receive_status': '已停止', 'mic_thread': None,
              'mic_stop': None, 'mic_status': '已停止'}

def _lan_target(args):
    try:
        address = ipaddress.IPv4Address(args.get('ip', ''))
    except ValueError:
        raise ValueError('ip 必须是 IPv4 地址')
    networks = ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.0/8', '169.254.0.0/16')
    if not any(address in ipaddress.ip_network(n) for n in networks):
        raise ValueError('仅支持局域网 IPv4 地址')
    port = args.get('port', lan_audio.PORT)
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError('port 必须为 1–65535')
    code = args.get('pairing_code')
    if not isinstance(code, str) or not code.strip():
        raise ValueError('pairing_code 不能为空')
    return str(address), port, code

def _receive_status(message):
    with _lan_lock: _lan_state['receive_status'] = message

def tool_lan_status(args):
    with _lan_lock:
        receiver = _lan_state['receiver']
        thread = _lan_state['mic_thread']
        return {'local_ipv4': lan_audio.local_addresses(),
                'receiver': {'active': bool(receiver), 'port': receiver.port if receiver else None,
                             'status': _lan_state['receive_status']},
                'microphone': {'active': bool(thread and thread.is_alive()), 'status': _lan_state['mic_status']},
                'scope': '仅本 MCP 进程管理的接收器和麦克风，不包含控制面板进程',
                'security': '音频未加密，仅在可信局域网使用'}

def tool_lan_receive_start(args):
    code = args.get('pairing_code')
    if not isinstance(code, str) or not code.strip(): raise ValueError('pairing_code 不能为空')
    port = args.get('port', lan_audio.PORT)
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535: raise ValueError('port 必须为 0–65535')
    host = args.get('host', '0.0.0.0')
    if host not in ('0.0.0.0', '127.0.0.1'): raise ValueError('host 只能为 0.0.0.0 或 127.0.0.1')
    with _lan_lock:
        if _lan_state['receiver']: raise RuntimeError('MCP 接收器已开启')
        receiver = lan_audio.Receiver(host, port, code, output_device=args.get('output_device'), on_status=_receive_status)
        receiver.start()
        _lan_state.update(receiver=receiver, receive_status='接收中')
    return {'active': True, 'host': host, 'port': receiver.port, 'local_ipv4': lan_audio.local_addresses(),
            'note': '如端口已被面板接收器占用，请先关闭其中一个；MCP 进程退出后接收停止。'}

def tool_lan_receive_stop(args):
    with _lan_lock:
        receiver = _lan_state['receiver']
        _lan_state.update(receiver=None, receive_status='已停止')
    if receiver:
        receiver.stop()
        try:
            import sounddevice as sd
            sd.stop()
        except Exception: pass
    return {'active': False}

def tool_lan_test(args):
    ip, port, code = _lan_target(args)
    with lan_audio.connect(ip, port, code, 'ping') as sock:
        if lan_audio.recv_frame(sock, 32) != b'ok': raise RuntimeError('接收端响应异常')
    return {'connected': True, 'ip': ip, 'port': port}

def tool_lan_send_wav(args):
    ip, port, code = _lan_target(args)
    name = args.get('file')
    if not isinstance(name, str) or not name.strip(): raise ValueError('file 必须是本机 WAV 文件路径')
    path = Path(name)
    if path.suffix.lower() != '.wav': raise ValueError('仅支持 WAV 文件')
    if path.stat().st_size > lan_audio.MAX_AUDIO: raise ValueError('WAV 文件超过 32 MB')
    data = path.read_bytes()
    lan_audio.send_audio(ip, port, code, data)
    return {'sent': True, 'ip': ip, 'port': port, 'bytes': len(data), 'file': str(path.resolve())}

def tool_lan_send_tts(args):
    ip, port, code = _lan_target(args)
    text = (args.get('text') or '').strip()
    if not text: raise ValueError('text 不能为空')
    payload, headers, body, wall = _synth(text, args)
    if len(body) > lan_audio.MAX_AUDIO: raise ValueError('生成的 WAV 超过 32 MB')
    from playback_marker import speaking
    with speaking():
        lan_audio.send_audio(ip, port, code, body)
    return {'sent': True, 'ip': ip, 'port': port, 'bytes': len(body), 'synthesis_seconds': round(wall, 2)}

def tool_lan_mic_start(args):
    ip, port, code = _lan_target(args)
    duration = args.get('duration_seconds', 60)
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not 1 <= duration <= 300:
        raise ValueError('duration_seconds 必须为 1–300 秒')
    device = args.get('input_device')
    stop = threading.Event()
    def worker():
        timer = threading.Timer(duration, stop.set); timer.daemon = True; timer.start()
        try:
            with _lan_lock: _lan_state['mic_status'] = '连接或发送中'
            lan_audio.send_live(ip, port, code, stop, device)
            with _lan_lock: _lan_state['mic_status'] = '已停止'
        except Exception as exc:
            with _lan_lock: _lan_state['mic_status'] = '失败：%s' % str(exc)
        finally:
            timer.cancel()
    with _lan_lock:
        if _lan_state['mic_thread'] and _lan_state['mic_thread'].is_alive(): raise RuntimeError('麦克风发送已在运行')
        thread = threading.Thread(target=worker, daemon=True)
        _lan_state.update(mic_stop=stop, mic_thread=thread, mic_status='启动中')
        thread.start()
    return {'started': True, 'state': '启动中', 'duration_seconds': duration, 'note': '使用 lan_status 查看连接或设备错误'}

def tool_lan_mic_stop(args):
    with _lan_lock:
        stop, thread = _lan_state['mic_stop'], _lan_state['mic_thread']
    if stop: stop.set()
    if thread and thread.is_alive(): thread.join(timeout=5)
    return {'active': bool(thread and thread.is_alive()), 'status': _lan_state['mic_status']}

def tool_lan_devices(args):
    import sounddevice as sd
    return {'devices': [{'index': i, 'name': d['name'], 'inputs': d['max_input_channels'],
                         'outputs': d['max_output_channels']} for i, d in enumerate(sd.query_devices())]}


TOOLS = [
    {
        "name": "speak",
        "description": ("用本机「星梦语音」（Qwen3-TTS 0.6B GGUF，音色克隆）把文本合成成 WAV 文件，"
                        "返回文件绝对路径、音频时长、首音延迟和实时率。适合生成配音、旁白、试听片段。"
                        "服务未启动会自动拉起（首次约 5-15 秒）。"),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "要合成的文本（中文/英文）"},
                "voice": {"type": "string", "description": "音色名，默认第一个；用 tts_voices 查可用值"},
                "language": {"type": "string", "description": "语言，默认 chinese"},
                "temperature": {"type": "number", "description": "采样温度，默认 0.6，越高变化越大"},
                "seed": {"type": "integer", "description": "随机种子，默认 42，固定则结果可复现"},
                "max_steps": {"type": "integer", "description": "每段推理步数上限，默认 400"},
                "out_dir": {"type": "string", "description": "输出目录，默认为软件目录下的 out"},
                "filename": {"type": "string", "description": "文件名（自动补 .wav），默认按时间戳生成，重名自动追加序号"},
            },
            "required": ["text"],
        },
    },
    {
        "name": "play",
        "description": "合成并播放，默认本机。remote / both 复用面板已配对的实时互连。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "要朗读的文本"},
                "target": {"type": "string", "enum": ["local", "remote", "both"], "default": "local"},
                "voice": {"type": "string", "description": "音色名，默认第一个"},
                "language": {"type": "string", "description": "语言，默认 chinese"},
                "temperature": {"type": "number", "description": "采样温度，默认 0.6"},
                "seed": {"type": "integer", "description": "随机种子，默认 42"},
            },
            "required": ["text"],
        },
    },
    {
        "name": "tts_voices",
        "description": "列出 voice 目录里的音色；服务停止时只扫描本地，不启动模型。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "tts_health",
        "description": "查询星梦语音服务状态：是否就绪、当前音色、模型加载耗时、显存占用、后端类型。",
        "inputSchema": {"type": "object", "properties": {}},
    },
]

HANDLERS = {
    "speak": tool_speak,
    "play": tool_play,
    "tts_voices": tool_voices,
    "tts_health": tool_health,
}

_target_properties = {
    'ip': {'type': 'string', 'description': '接收端局域网 IPv4 地址'},
    'port': {'type': 'integer', 'description': '接收端端口，默认 18654', 'minimum': 1, 'maximum': 65535},
    'pairing_code': {'type': 'string', 'description': '与接收端一致的配对码'},
}
def _lan_tool(name, description, properties, required=()):
    TOOLS.append({'name': name, 'description': description,
                  'inputSchema': {'type': 'object', 'properties': properties, 'required': list(required)}})

_lan_tool('lan_status', '查询本机 IPv4 及本 MCP 进程管理的接收器、麦克风状态；不查询 UI 接收器。', {})
_lan_tool('lan_devices', '列出本机录音及播放设备和索引。', {})
_lan_tool('lan_receive_start', '在本机开启局域网音频接收及播放；无需模型。MCP 进程退出则停止。',
          {'pairing_code': _target_properties['pairing_code'], 'port': {'type':'integer','minimum':0,'maximum':65535},
           'host': {'type':'string','enum':['0.0.0.0','127.0.0.1']}, 'output_device': {'type':'integer'}}, ['pairing_code'])
_lan_tool('lan_receive_stop', '停止本 MCP 进程启动的音频接收器。', {})
_lan_tool('lan_test', '使用配对码测试到局域网音频接收端的连接。', _target_properties, ['ip','pairing_code'])
_lan_tool('lan_send_wav', '发送本机 WAV 到局域网接收端并等待播放完成；无需模型，音频未加密。',
          {**_target_properties, 'file': {'type':'string','description':'本机 WAV 文件绝对路径'}}, ['ip','pairing_code','file'])
_lan_tool('lan_send_tts', '合成文字并发送 WAV 到局域网接收端；需要 TTS 模型，音频未加密。',
          {**_target_properties, 'text': {'type':'string'}, 'voice': {'type':'string'}, 'language': {'type':'string'},
           'temperature': {'type':'number'}, 'seed': {'type':'integer'}, 'max_steps': {'type':'integer'}}, ['ip','pairing_code','text'])
_lan_tool('lan_mic_start', '开始向局域网接收端发送本机麦克风；默认 60 秒，最多 300 秒；用 lan_status 查询结果。',
          {**_target_properties, 'input_device': {'type':'integer','description':'设备索引，默认系统设备'},
           'duration_seconds': {'type':'number','minimum':1,'maximum':300}}, ['ip','pairing_code'])
_lan_tool('lan_mic_stop', '停止本 MCP 进程启动的麦克风发送。', {})
_lan_tool('tts_start', '启动或连接本机 TTS 服务并等待模型就绪；已有服务则直接复用。', {})
_lan_tool('tts_stop', '停止本机 TTS 服务，会中断正在进行的合成；后续调用可再次启动。', {})
_lan_tool('tts_refresh_voices', '重新扫描音色；服务未启动时仅扫描本地，不加载模型。', {})
_lan_tool('tts_set_voice', '切换运行中服务的默认参考音色；服务未运行时先启动。', {'voice': {'type':'string'}}, ['voice'])
HANDLERS.update({'lan_status': tool_lan_status, 'lan_devices': tool_lan_devices,
                 'lan_receive_start': tool_lan_receive_start, 'lan_receive_stop': tool_lan_receive_stop,
                 'lan_test': tool_lan_test, 'lan_send_wav': tool_lan_send_wav, 'lan_send_tts': tool_lan_send_tts,
                 'lan_mic_start': tool_lan_mic_start, 'lan_mic_stop': tool_lan_mic_stop,
                 'tts_start': tool_tts_start, 'tts_stop': tool_tts_stop,
                 'tts_refresh_voices': tool_refresh_voices, 'tts_set_voice': tool_set_voice})


# --------------------------------------------------------------------------
# JSON-RPC / MCP 分发
# --------------------------------------------------------------------------
def _result(msg_id, payload):
    return {"jsonrpc": "2.0", "id": msg_id, "result": payload}


def _error(msg_id, code, message, data=None):
    err = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": msg_id, "error": err}


def dispatch(msg):
    if not isinstance(msg, dict):
        return _error(None, -32600, "invalid request")

    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    # 通知（无 id）不需要回包
    if msg_id is None and method:
        return None

    if method == "initialize":
        requested = params.get("protocolVersion") or PROTOCOL_FALLBACK
        negotiated = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else PROTOCOL_FALLBACK
        return _result(msg_id, {
            "protocolVersion": negotiated,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": ("本机星梦语音 TTS。用 speak 合成 WAV 文件，play 默认本机播放，target 为 remote 或 both 时复用面板实时互连。"
                             "音色在软件目录的 voice 文件夹下配置（同名 wav + txt）。"),
        })

    if method == "ping":
        return _result(msg_id, {})

    if method == "tools/list":
        return _result(msg_id, {"tools": TOOLS})

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        handler = HANDLERS.get(name)
        if handler is None:
            return _error(msg_id, -32602, "未知工具: %s" % name)
        try:
            logging.getLogger('xingmeng.mcp').info('工具开始: %s', name)
            payload = handler(args)
            logging.getLogger('xingmeng.mcp').info('工具完成: %s', name)
            text = json.dumps(payload, ensure_ascii=False, indent=2)
            return _result(msg_id, {"content": [{"type": "text", "text": text}],
                                    "isError": False})
        except Exception as exc:  # 工具级错误按 MCP 约定返回 isError
            log("工具 %s 失败: %r" % (name, exc))
            return _result(msg_id, {"content": [{"type": "text", "text": "调用失败：%s" % exc}],
                                    "isError": True})

    if method in ("resources/list", "prompts/list"):
        return _result(msg_id, {method.split("/")[0]: []})

    return _error(msg_id, -32601, "未实现的方法: %s" % method)


def main():
    configure('mcp')
    try:
        sys.stdout.reconfigure(encoding="utf-8", newline="\n", line_buffering=True)
        sys.stdin.reconfigure(encoding="utf-8")
    except Exception:
        pass
    # Windows + piped stdin can deadlock when NumPy is first imported by a
    # worker while the main thread is blocked reading stdin (numpy #24290).
    # This loads the audio library only; it does not load a TTS model.
    try:
        import numpy  # noqa: F401
    except ImportError as exc:
        log('音频依赖 NumPy 不可用：%s' % exc)
    log("启动 %s v%s | 后端 %s | cwd %s" % (SERVER_NAME, SERVER_VERSION, BASE, os.getcwd()))

    write_lock = threading.Lock()
    worker_slots = threading.BoundedSemaphore(8)

    def write_result(result):
        if result is not None:
            with write_lock:
                sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
                sys.stdout.flush()

    def run_request(msg):
        try:
            write_result(dispatch(msg))
        except Exception as exc:
            log('请求处理失败: %r' % exc)
            write_result(_error(msg.get('id'), -32603, '内部错误'))
        finally:
            worker_slots.release()

    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception as exc:
            out = _error(None, -32700, "JSON 解析失败: %s" % exc)
        else:
            if isinstance(msg, dict) and msg.get('method') == 'tools/call' and msg.get('id') is not None:
                if worker_slots.acquire(blocking=False):
                    threading.Thread(target=run_request, args=(msg,), daemon=True).start()
                else:
                    write_result(_error(msg.get('id'), -32000, '并发请求已满，请稍后重试'))
                continue
            try:
                out = dispatch(msg)
            except Exception:
                out = _error(msg.get('id') if isinstance(msg, dict) else None, -32600, '无效请求')
        write_result(out)


if __name__ == "__main__":
    main()
