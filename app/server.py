r"""星梦语音服务 —— Qwen3-TTS 0.6B GGUF 本地 HTTP API（便携版）

双击「启动.bat」运行。默认监听 127.0.0.1:9880，浏览器打开即可测试。

目录结构（全部相对本文件定位，可整包复制到任意位置）:
  星梦语音\
  ├── 启动.bat
  ├── python\                内置 Python 运行时
  ├── app\
  │   ├── server.py          本文件
  │   └── qwen3_tts_gguf\    推理引擎代码 + llama.cpp 二进制
  ├── models\model-base-small\   模型
  └── voice\                 音色参考：xxx.wav + 同名 xxx.txt
"""
import os, sys, io, time, threading, re, subprocess
from pathlib import Path
from contextlib import asynccontextmanager

# ---------------- 路径（相对本文件） ----------------
APP_DIR = Path(__file__).resolve().parent
ROOT = APP_DIR.parent
VOICE_DIR = ROOT / "voice"
MODEL_DIR = ROOT / "models" / "model-base-small"
BIN_DIR = APP_DIR / "qwen3_tts_gguf" / "inference" / "bin"

os.environ["PATH"] = str(BIN_DIR) + os.pathsep + os.environ.get("PATH", "")
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
sys.path.insert(0, str(APP_DIR))
sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)

import numpy as np
import soundfile as sf
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response, HTMLResponse, StreamingResponse
import uvicorn

from qwen3_tts_gguf.inference import TTSEngine, TTSConfig
from qwen3_tts_gguf.inference.schema.constants import SAMPLE_RATE

# ---------------- 配置 ----------------
HOST = os.environ.get("XINGMENG_HOST", "127.0.0.1")
PORT = int(os.environ.get("XINGMENG_PORT", "9880"))
ONNX_PROVIDER = os.environ.get("XINGMENG_PROVIDER", "CPU")
# 空闲多少秒后卸载模型（0 = 不卸载，常驻）
IDLE_SECONDS = float(os.environ.get("XINGMENG_IDLE_SECONDS", "300"))
# 语速倍率（1.0 = 原速；0.92 = 稍慢），用 ffmpeg atempo 后处理实现
SPEED = float(os.environ.get("XINGMENG_SPEED", "0.92"))
# 启动后在后台预加载并空跑一句（1=开，0=关），让第一次真实请求不用再付预热成本
WARMUP = os.environ.get("XINGMENG_PREWARM", "1") not in ("0", "false", "False")


def discover_voices():
    """扫描 voice 目录：xxx.wav + 同名 xxx.txt → 一个音色。

    txt 必须是该 wav 里说的原话，逐字准确；不一致会导致生成退化。
    """
    found, skipped = {}, []
    if not VOICE_DIR.exists():
        return found, skipped
    for wav in sorted(VOICE_DIR.glob("*.wav")):
        txt = wav.with_suffix(".txt")
        if not txt.exists():
            skipped.append(f"{wav.name}（缺同名 .txt）")
            continue
        text = txt.read_text(encoding="utf-8-sig").strip().lstrip("\ufeff")
        if not text:
            skipped.append(f"{txt.name}（内容为空）")
            continue
        found[wav.stem] = (str(wav), text)
    return found, skipped


VOICES, SKIPPED = discover_voices()
DEFAULT_VOICE = os.environ.get("XINGMENG_VOICE") or (next(iter(VOICES), None))

_state = {
    "engine": None,
    "stream": None,
    "voice": None,
    "lock": threading.RLock(),
    "ready": False,
    "load_seconds": 0.0,
    "requests": 0,
    "last_used": time.time(),
    "loaded_at": 0.0,
}


def _gpu_used():
    try:
        import subprocess
        r = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=5)
        return int(r.stdout.strip().splitlines()[0])
    except Exception:
        return -1


