"""Shared test fixtures for M3 backend tests."""

import os, sys, json, tempfile
import pytest

# Add backend to path so imports work
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

# Override DB path BEFORE importing anything else
import config
_test_db_counter = 0


@pytest.fixture(autouse=True)
def isolate_db(tmp_path, monkeypatch):
    """Each test gets its own temporary SQLite database."""
    global _test_db_counter
    _test_db_counter += 1
    db_path = str(tmp_path / f'test_{_test_db_counter}.db')
    monkeypatch.setattr('database.DB_PATH', db_path)
    # Re-init the thread-local connection
    import database
    if hasattr(database._local, 'conn') and database._local.conn:
        database._local.conn.close()
    database._local.conn = None
    database.DB_PATH = db_path
    database.init_db()
    yield tmp_path
    # Cleanup
    if hasattr(database._local, 'conn') and database._local.conn:
        database._local.conn.close()
        database._local.conn = None


@pytest.fixture
def sample_wav():
    """Generate a minimal valid WAV file (1 second of silence at 8kHz)."""
    import struct
    sample_rate = 8000
    num_samples = sample_rate  # 1 second
    data_size = num_samples * 2
    total_size = data_size + 44

    header = b'RIFF'
    header += struct.pack('<I', total_size - 8)
    header += b'WAVEfmt '
    header += struct.pack('<I', 16)          # subchunk1 size
    header += struct.pack('<H', 1)           # PCM format
    header += struct.pack('<H', 1)           # mono
    header += struct.pack('<I', sample_rate)
    header += struct.pack('<I', sample_rate * 2)  # byte rate
    header += struct.pack('<H', 2)           # block align
    header += struct.pack('<H', 16)          # bits per sample
    header += b'data'
    header += struct.pack('<I', data_size)
    # Silent audio (zeros)
    audio = b'\x00\x00' * num_samples
    return header + audio


@pytest.fixture
def sample_wav_loud():
    """Generate a WAV file with loud tone (high RMS)."""
    import struct
    import math
    sample_rate = 8000
    num_samples = sample_rate
    data_size = num_samples * 2
    total_size = data_size + 44

    header = b'RIFF'
    header += struct.pack('<I', total_size - 8)
    header += b'WAVEfmt '
    header += struct.pack('<I', 16)
    header += struct.pack('<H', 1)
    header += struct.pack('<H', 1)
    header += struct.pack('<I', sample_rate)
    header += struct.pack('<I', sample_rate * 2)
    header += struct.pack('<H', 2)
    header += struct.pack('<H', 16)
    header += b'data'
    header += struct.pack('<I', data_size)
    # 440Hz sine wave at ~80% amplitude
    audio = b''
    for i in range(num_samples):
        sample = int(26000 * math.sin(2 * math.pi * 440 * i / sample_rate))
        audio += struct.pack('<h', sample)
    return header + audio
