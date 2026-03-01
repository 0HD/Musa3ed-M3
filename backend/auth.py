"""
Musa3ed (M3) AI Assistant — Authentication & Security
=============================================
Multi-layer security implementation:
  - Password hashing (werkzeug/pbkdf2) with DB-backed user accounts
  - API key validation for ESP32 hardware endpoints
  - Session-based cookie authentication for dashboard/web access
  - Per-IP rate limiting with sliding window
  - Input sanitization and prompt-injection defence
  - Security headers on all responses

"""

import os, time, hmac, threading, re
from functools import wraps
from flask import request, jsonify, redirect

from database import (
    get_device_by_key, validate_session, create_session, delete_session,
    verify_user, create_user, get_user_device_id,
)

SECRET_KEY = os.getenv('SECRET_KEY', 'change-me-in-production')

# Rate limiting (in-memory, per-IP, sliding window)
_rate_lock = threading.Lock()
_rate_counts = {}
RATE_LIMIT = 60
RATE_WINDOW = 60


def _check_rate_limit(ip):
    """Return True if request is allowed, False if rate-limited."""
    now = time.time()
    with _rate_lock:
        if ip in _rate_counts:
            count, window_start = _rate_counts[ip]
            if now - window_start > RATE_WINDOW:
                _rate_counts[ip] = (1, now)
                return True
            if count >= RATE_LIMIT:
                return False
            _rate_counts[ip] = (count + 1, window_start)
            return True
        _rate_counts[ip] = (1, now)
        return True


def add_security_headers(response):
    """Attach hardening headers to every response."""
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['X-XSS-Protection'] = '1; mode=block'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    response.headers['Permissions-Policy'] = 'camera=(self), microphone=(self), geolocation=()'
    response.headers['Content-Security-Policy'] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src https://fonts.gstatic.com; "
        "img-src 'self' data:; "
        "connect-src 'self' ws: wss: http: https:; "
        "media-src 'self' blob:"
    )
    return response


def require_device_key(f):
    """Decorator: validate X-API-Key header against device table."""
    @wraps(f)
    def decorated(*args, **kwargs):
        key = request.headers.get('X-API-Key', '')
        if not key:
            return jsonify({'error': 'API key required'}), 401
        device = get_device_by_key(key)
        if not device:
            return jsonify({'error': 'invalid API key'}), 401
        request.device_id = device['id']
        return f(*args, **kwargs)
    return decorated


def require_login(f):
    """Decorator: require user login (session cookie or Bearer token).

    Sets request.user_id and request.device_id for downstream use.
    Does NOT accept device API keys — use require_auth for that.
    """
    @wraps(f)
    def decorated(*args, **kwargs):
        user_id = None
        # Try Bearer token first (explicit header beats implicit cookie)
        auth_header = request.headers.get('Authorization', '')
        if auth_header.startswith('Bearer '):
            user_id = validate_session(auth_header[7:])
        # Fall back to session cookie
        if not user_id:
            token = request.cookies.get('m3_session', '')
            user_id = validate_session(token) if token else None
        if not user_id:
            if request.accept_mimetypes.best == 'application/json':
                return jsonify({'error': 'login required'}), 401
            return redirect('/login')
        request.user_id = user_id
        request.device_id = get_user_device_id(user_id)
        return f(*args, **kwargs)
    return decorated


def _resolve_auth():
    """Try all auth methods. Returns (user_id, device_id) or (None, None).

    Priority: Bearer > API Key > Cookie (explicit headers beat implicit cookies).
    """
    # 1. Bearer token (SPA sends this explicitly — highest priority)
    auth_header = request.headers.get('Authorization', '')
    if auth_header.startswith('Bearer '):
        uid = validate_session(auth_header[7:])
        if uid:
            return uid, get_user_device_id(uid)

    # 2. X-API-Key (ESP32 device)
    key = request.headers.get('X-API-Key', '')
    if key:
        device = get_device_by_key(key)
        if device:
            return device.get('user_id'), device['id']

    # 3. Session cookie (same-origin browser fallback)
    token = request.cookies.get('m3_session', '')
    user_id = validate_session(token) if token else None
    if user_id:
        return user_id, get_user_device_id(user_id)

    return None, None


def require_auth(f):
    """Decorator: accept session cookie, Bearer token, or X-API-Key.

    Used for data routes that both the web companion app and ESP32
    devices need to access.
    """
    @wraps(f)
    def decorated(*args, **kwargs):
        user_id, device_id = _resolve_auth()
        if device_id:
            request.user_id = user_id
            request.device_id = device_id
            return f(*args, **kwargs)
        if request.accept_mimetypes.best == 'application/json':
            return jsonify({'error': 'authentication required'}), 401
        return redirect('/login')
    return decorated


def check_login(username, password):
    """Verify credentials against the users table.

    Returns (session_token, user_dict) or (None, None).
    """
    user = verify_user(username, password)
    if user:
        token = create_session(user['id'])
        return token, user
    return None, None


def do_register(username, password):
    """Register a new user. Returns user dict or raises ValueError."""
    if not username or len(username) < 3:
        raise ValueError('Username must be at least 3 characters')
    if not password or len(password) < 4:
        raise ValueError('Password must be at least 4 characters')
    if len(username) > 50:
        raise ValueError('Username too long')
    if not re.match(r'^[a-zA-Z0-9_-]+$', username):
        raise ValueError('Username may only contain letters, numbers, - and _')
    return create_user(username, password)


def do_logout(token):
    delete_session(token)


def validate_input_size(max_bytes):
    """Decorator: reject request bodies larger than max_bytes."""
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if request.content_length and request.content_length > max_bytes:
                return jsonify({
                    'error': f'payload too large (max {max_bytes // 1024}KB)'
                }), 413
            return f(*args, **kwargs)
        return decorated
    return decorator


def sanitize_text(text, max_len=500):
    """Clean and truncate text input."""
    if not isinstance(text, str):
        return ''
    cleaned = ''.join(
        c for c in text
        if c in ('\n', '\t') or (ord(c) >= 32 and ord(c) != 127)
    )
    return cleaned[:max_len]


def strip_action_injection(text):
    """Remove ACTION: lines from user-provided text to prevent prompt injection."""
    if not text:
        return text
    lines = text.split('\n')
    clean = [l for l in lines if not l.strip().upper().startswith('ACTION:')]
    return '\n'.join(clean)


def rate_limited(f):
    """Decorator: apply per-IP rate limiting."""
    @wraps(f)
    def decorated(*args, **kwargs):
        ip = request.remote_addr or '0.0.0.0'
        if not _check_rate_limit(ip):
            return jsonify({'error': 'rate limited', 'retry_after': RATE_WINDOW}), 429
        return f(*args, **kwargs)
    return decorated
