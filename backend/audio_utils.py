"""
M3 AI Assistant — Audio Utilities
===================================
Conversion between audio formats and binary response building.
"""

import struct
import numpy as np


def convert_to_8bit(pcm: bytes) -> bytes:
    """Convert 16-bit signed PCM to 8-bit unsigned for ESP32 PWM playback."""
    n = len(pcm) // 2
    samples = struct.unpack(f'<{n}h', pcm[:n * 2])
    out = bytearray(n)
    for i, s in enumerate(samples):
        out[i] = max(0, min(255, (s + 32768) >> 8))
    return bytes(out)


def build_response(text: str, audio: bytes) -> bytes:
    """Build binary response: [4B text_length LE][text UTF-8][audio 8-bit PCM]"""
    tb = text.encode('utf-8')
    return struct.pack('<I', len(tb)) + tb + audio


def compute_rms_wav(wav_data: bytes) -> float:
    """Compute RMS of WAV data (skipping 44-byte header). Uses numpy for speed."""
    if len(wav_data) <= 44:
        return 0.0
    samples = np.frombuffer(wav_data[44:], dtype=np.int16)
    if len(samples) == 0:
        return 0.0
    return float(np.sqrt(np.mean(samples.astype(np.float64) ** 2)))
