"""
M3 AI Assistant — Gemini AI Integration
=========================================
Chat (voice + camera) and text-to-speech via Google Gemini.

"""

import time
from google import genai
from google.genai import types

from config import GEMINI_API_KEY, TTS_VOICE, TTS_MODEL, CHAT_MODEL, ENABLE_GROUNDING
from memory import build_context, add_history
from actions import parse_and_execute_actions
from audio_utils import convert_to_8bit, build_response

_client = None


def _get_client():
    global _client
    if _client is None:
        if not GEMINI_API_KEY:
            raise RuntimeError('GEMINI_API_KEY is not set')
        _client = genai.Client(api_key=GEMINI_API_KEY)
    return _client


CAM_PROMPTS = {
    'analyze':  'Describe what you see in ONE sentence.',
    'describe': 'Give a brief, vivid scene description in ONE sentence.',
    'read':     'Read and repeat any text visible. If none, say "No text visible."',
    'identify': 'Identify the main object. Name it, then describe it briefly.',
}


def text_to_speech(text: str) -> bytes:
    """Convert text to 8-bit unsigned PCM audio via Gemini TTS."""
    clean = '\n'.join(l for l in text.split('\n') if not l.strip().startswith('ACTION:'))
    clean = clean.strip()
    if not clean:
        clean = 'Done.'
    r = _get_client().models.generate_content(
        model=TTS_MODEL, contents=clean,
        config=types.GenerateContentConfig(
            response_modalities=['AUDIO'],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=TTS_VOICE)
                )
            ),
        ),
    )
    raw = r.candidates[0].content.parts[0].inline_data.data
    return convert_to_8bit(raw)


def process_voice(wav_data, source='pc', device_id='default'):
    """Process WAV audio through Gemini chat + TTS.
    Returns (binary_response, clean_text).
    """
    history = add_history.__module__  # force import check
    from memory import get_history
    recent = get_history(device_id)
    last_user_msg = ''
    for h in reversed(recent):
        if h['role'] == 'user' and not h['text'].startswith('['):
            last_user_msg = h['text']
            break

    context = build_context(device_id, user_message=last_user_msg)
    gen_kw = {
        'model': CHAT_MODEL,
        'contents': [types.Content(parts=[
            types.Part(inline_data=types.Blob(mime_type='audio/wav', data=wav_data)),
            types.Part(text=context),
        ])],
    }
    if ENABLE_GROUNDING:
        try:
            gen_kw['config'] = types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())]
            )
        except Exception:
            pass
    r = _get_client().models.generate_content(**gen_kw)
    ai_text = r.text.strip()
    print(f'[AI] {ai_text}')
    add_history('user', f'[audio from {source}]', device_id)

    clean_text = parse_and_execute_actions(ai_text, device_id)
    add_history('assistant', clean_text, device_id)

    audio = text_to_speech(clean_text)
    return build_response(clean_text, audio), clean_text


def process_camera(jpeg_data, mode='analyze', device_id='default'):
    """Process JPEG image through Gemini vision + TTS.
    Returns (binary_response, clean_text).
    """
    context = build_context(device_id, user_message=f'camera {mode}')
    prompt = CAM_PROMPTS.get(mode, CAM_PROMPTS['analyze'])
    r = _get_client().models.generate_content(
        model=CHAT_MODEL,
        contents=[types.Content(parts=[
            types.Part(inline_data=types.Blob(mime_type='image/jpeg', data=jpeg_data)),
            types.Part(text=f'{context}\n\nCAMERA MODE: {mode}\n{prompt}'),
        ])],
    )
    ai_text = r.text.strip()
    clean_text = parse_and_execute_actions(ai_text, device_id)
    add_history('user', f'[camera: {mode}]', device_id)
    add_history('assistant', clean_text, device_id)

    audio = text_to_speech(clean_text)
    return build_response(clean_text, audio), clean_text


def _transcribe_wav(wav_data):
    """Return transcript of WAV using Gemini. One short utterance."""
    r = _get_client().models.generate_content(
        model=CHAT_MODEL,
        contents=[types.Content(parts=[
            types.Part(inline_data=types.Blob(mime_type='audio/wav', data=wav_data)),
            types.Part(text='What did the user say? Reply with only the exact words, one short sentence.'),
        ])],
    )
    return (r.text or '').strip() or 'Describe this image.'


def process_camera_with_instruction(jpeg_data, instruction, device_id='default'):
    """Vision with free-form user instruction (e.g. from voice). Returns (binary_response, clean_text)."""
    context = build_context(device_id, user_message=instruction)
    prompt = f'About this image, the user said: "{instruction}". Do exactly that. Reply in one or two short sentences.'
    r = _get_client().models.generate_content(
        model=CHAT_MODEL,
        contents=[types.Content(parts=[
            types.Part(inline_data=types.Blob(mime_type='image/jpeg', data=jpeg_data)),
            types.Part(text=f'{context}\n\n{prompt}'),
        ])],
    )
    ai_text = r.text.strip()
    clean_text = parse_and_execute_actions(ai_text, device_id)
    add_history('user', f'[camera+voice: {instruction[:80]}]', device_id)
    add_history('assistant', clean_text, device_id)
    audio = text_to_speech(clean_text)
    return build_response(clean_text, audio), clean_text


def process_camera_with_voice(jpeg_data, wav_data, device_id='default'):
    """Transcribe WAV and run vision with that instruction. Returns (binary_response, clean_text)."""
    instruction = _transcribe_wav(wav_data)
    return process_camera_with_instruction(jpeg_data, instruction, device_id)
