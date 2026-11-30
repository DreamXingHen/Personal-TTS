#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""星梦语音 · MCP stdio server

把本地星梦语音 HTTP 服务（127.0.0.1:9880）包装成 MCP 工具：
  - tts_health   查看服务/模型状态
  - tts_speak    合成语音，返回 wav 文件路径与耗时指标

特性：
  - 服务没起来时自动拉起（懒加载，首次调用会多花几秒加载模型）
  - 服务空闲时会自行卸载模型（server.py 内置），本进程不干预
  - 无第三方依赖，只使用标准库
"""
import json
import os
import subprocess
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path

# 强制 UTF-8，避免 Windows 控制台/管道默认 GBK 导致中文乱码
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent          # D:\personal-tts
PY = ROOT / "python" / "python.exe"
SERVER = ROOT / "app" / "server.py"
# 输出与日志写到工作区（DSH 沙箱只允许写工作区；可用环境变量覆盖）
WORK = Path(os.environ.get("XINGMENG_WORKSPACE") or r"D:\DSH workplace")
OUT_DIR = Path(os.environ.get("XINGMENG_OUT_DIR") or (WORK / "tts-out"))
LOG_DIR = Path(os.environ.get("XINGMENG_LOG_DIR") or (WORK / "tts-logs"))
TMP_DIR = Path(os.environ.get("XINGMENG_TMP") or (WORK / "tts-tmp"))
BASE = "http://127.0.0.1:9880"

_proc = None


def _http_json(path, timeout=120):
    with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def _health(timeout=2):
    try:
        st, js = _http_json("/health", timeout=timeout)
        return st == 200, js
    except Exception:
        return False, None


def ensure_server(wait_seconds=40):
    """确保 HTTP 服务在跑；没跑就拉起。返回 (ok, health_dict)。"""
    global _proc
    ok, js = _health()
    if ok:
        return True, js
    if _proc is not None and _proc.poll() is not None:
        _proc = None
    if _proc is None:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        TMP_DIR.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.update({
            "XINGMENG_PORT": "9880",
            "XINGMENG_PROVIDER": "CPU",
            "XINGMENG_IDLE_SECONDS": "300",
            "XINGMENG_SPEED": "0.92",
            "XINGMENG_TMP": str(TMP_DIR),
            "TEMP": str(TMP_DIR),
            "TMP": str(TMP_DIR),
        })
        log = open(LOG_DIR / "mcp-server.log", "ab")
        flags = 0
        if os.name == "nt":
            flags = 0x08000000  # CREATE_NO_WINDOW
        _proc = subprocess.Popen(
            [str(PY), str(SERVER)],
            cwd=str(ROOT),
            env=env,
            stdout=log,
            stderr=log,
            creationflags=flags,
        )
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        ok, js = _health()
        if ok:
            return True, js
        time.sleep(1)
    return False, None


def tts_health():
    ok, js = _health()
    if ok:
        return {"running": True, **js}
    return {"running": False}


def tts_speak(text, voice=None, language="chinese", seed=42, temperature=0.6):
    text = (text or "").strip()
    if not text:
        raise ValueError("text 不能为空")
    ok, _ = ensure_server()
    if not ok:
        raise RuntimeError("星梦语音服务启动失败，请查看 D:\\TTS\\logs\\mcp-server.log")
    body = {
        "text": text,
        "language": language,
        "seed": int(seed),
        "temperature": float(temperature),
    }
    if voice:
        body["voice"] = voice
    req = urllib.request.Request(
        BASE + "/tts",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=300) as r:
        data = r.read()
        hdrs = {k.lower(): v for k, v in r.headers.items()}
        status = r.status
    OUT_DIR.mkdir(exist_ok=True)
    out = OUT_DIR / time.strftime("tts-%Y%m%d-%H%M%S.wav")
    out.write_bytes(data)
    return {
        "status": status,
        "file": str(out),
        "bytes": len(data),
        "wall_seconds": round(time.time() - t0, 2),
        "audio_seconds": hdrs.get("x-audio-seconds"),
        "first_audio_ms": hdrs.get("x-first-audio-ms"),
        "rtf": hdrs.get("x-rtf"),
        "voice": hdrs.get("x-voice"),
    }


TOOLS = [
    {
        "name": "tts_health",
        "description": "查看星梦语音服务状态（是否运行、模型是否已加载、显存占用、空闲时间、语速）。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "tts_speak",
        "description": "用星梦语音合成一段中文/多语言语音，返回生成的 wav 文件绝对路径和耗时指标。服务未启动时会自动拉起（首次可能多等 10~20 秒加载模型）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "要合成的文本"},
                "voice": {"type": "string", "description": "音色名，默认使用服务端默认音色"},
                "language": {"type": "string", "description": "语言，默认 chinese"},
                "seed": {"type": "integer", "description": "随机种子，默认 42"},
                "temperature": {"type": "number", "description": "采样温度，默认 0.6"},
            },
            "required": ["text"],
            "additionalProperties": False,
        },
    },
]


def _result(content, is_error=False):
    return {"content": [{"type": "text", "text": content}], "isError": is_error}


def handle(msg):
    method = msg.get("method")
    mid = msg.get("id")
    params = msg.get("params") or {}

    if method == "initialize":
        proto = params.get("protocolVersion") or "2024-11-05"
        return {
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "protocolVersion": proto,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "xingmeng-tts", "version": "0.1.0"},
                "instructions": "星梦语音：tts_speak 合成语音，tts_health 查状态。",
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            if name == "tts_health":
                out = tts_health()
            elif name == "tts_speak":
                out = tts_speak(
                    args.get("text", ""),
                    voice=args.get("voice"),
                    language=args.get("language", "chinese"),
                    seed=args.get("seed", 42),
                    temperature=args.get("temperature", 0.6),
                )
            else:
                raise ValueError("未知工具: %s" % name)
            return {"jsonrpc": "2.0", "id": mid, "result": _result(json.dumps(out, ensure_ascii=False))}
        except Exception as e:
            return {"jsonrpc": "2.0", "id": mid, "result": _result("ERROR: %s" % e, True)}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    return {"jsonrpc": "2.0", "id": mid, "result": {}}


def main():
    for line in sys.stdin.buffer:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line.decode("utf-8"))
        except Exception:
            continue
        method = msg.get("method")
        if method and method.startswith("notifications/"):
            continue
        if msg.get("id") is None and method:
            continue
        resp = handle(msg)
        # ensure_ascii=True + 直接写字节：无论管道编码如何，都不会乱码
        sys.stdout.buffer.write((json.dumps(resp, ensure_ascii=True) + "\n").encode("ascii"))
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
