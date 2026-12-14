#!/usr/bin/env python3
"""Install OpenAI Whisper for local transcription in its own environment.

Clones https://github.com/openai/whisper at a pinned commit into .deps/whisper and
installs it with PyTorch into .deps/whisper-venv (about 1 GB). The FilmEditor
backend stays standard-library only and runs Whisper there as a child process.
Optionally downloads one model (Whisper checks its SHA-256) so the first
transcription starts at once.
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
WHISPER_REPO = 'https://github.com/openai/whisper.git'
WHISPER_COMMIT = '86098128c0b4f24f0e2aa2994de830614b474227'   # 2026-08-31, release 20250625 + fixes
MODEL_DIR = Path.home() / 'Library/Application Support/FilmEditor/whisper-models'


def run(args, cwd=None):
    print('+ ' + ' '.join(map(str, args)), flush=True)
    subprocess.run(args, cwd=cwd, check=True, stdin=subprocess.DEVNULL)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', choices=['tiny', 'base', 'small', 'tiny.en', 'base.en', 'small.en'],
                        help='Also download this model now')
    opts = parser.parse_args()
    if sys.version_info < (3, 10): raise SystemExit('Python 3.10+ required')
    if not shutil.which('git'): raise SystemExit('Git required; install Apple command-line tools first')
    deps = ROOT / '.deps'; deps.mkdir(exist_ok=True)
    source = deps / 'whisper'
    if not source.exists():
        run(['git', 'init', str(source)])
        run(['git', 'remote', 'add', 'origin', WHISPER_REPO], source)
    head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=source, capture_output=True, text=True).stdout.strip()
    if head != WHISPER_COMMIT:
        run(['git', 'fetch', '--depth=1', 'origin', WHISPER_COMMIT], source)
        run(['git', 'checkout', '--detach', WHISPER_COMMIT], source)
    print('Whisper at pinned revision ' + WHISPER_COMMIT)
    venv = deps / 'whisper-venv'
    python = venv / 'bin/python'
    if not python.exists():
        base = Path(os.environ.get('FILM_PYTHON') or sys.executable)
        prefix = subprocess.check_output([base, '-c', 'import sys;print(sys.base_prefix)'], text=True).strip()
        run([Path(prefix) / 'bin/python3', '-m', 'venv', venv])
    run([python, '-m', 'pip', 'install', '--upgrade', 'pip'])
    run([python, '-m', 'pip', 'install', source])
    run([python, '-I', '-c', 'import torch,whisper;print("Whisper",whisper.__version__,"torch",torch.__version__)'])
    if opts.model:
        MODEL_DIR.mkdir(parents=True, exist_ok=True)
        run([python, '-I', '-c', 'import sys,whisper;whisper.load_model(sys.argv[1],device="cpu",download_root=sys.argv[2])',
             opts.model, MODEL_DIR])
    print('Whisper ready: ' + str(python))


if __name__ == '__main__':
    main()