def _init_engine():
    if not VOICES:
        raise RuntimeError(f"voice 目录没有可用音色（需要 xxx.wav + 同名 xxx.txt）: {VOICE_DIR}")
    if not (MODEL_DIR / "qwen3_tts_talker.q5_k.gguf").exists():
        raise RuntimeError(f"模型文件缺失: {MODEL_DIR}")
    t0 = time.time()
    eng = TTSEngine(model_dir=str(MODEL_DIR), onnx_provider=ONNX_PROVIDER,
                    verbose=False, subprocess_decoder=False)
    if not eng:
        raise RuntimeError("引擎初始化失败")
    st = eng.create_stream()
    if st is None:
        raise RuntimeError("创建语音流失败")
    name = DEFAULT_VOICE
    wav, txt = VOICES[name]
    st.set_voice(wav, txt)
    _state.update(engine=eng, stream=st, voice=name, ready=True,
                  load_seconds=time.time() - t0,
                  loaded_at=time.time(), last_used=time.time())
    print(f"[启动] 引擎就绪 {time.time()-t0:.2f}s | 音色={name} | 显存 {_gpu_used()} MB", flush=True)
    if WARMUP:
        try:
            tw = time.time()
            _warm_synth(st)
            _state["last_used"] = time.time()
            print(f"[预热] 完成 {time.time()-tw:.2f}s | 显存 {_gpu_used()} MB", flush=True)
        except Exception as e:
            print(f"[预热] 失败（忽略）: {e}", flush=True)
    if SKIPPED:
        print("[提示] 以下文件被跳过：", flush=True)
        for s in SKIPPED:
            print(f"   - {s}", flush=True)


def _ensure_engine():
    """懒加载：首次请求时才初始化引擎；已加载则直接返回。"""
    if _state["engine"] is not None:
        return
    with _state["lock"]:
        if _state["engine"] is None:
            print("[懒加载] 收到请求，开始加载模型…", flush=True)
            _init_engine()


def _apply_speed(audio, sr):
    """用 ffmpeg atempo 调整语速（SPEED=1.0 时跳过）。"""
    if abs(SPEED - 1.0) < 0.01:
        return audio
    try:
        tmpdir = Path(os.environ.get("XINGMENG_TMP") or (ROOT / ".tmp"))
        tmpdir.mkdir(parents=True, exist_ok=True)
        inw = tmpdir / "spd_in.wav"
        outw = tmpdir / "spd_out.wav"
        sf.write(inw, audio, sr, format="WAV", subtype="PCM_16")
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(inw),
             "-filter:a", f"atempo={SPEED:.3f}", str(outw)],
            check=True, timeout=120,
        )
        out, _ = sf.read(outw, dtype="float32")
        return out
    except Exception as e:
        print(f"[speed] 后处理失败，按原速输出: {e}", flush=True)
        return audio


def _warm_synth(st):
    """空跑一句，把 ONNX 解码器 / ffmpeg / Vulkan shader 预热掉。"""
    cfg = TTSConfig(max_steps=64, temperature=0.6, sub_temperature=0.6,
                    seed=1, sub_seed=2, streaming=True)
    r = st.clone(text="你好。", language="chinese", zero_shot=False, config=cfg)
    if r is not None and getattr(r, "audio", None) is not None:
        _apply_speed(r.audio, SAMPLE_RATE)
    try:
        st.join()
    except Exception:
        pass


def _idle_watcher():
    """后台线程：空闲超过 IDLE_SECONDS 就卸载模型，释放显存/内存。"""
    while True:
        time.sleep(10)
        try:
            if IDLE_SECONDS <= 0:
                continue
            eng = _state.get("engine")
            if eng is None:
                continue
            idle = time.time() - _state.get("last_used", time.time())
            if idle >= IDLE_SECONDS:
                with _state["lock"]:
                    if _state.get("engine") is not None:
                        print(f"[空闲] 已 {idle:.0f}s 无请求，卸载模型释放显存", flush=True)
                        try:
                            _state["engine"].shutdown()
                        except Exception as e:
                            print(f"[空闲] 卸载出错: {e}", flush=True)
                        _state.update(engine=None, stream=None, ready=False)
                        print(f"[空闲] 卸载完成，显存 {_gpu_used()} MB", flush=True)
        except Exception as e:
            print(f"[空闲] watcher 异常: {e}", flush=True)


