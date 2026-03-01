"""
M3 AI Assistant — Configuration
================================
Loads environment variables, sets up paths and model constants.
"""

import os
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, '..', '.env'))

GEMINI_API_KEY = os.getenv('GEMINI_API_KEY', '')
if not GEMINI_API_KEY:
    print('WARNING: GEMINI_API_KEY not set — AI features will fail at runtime')
    # Do NOT exit: allows test suite to import the module without a live key

TTS_VOICE  = 'Kore'
TTS_MODEL  = 'gemini-2.5-flash-preview-tts'
CHAT_MODEL = 'gemini-2.5-flash'

# Web search grounding (Gemini Google Search). Set M3_GROUNDING=1 to enable. Uses paid quota.
ENABLE_GROUNDING = os.getenv('M3_GROUNDING', '0').lower() in ('1', 'true', 'yes')

DATA_DIR = os.path.join(BASE_DIR, 'data')
os.makedirs(DATA_DIR, exist_ok=True)
