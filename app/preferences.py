"""Local panel preferences kept under out/."""
from pathlib import Path
import json
import time
from tempfile import NamedTemporaryFile

warnings = []


def load(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
        if not isinstance(data, dict):
            raise ValueError('需要 JSON 对象')
        return data
    except FileNotFoundError:
        return {}
    except ValueError:
        backup = path.with_suffix(f'.broken-{time.time_ns()}.json')
        path.rename(backup)
        warnings.append(f'{path.name} 损坏，已备份为 {backup.name}，使用默认设置。')
        return {}


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        staged = Path(temp.name)
    try:
        staged.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def index(value, count):
    return value if type(value) is int and 0 <= value < count else 0


def load_modes(path):
    """Keep the active mode in the original slot for older readers."""
    saved = load(path)
    audio = saved.get('duplex_audio')
    if not isinstance(audio, dict):
        audio = {}
    mode = index(audio.get('mode'), 3)
    profiles = {}
    others = saved.get('other_modes')
    if isinstance(others, dict):
        for i in range(3):
            if isinstance(others.get(str(i)), dict):
                profiles[i] = others[str(i)]
    profiles[mode] = dict(audio, host=saved.get('host', ''), port=saved.get('port', '18654'))
    for profile in profiles.values():
        for field in ('pairing_code', 'application', 'local_ip'):
            if not isinstance(profile.get(field), str):
                profile[field] = ''
    valid_mode = type(audio.get('mode')) is int and mode == audio['mode']
    return mode, profiles, saved.get('auto_lan') is True and valid_mode


def save_modes(path, active, profiles, automatic):
    current = dict(profiles[active], mode=active)
    save(path, {
        'host': current.pop('host', ''), 'port': current.pop('port', '18654'),
        'duplex_audio': current, 'auto_lan': automatic,
        'other_modes': {str(i): p for i, p in profiles.items() if i != active},
    })