def _prewarm_async():
    """启动 3 秒后在后台加载 + 预热，避免第一次真实请求付冷启动税。"""
    time.sleep(3)
    if not WARMUP:
        return
    try:
        if _state["engine"] is None:
            print("[预热] 后台预加载模型…", flush=True)
            _ensure_engine()
    except Exception as e:
        print(f"[预热] 后台预加载失败: {e}", flush=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # /health 立即可用；后台预加载，首次 /tts 才不用等模型
    threading.Thread(target=_idle_watcher, daemon=True).start()
    if WARMUP:
        threading.Thread(target=_prewarm_async, daemon=True).start()
    print(f"[启动] 服务已监听（后台预热={'开' if WARMUP else '关'}，空闲 {IDLE_SECONDS:.0f}s 卸载，语速 {SPEED:.2f}）", flush=True)
    yield
    try:
        if _state["engine"] is not None:
            _state["engine"].shutdown()
    except Exception:
        pass


app = FastAPI(title="星梦语音服务", lifespan=lifespan)


# ---------------- 基础接口 ----------------
@app.get("/health")
def health():
    return {
        "ready": _state["ready"],
        "model_loaded": _state["engine"] is not None,
        "voice": _state["voice"],
        "voices": list(VOICES.keys()),
        "skipped": SKIPPED,
        "load_seconds": round(_state["load_seconds"], 2),
        "requests": _state["requests"],
        "idle_seconds": round(time.time() - _state.get("last_used", time.time()), 1),
        "idle_unload_seconds": IDLE_SECONDS,
        "speed": SPEED,
        "gpu_used_mb": _gpu_used(),
        "sample_rate": SAMPLE_RATE,
        "onnx_provider": ONNX_PROVIDER,
    }


@app.get("/voices")
def voices():
    return {k: {"file": os.path.basename(v[0]), "text": v[1]} for k, v in VOICES.items()}


@app.post("/voice")
def set_voice(payload: dict):
    name = (payload or {}).get("voice", "")
    if name not in VOICES:
        raise HTTPException(400, f"未知音色: {name}，可选 {list(VOICES)}")
    wav, txt = VOICES[name]
    with _state["lock"]:
        _state["stream"].set_voice(wav, txt)
        _state["voice"] = name
    return {"ok": True, "voice": name}


# ---------------- 合成 ----------------
def _synthesize(text, voice=None, language="chinese", zero_shot=False,
                temperature=0.6, seed=42, max_steps=400):
    _ensure_engine()
    if not _state["ready"]:
        raise HTTPException(503, "引擎尚未就绪")
    text = (text or "").strip()
    if not text:
        raise HTTPException(400, "text 不能为空")

    with _state["lock"]:
        if voice and voice != _state["voice"]:
            if voice not in VOICES:
                raise HTTPException(400, f"未知音色: {voice}")
            wav, txt = VOICES[voice]
            _state["stream"].set_voice(wav, txt)
            _state["voice"] = voice

        cfg = TTSConfig(max_steps=max_steps, temperature=temperature,
                        sub_temperature=temperature, seed=seed, sub_seed=seed + 1,
                        streaming=True)
        t0 = time.time()
        result = _state["stream"].clone(text=text, language=language,
                                        zero_shot=zero_shot, config=cfg)
        wall = time.time() - t0
        if result is None or result.audio is None:
            raise HTTPException(500, "合成失败")
        audio = result.audio
        stats = result.stats
        dur = len(audio) / SAMPLE_RATE
        info = {
            "text_chars": len(text),
            "audio_seconds": round(dur, 3),
            "wall_seconds": round(wall, 3),
            "rtf": round(wall / dur, 3) if dur else 0,
            "first_audio_latency_ms": round(stats.first_audio_latency * 1000, 1),
            "voice": _state["voice"],
            "seed": seed,
        }
        _state["requests"] += 1
        try:
            _state["stream"].join()
        except Exception:
            pass
    audio = _apply_speed(audio, SAMPLE_RATE)
    dur = len(audio) / SAMPLE_RATE
    info["audio_seconds"] = round(dur, 3)
    info["wall_seconds"] = round(time.time() - t0, 3)
    info["rtf"] = round(info["wall_seconds"] / dur, 3) if dur else 0
    _state["last_used"] = time.time()
    return audio, info


_SENT_RE = re.compile(r'(?<=[。！？!?；;\n])')


def split_sentences(text, max_len=40, first_len=5):
    """按标点切分；首块尽量短以降低首音延迟。"""
    text = text.strip()
    if not text:
        return []
    parts = [p.strip() for p in _SENT_RE.split(text) if p.strip()]
    out = []
    for p in parts:
        if len(p) <= max_len:
            out.append(p)
        else:
            sub = re.split(r'(?<=[，,、])', p)
            buf = ""
            for s in sub:
                if len(buf) + len(s) <= max_len:
                    buf += s
                else:
                    if buf:
                        out.append(buf)
                    buf = s
            if buf:
                out.append(buf)
    out = out or [text]
    if len(out) >= 1 and len(out[0]) > first_len:
        head = out[0]
        sub = re.split(r'(?<=[，,、])', head)
        if len(sub) > 1 and len(sub[0]) <= max(first_len, 14):
            rest = "".join(sub[1:])
            out = [sub[0]] + ([rest] if rest else []) + out[1:]
    return out


@app.post("/tts")
def tts(payload: dict):
    payload = payload or {}
    audio, info = _synthesize(
        payload.get("text", ""),
        voice=payload.get("voice"),
        language=payload.get("language", "chinese"),
        zero_shot=bool(payload.get("zero_shot", False)),
        temperature=float(payload.get("temperature", 0.6)),
        seed=int(payload.get("seed", 42)),
        max_steps=int(payload.get("max_steps", 400)),
    )
    buf = io.BytesIO()
    sf.write(buf, audio, SAMPLE_RATE, format="WAV", subtype="PCM_16")
    headers = {
        "X-Audio-Seconds": str(info["audio_seconds"]),
        "X-First-Audio-Ms": str(info["first_audio_latency_ms"]),
        "X-Rtf": str(info["rtf"]),
        "X-Voice": info["voice"],
    }
    return Response(content=buf.getvalue(), media_type="audio/wav", headers=headers)


@app.post("/tts/stream")
def tts_stream(payload: dict):
    """流式：按句推送原始 PCM(int16 LE, 24kHz 单声道)。客户端累积后排队播放。"""
    payload = payload or {}
    text = (payload.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "text 不能为空")
    if not _state["ready"]:
        raise HTTPException(503, "引擎尚未就绪")

    voice = payload.get("voice")
    language = payload.get("language", "chinese")
    zero_shot = bool(payload.get("zero_shot", False))
    temperature = float(payload.get("temperature", 0.6))
    seed = int(payload.get("seed", 42))
    sentences = split_sentences(text, int(payload.get("max_chunk_chars", 40)),
                               int(payload.get("first_chunk_chars", 5)))
    t_start = time.time()

    def gen():
        first_ms = None
        for i, sent in enumerate(sentences):
            try:
                audio, info = _synthesize(sent, voice=voice, language=language,
                                          zero_shot=zero_shot,
                                          temperature=temperature, seed=seed)
            except Exception as e:
                print(f"[stream] 第{i}句失败: {e}", flush=True)
                continue
            if first_ms is None:
                first_ms = round((time.time() - t_start) * 1000, 1)
                print(f"[stream] 首音 {first_ms}ms | 共 {len(sentences)} 句", flush=True)
            pcm = np.clip(audio, -1.0, 1.0)
            pcm = (pcm * 32767.0).astype(np.int16)
            yield pcm.tobytes()
        print(f"[stream] 完成 | 总耗时 {(time.time()-t_start)*1000:.0f}ms", flush=True)

    return StreamingResponse(gen(), media_type="audio/L16", headers={
        "X-Sample-Rate": str(SAMPLE_RATE),
        "X-Channels": "1",
        "X-Bits": "16",
        "X-Chunk-Count": str(len(sentences)),
        "Cache-Control": "no-store",
    })


@app.post("/speak")
def speak(payload: dict):
    payload = payload or {}
    audio, info = _synthesize(payload.get("text", ""), voice=payload.get("voice"))
    try:
        import sounddevice as sd
        sd.play(audio, SAMPLE_RATE)
        sd.wait()
        info["played"] = True
    except Exception as e:
        info["played"] = False
        info["play_error"] = str(e)[:200]
    return info


# ---------------- 测试页 ----------------
PAGE = """<!doctype html>
<html lang="zh"><head><meta charset="utf-8"><title>星梦语音</title>
<style>
:root{color-scheme:dark}
body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;background:#0f1220;color:#e8e9f3;
     max-width:760px;margin:40px auto;padding:0 20px;line-height:1.6}
h1{font-size:22px;margin-bottom:4px}
.sub{color:#8b90a8;font-size:13px;margin-bottom:24px}
textarea{width:100%;min-height:110px;background:#181c2e;color:#e8e9f3;border:1px solid #2b3050;
         border-radius:10px;padding:14px;font-size:15px;font-family:inherit;resize:vertical;box-sizing:border-box}
.row{display:flex;gap:10px;margin-top:12px;flex-wrap:wrap;align-items:center}
button{background:#5b5bd6;color:#fff;border:0;border-radius:9px;padding:10px 20px;font-size:15px;cursor:pointer}
button:disabled{opacity:.5;cursor:not-allowed}
button.alt{background:#2b3050}
select{background:#181c2e;color:#e8e9f3;border:1px solid #2b3050;border-radius:9px;padding:9px 12px;font-size:14px}
#status{margin-top:18px;font-size:13px;color:#8b90a8;white-space:pre-wrap}
audio{width:100%;margin-top:16px}
</style></head><body>
<h1>星梦 · 语音服务</h1>
<div class="sub">Qwen3-TTS 0.6B GGUF · 本机 <span id="addr"></span></div>
<textarea id="text">你好，我是星梦。一直在这里，陪着你。</textarea>
<div class="row">
  <select id="voice"></select>
  <button id="stream">流式播放</button>
  <button id="go">整句播放</button>
  <button id="dl" class="alt">下载 WAV</button>
</div>
<div id="status"></div>
<audio id="player" controls></audio>
<script>
const $ = id => document.getElementById(id);
$('addr').textContent = location.host;
async function loadInfo(){
  const h = await (await fetch('/health')).json();
  $('status').textContent = `引擎 ${h.ready?'就绪':'未就绪'} · 音色 ${h.voice} · 显存 ${h.gpu_used_mb}MB · 已处理 ${h.requests} 次`;
  const v = await (await fetch('/voices')).json();
  $('voice').innerHTML = Object.keys(v).map(k=>`<option value="${k}">${k}</option>`).join('');
}
loadInfo();
async function synth(play){
  const text = $('text').value.trim();
  if(!text){ $('status').textContent='请输入文本'; return; }
  $('go').disabled = $('dl').disabled = $('stream').disabled = true;
  $('status').textContent = '合成中…';
  const t0 = performance.now();
  try{
    const r = await fetch('/tts', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({text, voice: $('voice').value})});
    if(!r.ok) throw new Error(await r.text());
    const blob = await r.blob();
    const url = URL.createObjectURL(blob);
    $('player').src = url;
    if(play) $('player').play();
    $('status').textContent = `完成 · 总耗时 ${(performance.now()-t0).toFixed(0)}ms · 音频 ${r.headers.get('X-Audio-Seconds')}s · 首音 ${r.headers.get('X-First-Audio-Ms')}ms · RTF ${r.headers.get('X-Rtf')}`;
  }catch(e){ $('status').textContent = '失败: ' + e.message; }
  $('go').disabled = $('dl').disabled = $('stream').disabled = false;
  loadInfo();
}
let audioCtx = null;
async function streamSynth(){
  const text = $('text').value.trim();
  if(!text){ $('status').textContent='请输入文本'; return; }
  $('go').disabled = $('dl').disabled = $('stream').disabled = true;
  $('status').textContent = '流式合成中…';
  const t0 = performance.now();
  let firstAt = null, totalBytes = 0;
  try{
    const r = await fetch('/tts/stream', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({text, voice: $('voice').value})});
    if(!r.ok) throw new Error(await r.text());
    const sr = parseInt(r.headers.get('X-Sample-Rate') || '24000', 10);
    const chunks = r.headers.get('X-Chunk-Count') || '?';
    if(!audioCtx || audioCtx.state === 'closed') audioCtx = new AudioContext({sampleRate: sr});
    if(audioCtx.state === 'suspended') await audioCtx.resume();
    let nextTime = audioCtx.currentTime + 0.03;
    const reader = r.body.getReader();
    let carry = new Uint8Array(0);
    while(true){
      const {done, value} = await reader.read();
      if(done) break;
      if(firstAt === null && value.length > 0){
        firstAt = performance.now() - t0;
        $('status').textContent = `首音 ${firstAt.toFixed(0)}ms 已到达，正在连播…`;
      }
      totalBytes += value.length;
      const buf = new Uint8Array(carry.length + value.length);
      buf.set(carry, 0); buf.set(value, carry.length);
      const usable = buf.length - (buf.length % 2);
      carry = buf.slice(usable);
      if(usable === 0) continue;
      const i16 = new Int16Array(buf.buffer, buf.byteOffset, usable >> 1);
      const f32 = new Float32Array(i16.length);
      for(let i=0;i<i16.length;i++) f32[i] = i16[i] / 32768;
      const ab = audioCtx.createBuffer(1, f32.length, sr);
      ab.copyToChannel(f32, 0);
      const src = audioCtx.createBufferSource();
      src.buffer = ab; src.connect(audioCtx.destination);
      src.start(nextTime);
      nextTime += ab.duration;
    }
    $('status').textContent = `流式播放完成 · 首音 ${firstAt===null?'—':firstAt.toFixed(0)}ms · 总耗时 ${(performance.now()-t0).toFixed(0)}ms · ${chunks} 段`;
  }catch(e){ $('status').textContent = '失败: ' + e.message; }
  $('go').disabled = $('dl').disabled = $('stream').disabled = false;
  loadInfo();
}
$('go').onclick = () => synth(true);
$('dl').onclick = () => synth(false);
$('stream').onclick = () => streamSynth();
</script></body></html>"""


@app.get("/", response_class=HTMLResponse)
def index():
    return PAGE


if __name__ == "__main__":
    print(f"[启动] http://{HOST}:{PORT}", flush=True)
    print(f"[目录] {ROOT}", flush=True)
    print(f"[音色] {list(VOICES.keys())}", flush=True)
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
