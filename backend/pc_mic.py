"""
M3 AI Assistant — PC Microphone Recording (Optional)
=====================================================
Async voice recording from the host PC's microphone.
Requires sounddevice and numpy (optional dependencies).
"""

import os, io, wave, time, traceback
import numpy as np
import sounddevice as sd

import state
from config import BASE_DIR
from ai import text_to_speech, process_voice
from audio_utils import build_response

MIC_RATE = 16000
MIC_MAX  = 10
SIL_RMS  = 350
SIL_SEC  = 1.2
MIN_SP   = 0.8


def audio_to_wav(arr):
    """Convert numpy int16 array to WAV bytes."""
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(MIC_RATE)
        w.writeframes(arr.tobytes())
    return buf.getvalue()


def record_mic():
    """Record from PC mic with silence detection. Returns numpy int16 array."""
    chunk_ms = 100
    chunk_sz = int(MIC_RATE * chunk_ms / 1000)
    max_ch = int(MIC_MAX * 1000 / chunk_ms)
    sil_ch = int(SIL_SEC * 1000 / chunk_ms)
    min_ch = int(MIN_SP * 1000 / chunk_ms)
    chunks = []
    speech = False
    sil = 0
    print('[MIC-PC] Recording...')
    with sd.InputStream(samplerate=MIC_RATE, channels=1, dtype='int16') as s:
        for _ in range(max_ch):
            if state.rec_cancel.is_set():
                break
            data, _ = s.read(chunk_sz)
            chunks.append(data.copy())
            rms = float(np.sqrt(np.mean(data.astype(np.float64) ** 2)))
            if rms > SIL_RMS:
                speech = True
                sil = 0
            elif speech and len(chunks) > min_ch:
                sil += 1
            if sil >= sil_ch:
                break
    return np.concatenate(chunks) if chunks else np.zeros(MIC_RATE, dtype=np.int16)


def run_voice_async():
    """Full async pipeline: record → process → store result in state."""
    try:
        with state.rec_lock:
            state.rec_status = 'recording'
        state.rec_cancel.clear()

        arr = record_mic()
        if state.rec_cancel.is_set():
            with state.rec_lock:
                state.rec_status = 'cancelled'
            return

        rms = float(np.sqrt(np.mean(arr.astype(np.float64) ** 2)))
        if rms < SIL_RMS:
            t = "I didn't catch that. Please speak clearly and try again."
            audio = text_to_speech(t)
            device_id = getattr(state, 'pc_mic_device_id', None) or 'default'
            state.set_last_response(device_id, {'text': t, 'timestamp': time.time(), 'mode': 'voice'})
            with state.rec_lock:
                state.rec_result = build_response(t, audio)
                state.rec_status = 'done'
            return

        with state.rec_lock:
            state.rec_status = 'processing'

        wav = audio_to_wav(arr)
        with open(os.path.join(BASE_DIR, 'debug_mic.wav'), 'wb') as f:
            f.write(wav)

        device_id = getattr(state, 'pc_mic_device_id', None) or 'default'
        resp, clean = process_voice(wav, 'pc', device_id)
        state.set_last_response(device_id, {'text': clean, 'timestamp': time.time(), 'mode': 'voice'})

        with state.rec_lock:
            state.rec_result = resp
            state.rec_status = 'done'

    except Exception as e:
        print(f'[ERROR] voice: {e}')
        traceback.print_exc()
        err = f'Error: {str(e)[:80]}'
        try:
            audio = text_to_speech('An error occurred.')
        except Exception:
            audio = b''
        device_id = getattr(state, 'pc_mic_device_id', None) or 'default'
        state.set_last_response(device_id, {'text': err, 'timestamp': time.time(), 'mode': 'error'})
        with state.rec_lock:
            state.rec_result = build_response(err, audio)
            state.rec_status = 'error'
