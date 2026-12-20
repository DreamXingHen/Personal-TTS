"""Panel preferences only. Do not persist pairing secrets."""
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
