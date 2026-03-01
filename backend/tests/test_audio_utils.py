"""Tests for audio_utils module."""

import struct
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from audio_utils import convert_to_8bit, build_response, compute_rms_wav


class TestConvertTo8Bit:
    def test_silence_becomes_128(self):
        """16-bit silence (0) should map to 8-bit midpoint (128)."""
        pcm = struct.pack('<4h', 0, 0, 0, 0)
        result = convert_to_8bit(pcm)
        assert result == bytes([128, 128, 128, 128])

    def test_max_positive(self):
        """Max positive 16-bit (32767) should map to 255."""
        pcm = struct.pack('<h', 32767)
        result = convert_to_8bit(pcm)
        assert result[0] == 255

    def test_max_negative(self):
        """Max negative 16-bit (-32768) should map to 0."""
        pcm = struct.pack('<h', -32768)
        result = convert_to_8bit(pcm)
        assert result[0] == 0

    def test_preserves_length(self):
        """Output should have half the bytes of input."""
        pcm = b'\x00' * 200
        result = convert_to_8bit(pcm)
        assert len(result) == 100

    def test_empty_input(self):
        result = convert_to_8bit(b'')
        assert result == b''

    def test_odd_byte_count(self):
        """Odd input length should drop the trailing byte."""
        pcm = struct.pack('<2h', 0, 0) + b'\xff'  # 5 bytes
        result = convert_to_8bit(pcm)
        assert len(result) == 2


class TestBuildResponse:
    def test_format(self):
        """Response should be [4B text_len LE][text][audio]."""
        resp = build_response('Hi', b'\x80\x80')
        text_len = struct.unpack('<I', resp[:4])[0]
        assert text_len == 2
        assert resp[4:6] == b'Hi'
        assert resp[6:] == b'\x80\x80'

    def test_empty_text(self):
        resp = build_response('', b'\x01')
        text_len = struct.unpack('<I', resp[:4])[0]
        assert text_len == 0
        assert resp[4:] == b'\x01'

    def test_empty_audio(self):
        resp = build_response('test', b'')
        text_len = struct.unpack('<I', resp[:4])[0]
        assert text_len == 4
        assert resp[4:] == b'test'

    def test_unicode_text(self):
        resp = build_response('مرحبا', b'')
        text_len = struct.unpack('<I', resp[:4])[0]
        text_bytes = 'مرحبا'.encode('utf-8')
        assert text_len == len(text_bytes)
        assert resp[4:4 + text_len] == text_bytes


class TestComputeRmsWav:
    def test_silence(self, sample_wav):
        """Silent WAV should have RMS of 0."""
        rms = compute_rms_wav(sample_wav)
        assert rms == 0.0

    def test_loud_signal(self, sample_wav_loud):
        """Loud WAV should have high RMS."""
        rms = compute_rms_wav(sample_wav_loud)
        assert rms > 10000

    def test_too_short(self):
        """WAV shorter than header should return 0."""
        assert compute_rms_wav(b'RIFF') == 0.0
        assert compute_rms_wav(b'') == 0.0

    def test_header_only(self):
        """44-byte header with no audio data."""
        assert compute_rms_wav(b'\x00' * 44) == 0.0
