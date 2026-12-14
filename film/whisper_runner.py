"""Run OpenAI Whisper on prepared 16 kHz mono PCM files and print JSON lines.

This file is executed by the separate Whisper environment's Python with ``-I``
(``.deps/whisper-venv`` by default), never imported by the FilmEditor backend,
which stays standard-library only. The request names a model, a model folder
and raw little-endian int16 PCM files that the backend extracted with ffmpeg.
Whisper downloads a missing model from OpenAI's published URL and checks its
SHA-256 before loading it. Output text is untrusted speech recognition data.
"""
import json
import math
import sys


def emit(**value):
    sys.stdout.write(json.dumps(value) + '\n')
    sys.stdout.flush()


def number(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return round(value, 3) if math.isfinite(value) else None


def main():
    with open(sys.argv[1], encoding='utf-8') as handle:
        request = json.load(handle)
    import numpy as np
    import torch
    import whisper

    torch.set_num_threads(max(1, min(8, int(request.get('threads', 4)))))
    device = request.get('device', 'cpu')
    emit(event='loading', model=request['model'], device=device,
         whisper=getattr(whisper, '__version__', None), torch=torch.__version__)
    model = whisper.load_model(request['model'], device=device, download_root=request['model_dir'])
    emit(event='loaded', device=str(model.device))
    for item in request['files']:
        audio = np.fromfile(item['path'], dtype='<i2').astype(np.float32) / 32768.0
        if not audio.size:
            emit(event='clip', index=item['index'], language=None, segments=[])
            continue
        result = model.transcribe(
            audio, language=request.get('language') or None, task='transcribe',
            fp16=device != 'cpu', word_timestamps=True,
            condition_on_previous_text=False, verbose=None)
        segments = []
        for segment in result.get('segments', []):
            words = [{'start': number(w.get('start')), 'end': number(w.get('end')), 'word': str(w.get('word', ''))}
                     for w in segment.get('words') or []]
            segments.append({'start': number(segment.get('start')), 'end': number(segment.get('end')),
                             'text': str(segment.get('text', '')),
                             'no_speech_prob': number(segment.get('no_speech_prob')),
                             'avg_logprob': number(segment.get('avg_logprob')),
                             'words': [w for w in words if w['start'] is not None and w['end'] is not None]})
        emit(event='clip', index=item['index'], language=result.get('language'), segments=segments)
    emit(event='done')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:  # Report one bounded line; the backend shows it to the user.
        emit(event='error', error=(type(exc).__name__ + ': ' + str(exc))[:800])
        sys.exit(1)
