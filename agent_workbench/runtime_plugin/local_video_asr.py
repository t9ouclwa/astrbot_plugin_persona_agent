"""Offline SenseVoice transcription in an isolated local runtime; no network."""
import argparse, json, re, sys, wave
from pathlib import Path

def transcribe(wav, model, tokens):
    import numpy as np
    import sherpa_onnx
    with wave.open(str(wav), 'rb') as stream:
        if stream.getnchannels() != 1 or stream.getsampwidth() != 2 or stream.getframerate() != 16000:
            raise ValueError('expected_pcm16_mono_16khz')
        samples = np.frombuffer(stream.readframes(stream.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(model=str(model), tokens=str(tokens), use_itn=True, num_threads=2, debug=False)
    lines = []
    covered = 0.0
    for start in range(0, len(samples), 30 * 16000):
        audio = samples[start:start + 30 * 16000]
        if not len(audio):
            continue
        covered = (start + len(audio)) / 16000
        if float(np.sqrt(np.mean(audio * audio))) < 0.003:
            continue
        stream = recognizer.create_stream()
        stream.accept_waveform(16000, audio)
        recognizer.decode_stream(stream)
        result = stream.result
        ts = list(getattr(result, 'timestamps', []) or [])
        pieces = list(getattr(result, 'tokens', []) or [])
        if ts and len(ts) == len(pieces):
            text = ''
            at = None
            last = 0
            for token, t in zip(pieces, ts):
                if re.fullmatch('<\\|[^|]+\\|>', token):
                    continue
                if at is None:
                    at = float(t)
                text += token.replace('▁', ' ')
                last = float(t)
                if re.search('[。！？.!?]$', token) or last - at >= 7 or len(text) >= 100:
                    if text.strip():
                        lines.append({'start_seconds': round(start / 16000 + at, 3), 'end_seconds': round(min(covered, start / 16000 + last + 0.1), 3), 'text': text.strip()})
                    text = ''
                    at = None
            if text.strip():
                lines.append({'start_seconds': round(start / 16000 + (at or 0), 3), 'end_seconds': round(covered, 3), 'text': text.strip()})
        else:
            text = re.sub('<\\|[^|]+\\|>', '', str(result.text)).strip()
            if text:
                lines.append({'start_seconds': start / 16000, 'end_seconds': covered, 'text': text})
    return {'ok': True, 'passages': lines, 'covered_seconds': covered, 'provider': 'local_sensevoice_int8', 'source': 'local_asr', 'tone_or_music_understood': False}
if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('wav')
    parser.add_argument('model')
    parser.add_argument('tokens')
    args = parser.parse_args()
    try:
        print(json.dumps(transcribe(Path(args.wav), Path(args.model), Path(args.tokens)), ensure_ascii=False))
    except Exception as exc:
        print(json.dumps({'ok': False, 'reason': type(exc).__name__}))
        sys.exit(1)
