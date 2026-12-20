"""Persistent stdio worker that runs dictation in the full Python environment."""
import argparse
import json
import sys
from pathlib import Path

from dictation import CAPTURE_RATE, MAX_SECONDS, TransducerRecognizer


def read_exact(stream, size):
    chunks = []
    remaining = size
    while remaining:
        chunk = stream.read(remaining)
        if not chunk:
            raise EOFError('输入数据不完整')
        chunks.append(chunk)
        remaining -= len(chunk)
    return b''.join(chunks)


def send(payload):
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + '\n')
    sys.stdout.flush()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--model-dir', required=True)
    args = parser.parse_args()
    try:
        recognizer = TransducerRecognizer(Path(args.model_dir))
    except Exception as exc:
        send({'ready': False, 'error': str(exc)})
        return 1
    send({'ready': True})
    stream = sys.stdin.buffer
    while True:
        line = stream.readline()
        if not line:
            return 0
        try:
            request = json.loads(line.decode('utf-8'))
            size, rate = int(request['bytes']), int(request['rate'])
            if size < 0 or size > MAX_SECONDS * CAPTURE_RATE * 2 + 4:
                raise ValueError('录音数据超过长度限制')
            if rate not in (16000, 44100, 48000):
                raise ValueError('不支持的录音采样率')
            pcm = read_exact(stream, size)
            text = recognizer.transcribe(pcm, rate)
            send({'text': text})
        except EOFError:
            return 0
        except Exception as exc:
            send({'error': str(exc)})


if __name__ == '__main__':
    raise SystemExit(main())
