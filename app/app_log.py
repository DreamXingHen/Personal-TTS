"""Per-component session logs; stdout remains reserved for MCP protocol."""
import logging
import os
from pathlib import Path

LOG_DIR = Path(os.environ.get('XINGMENG_LOG_DIR') or (Path(__file__).resolve().parent.parent / 'log'))
_locks = []
_configured = {}
_suffixes = {}

def component_suffix(component):
    return _suffixes.get(component, '')

def configure(component, name='xingmeng', level=logging.INFO):
    key = (component, name)
    if key in _configured:
        return _configured[key]
    logger = logging.getLogger(name)
    logger.setLevel(level)
    logger.propagate = False
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        lock = open(LOG_DIR / (component + '.lock'), 'a+b')
        is_primary = True
        if os.name == 'nt':
            import msvcrt
            try:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                is_primary = False
        if is_primary:
            _locks.append(lock)
        else:
            lock.close()
        suffix = '' if is_primary else '-%d' % os.getpid()
        _suffixes[component] = suffix
        filename = component + suffix + '.log'
        handler = logging.FileHandler(LOG_DIR / filename, mode='w', encoding='utf-8')
        handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s [%(name)s] %(message)s', datefmt='%Y-%m-%d %H:%M:%S'))
        logger.addHandler(handler)
        logger.info('日志启动 pid=%s', os.getpid())
    except OSError:
        logger.addHandler(logging.NullHandler())
    _configured[key] = logger
    return logger
