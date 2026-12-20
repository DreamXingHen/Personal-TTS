"""Local checks only. The panel and LAN transports do not import the inference stack."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEIGHTS = (
    'qwen3_tts_codec_encoder.fp16.onnx', 'qwen3_tts_decoder.fp16.onnx',
    'qwen3_tts_predictor.q8_0.gguf', 'qwen3_tts_speaker_encoder.fp16.onnx',
    'qwen3_tts_talker.q5_k.gguf', 'tokenizer.json',
    'embeddings/text_embedding_projected.npy',
    *(f'embeddings/codec_embedding_{n}.npy' for n in range(16)),
)
MODULES = ('fastapi', 'uvicorn', 'numpy', 'scipy', 'gguf', 'soundfile', 'tokenizers', 'onnxruntime', 'cffi')


def present(path):
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def venv_base(folder):
    try:
        lines = (folder / 'pyvenv.cfg').read_text(encoding='utf-8-sig').splitlines()
        for line in lines:
            key, _, value = line.partition('=')
            if key.strip() == 'home' and Path(value.strip()).is_absolute():
                return Path(value.strip()) / 'python.exe'
    except (OSError, UnicodeError, ValueError):
        pass
    return None


def usable_base(folder):
    base = venv_base(folder)
    return base is not None and present(base)


def service_environment(root=ROOT):
    problems = []
    for folder in (root / '.venv', root / 'python'):
        python = folder / ('Scripts/python.exe' if folder.name == '.venv' else 'python.exe')
        if not present(python):
            continue
        if folder.name == '.venv' and not usable_base(folder):
            problems.append('.venv 的基础 Python 不可用，请在「环境与模型」重建')
            continue
        site = folder / 'Lib/site-packages'
        missing = [name for name in MODULES if not (present(site / name / '__init__.py') or present(site / (name+'.py')))]
        if not missing:
            return python, ''
        if folder.name == '.venv':
            problems.append('虚拟环境缺少依赖：' + '、'.join(missing))
    return None, '；'.join(problems) or '缺少合成用 Python 虚拟环境（.venv），可在「环境与模型」自动创建'


def issues(root=ROOT):
    _, problem = service_environment(root)
    result = [problem] if problem else []
    model = root / 'models/model-base-small'
    missing = [name for name in WEIGHTS if not present(model / name)]
    if missing:
        result.append('缺少 Qwen3-TTS 0.6B 模型 · models/model-base-small' +
                      (f'（缺 {missing[0]} 等 {len(missing)} 项）' if len(missing) < len(WEIGHTS) else ''))
    engine = root / 'app/qwen3_tts_gguf/inference/bin'
    for name in ('ggml.dll', 'ggml-base.dll', 'llama.dll', 'ffmpeg.exe'):
        if not present(engine / name):
            result.append('缺少内置引擎文件 ' + name + '，请完整解压主程序包')
            break
    return result


def require_service(root=ROOT):
    problems = issues(root)
    if problems:
        raise RuntimeError('；'.join(problems) + '。请查看「环境与模型」或 setup/README.md。')
    return service_environment(root)[0]


def allowed_executables(root=ROOT):
    yield root / 'python/python.exe'
    yield root / '.venv/Scripts/python.exe'
    # Windows venv launchers can delegate to the base CPython executable.
    base = venv_base(root / '.venv')
    if base is not None:
        yield base


if __name__ == '__main__':
    import sys
    if '--start' in sys.argv:
        import subprocess
        try:
            executable = require_service()
        except RuntimeError as exc:
            print(exc, file=sys.stderr)
            raise SystemExit(1)
        raise SystemExit(subprocess.call([str(executable), str(ROOT / 'app/server.py')]))
    problems = issues()
    for problem in problems:
        print(problem)
    raise SystemExit(int(bool(problems)))
