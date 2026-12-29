"""Murmur Windows · GPL-3.0. Offline voice worker, one process per recording.

Adapted from Murmur server/live_asr.py (join_pieces) and TranscriptionOutputFilter.swift,
2026-12-28. Streaming CTC replaces MLX and the second pass over the recording.
"""
from array import array
from pathlib import Path
import re
import struct
import sys

ROOT = Path(__file__).resolve().parent
RATE = 16000
CJK_END = re.compile(r"[\u3400-\u9fff][。.]$")


def join_pieces(pieces):
    """Windows adaptation. Keep paragraph breaks and literal brackets in spoken commands."""
    out = ""
    for index, (raw, pause) in enumerate(pieces):
        text = re.sub(r"[ \t]{2,}", " ", raw).strip()
        if not text:
            continue
        if index < len(pieces) - 1 and pause < 1.0 and CJK_END.search(text):
            text = text[:-1] + "，"
        if out and (out[-1].isascii() or text[0].isascii()) and not out[-1].isspace():
            out += " "
        out += text
    return out


def recognize(chunks):
    sys.path.insert(0, str(ROOT))
    import sherpa_onnx
    engine = sherpa_onnx.OnlineRecognizer.from_zipformer2_ctc(
        tokens=str(ROOT / "tokens.txt"), model=str(ROOT / "model.int8.onnx"),
        num_threads=2, provider="cpu", enable_endpoint_detection=True,
        rule2_min_trailing_silence=0.85, rule3_min_utterance_length=90,
    )
    stream = engine.create_stream()
    pieces = []
    for data, final in chunks:
        samples = [x / 32768 for x in array("h", data)]
        if final:
            samples.extend([0.0] * RATE)
        stream.accept_waveform(RATE, samples)
        if final:
            stream.input_finished()
        while engine.is_ready(stream):
            engine.decode_stream(stream)
        text = engine.get_result(stream)
        result = join_pieces(pieces + ([(text, 0)] if text else []))
        if not final and engine.is_endpoint(stream):
            if text:
                pieces.append((text.rstrip("。") + "。", 0.85))
            engine.reset(stream)
        yield result
        if final:
            return


def frames(source):
    while header := source.read(5):
        size, final = struct.unpack("<IB", header)
        if size > 32000 or size % 2:
            raise ValueError("Invalid PCM16 frame")
        data = source.read(size)
        if len(data) != size:
            return
        yield data, final


def wave_frames(path):
    import wave
    with wave.open(path, "rb") as audio:
        if audio.getparams()[:3] != (1, 2, RATE):
            raise ValueError("Expected mono 16 kHz PCM16 WAV")
        while data := audio.readframes(6400):
            yield data, False
        yield b"", True


if __name__ == "__main__":
    if len(sys.argv) == 2:
        for transcript in recognize(wave_frames(sys.argv[1])):
            pass
        sys.stdout.buffer.write(transcript.encode("utf-8") + b"\n")
    else:
        for transcript in recognize(frames(sys.stdin.buffer)):
            sys.stdout.buffer.write(transcript.encode("utf-8") + b"\n")
            sys.stdout.buffer.flush()
