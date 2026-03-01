"""
Musa3ed (M3) AI Assistant — Backend Server
==================================
Flask REST API serving the ESP32 wearable AI assistant and the web
companion app. All business logic lives in dedicated modules; this file
is routes and request handling only.

"""

import os, time, threading, traceback, logging, base64

from flask import (
    Flask, Response, request, jsonify, send_file,
    make_response, redirect, render_template_string,
)

from config import BASE_DIR, CHAT_MODEL, TTS_MODEL, TTS_VOICE
from database import (
    init_db, get_reminders, add_reminder, delete_reminder, update_reminder, toggle_reminder,
    get_due_reminders, get_alarms, add_alarm, delete_alarm, update_alarm, toggle_alarm,
    get_firing_alarms, get_device_ids_with_reminders_or_alarms,
    get_contacts, add_contact, delete_contact, update_contact,
    get_notes, add_note, update_note, delete_note,
    get_tasks, add_task, update_task, toggle_task, delete_task,
    get_history, clear_history, get_profile, update_profile,
    register_device, list_devices, get_user_devices,
    create_session, get_device_user_id,
    add_message, get_messages_for_user, mark_message_read,
)
from memory import (
    build_context, add_history,
    get_all_knowledge, search_knowledge, get_knowledge_stats,
    add_knowledge, delete_knowledge,
)
from audio_utils import build_response, compute_rms_wav
from ai import text_to_speech, process_voice, process_camera
from screen import render_oled_png
from auth import (
    require_device_key, require_login, require_auth, rate_limited,
    validate_input_size, sanitize_text, strip_action_injection,
    check_login, do_register, do_logout, add_security_headers,
)
import state

logging.getLogger('werkzeug').setLevel(logging.ERROR)

FRONTEND_DIR = os.path.join(os.path.dirname(BASE_DIR), 'frontend')

app = Flask(__name__, static_folder=FRONTEND_DIR, static_url_path='/static')
app.config['MAX_CONTENT_LENGTH'] = 8 * 1024 * 1024

ALLOWED_ORIGINS = os.getenv('ALLOWED_ORIGINS', '*').split(',')


@app.before_request
def handle_preflight():
    """Handle CORS preflight OPTIONS requests."""
    if request.method == 'OPTIONS':
        resp = app.make_default_options_response()
        origin = request.headers.get('Origin')
        if origin and (origin in ALLOWED_ORIGINS or '*' in ALLOWED_ORIGINS):
            resp.headers['Access-Control-Allow-Origin'] = origin
        resp.headers['Access-Control-Allow-Methods'] = 'GET, POST, PUT, DELETE, OPTIONS'
        resp.headers['Access-Control-Allow-Headers'] = 'Content-Type, X-API-Key, Authorization'
        resp.headers['Access-Control-Allow-Credentials'] = 'true'
        resp.headers['Access-Control-Max-Age'] = '3600'
        return resp


@app.after_request
def after_request_handler(response):
    """CORS + security headers on every response."""
    origin = request.headers.get('Origin')
    if origin and (origin in ALLOWED_ORIGINS or '*' in ALLOWED_ORIGINS):
        response.headers['Access-Control-Allow-Origin'] = origin
    elif '*' in ALLOWED_ORIGINS:
        response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Allow-Methods'] = 'GET, POST, PUT, DELETE, OPTIONS'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type, X-API-Key, Authorization'
    response.headers['Access-Control-Allow-Credentials'] = 'true'
    add_security_headers(response)
    return response


try:
    from pc_mic import run_voice_async
    PC_MIC_AVAILABLE = True
except ImportError:
    PC_MIC_AVAILABLE = False


# ── Voice: ESP32 MAX9814 Audio ──────────────────────────

@app.route('/ask-esp32-audio', methods=['POST'])
@require_device_key
@rate_limited
@validate_input_size(2 * 1024 * 1024)
def ask_esp32_audio():
    """Accept raw WAV from ESP32, return binary response (text + 8-bit PCM)."""
    device_id = getattr(request, 'device_id', 'default')
    wav_data = request.get_data()
    print(f'[ESP32] {len(wav_data)} bytes WAV (device={device_id})')

    with open(os.path.join(BASE_DIR, 'debug_esp32.wav'), 'wb') as f:
        f.write(wav_data)

    try:
        rms = compute_rms_wav(wav_data)
        print(f'[ESP32] RMS={rms:.0f}')

        if rms < 300:
            t = "I didn't catch that. Please speak a bit louder."
            add_history('user', '[silent recording]', device_id)
            add_history('assistant', t, device_id)
            audio = text_to_speech(t)
            state.set_last_response(device_id, {
                'text': t, 'timestamp': time.time(), 'mode': 'voice'
            })
            return Response(
                build_response(t, audio), mimetype='application/octet-stream'
            )

        resp, clean = process_voice(wav_data, 'esp32', device_id)
        state.set_last_response(device_id, {
            'text': clean, 'timestamp': time.time(), 'mode': 'voice'
        })
        return Response(resp, mimetype='application/octet-stream')

    except Exception as e:
        print(f'[ERROR] esp32: {e}')
        traceback.print_exc()
        err = f'Error: {str(e)[:80]}'
        try:
            audio = text_to_speech('An error occurred.')
        except Exception:
            audio = b''
        state.set_last_response(device_id, {
            'text': err, 'timestamp': time.time(), 'mode': 'error'
        })
        return Response(
            build_response(err, audio), mimetype='application/octet-stream'
        )


# ── Voice: Web Audio (Browser Companion) ────────────────

@app.route('/ask-web-audio', methods=['POST'])
@require_auth
@rate_limited
@validate_input_size(4 * 1024 * 1024)
def ask_web_audio():
    """Accept WAV from web companion app, return JSON with text + base64 audio."""
    device_id = getattr(request, 'device_id', 'default')
    wav_data = request.get_data()
    print(f'[WEB] {len(wav_data)} bytes WAV (device={device_id})')

    try:
        rms = compute_rms_wav(wav_data)
        print(f'[WEB] RMS={rms:.0f}')

        if rms < 300:
            t = "I didn't catch that. Please speak a bit louder."
            add_history('user', '[silent recording]', device_id)
            add_history('assistant', t, device_id)
            try:
                audio = text_to_speech(t)
                audio_b64 = base64.b64encode(audio).decode('ascii')
            except Exception:
                audio_b64 = ''
            return jsonify({'text': t, 'audio': audio_b64})

        resp_bin, clean = process_voice(wav_data, 'web', device_id)
        state.set_last_response(device_id, {
            'text': clean, 'timestamp': time.time(), 'mode': 'voice'
        })

        import struct
        text_len = struct.unpack('<I', resp_bin[:4])[0]
        audio_bytes = resp_bin[4 + text_len:]
        audio_b64 = base64.b64encode(audio_bytes).decode('ascii')

        return jsonify({'text': clean, 'audio': audio_b64})

    except Exception as e:
        print(f'[ERROR] web audio: {e}')
        traceback.print_exc()
        return jsonify({'text': f'Error: {str(e)[:80]}', 'audio': ''}), 500


@app.route('/ask-silent')
@require_device_key
def ask_silent():
    t = "I didn't catch that. Please try speaking again."
    try:
        audio = text_to_speech(t)
    except Exception:
        audio = b''
    return Response(build_response(t, audio), mimetype='application/octet-stream')


# ── Voice: PC Mic (async, optional) ─────────────────────

@app.route('/ask-start')
@require_login
def ask_start():
    if not PC_MIC_AVAILABLE:
        return jsonify({'status': 'error', 'msg': 'sounddevice not installed'}), 501
    with state.rec_lock:
        if state.rec_status in ('recording', 'processing'):
            return jsonify({'status': 'busy'})
        state.rec_status = 'idle'
        state.rec_result = None
        state.pc_mic_device_id = getattr(request, 'device_id', None) or 'default'
    threading.Thread(target=run_voice_async, daemon=True).start()
    return jsonify({'status': 'recording'})


@app.route('/ask-status')
@require_login
def ask_status():
    with state.rec_lock:
        return state.rec_status


@app.route('/ask-result')
@require_login
def ask_result():
    with state.rec_lock:
        if state.rec_status != 'done' or state.rec_result is None:
            return 'not ready', 503
        data = state.rec_result
        state.rec_result = None
    return Response(data, mimetype='application/octet-stream')


@app.route('/ask-cancel', methods=['POST'])
@require_login
def ask_cancel():
    state.rec_cancel.set()
    with state.rec_lock:
        state.rec_status = 'cancelled'
    return jsonify({'status': 'cancelled'})


# ── Camera ───────────────────────────────────────────────

@app.route('/see-cache', methods=['POST'])
@require_device_key
@rate_limited
@validate_input_size(5 * 1024 * 1024)
def see_cache():
    """Store camera image only (no AI). Used so device can choose action after capture."""
    device_id = getattr(request, 'device_id', 'default')
    jpeg = request.get_data()
    if not jpeg:
        return jsonify({'error': 'no image'}), 400
    with state.last_camera_lock:
        state.last_camera_jpeg[device_id] = jpeg
    with open(os.path.join(BASE_DIR, 'debug_camera.jpg'), 'wb') as f:
        f.write(jpeg)
    print(f'[CAM] cached {len(jpeg)}B for {device_id}')
    return '', 200


@app.route('/see-with-voice', methods=['POST'])
@require_device_key
@rate_limited
@validate_input_size(2 * 1024 * 1024)
def see_with_voice():
    """Process cached image + voice WAV: transcribe voice and run vision with that instruction."""
    device_id = getattr(request, 'device_id', 'default')
    wav = request.get_data()
    if not wav:
        return Response(
            build_response("No voice recording.", b''),
            mimetype='application/octet-stream',
        ), 200
    with state.last_camera_lock:
        jpeg = state.last_camera_jpeg.get(device_id)
    if not jpeg:
        return Response(
            build_response("Take a photo first, then attach voice.", b''),
            mimetype='application/octet-stream',
        ), 200
    try:
        from ai import process_camera_with_voice
        resp, clean = process_camera_with_voice(jpeg, wav, device_id)
        state.set_last_response(device_id, {
            'text': clean, 'timestamp': time.time(), 'mode': 'cam:voice'
        })
        return Response(resp, mimetype='application/octet-stream')
    except Exception as e:
        print(f'[ERROR] see-with-voice: {e}')
        traceback.print_exc()
        err = f'Error: {str(e)[:60]}'
        return Response(
            build_response(err, b''), mimetype='application/octet-stream'
        )


@app.route('/see', methods=['POST'])
@require_device_key
@rate_limited
@validate_input_size(5 * 1024 * 1024)
def see():
    device_id = getattr(request, 'device_id', 'default')
    jpeg = request.get_data()
    # Empty body: use cached image (post-capture "choose mode" without re-upload)
    if not jpeg:
        with state.last_camera_lock:
            jpeg = state.last_camera_jpeg.get(device_id, b'')
        if not jpeg:
            return Response(
                build_response("No photo. Take one first.", b''),
                mimetype='application/octet-stream',
            ), 200
    else:
        with state.last_camera_lock:
            state.last_camera_jpeg[device_id] = jpeg
        with open(os.path.join(BASE_DIR, 'debug_camera.jpg'), 'wb') as f:
            f.write(jpeg)

    mode = request.args.get('mode', 'analyze')
    valid_modes = ('analyze', 'describe', 'read', 'identify')
    if mode not in valid_modes:
        mode = 'analyze'

    print(f'[CAM] {len(jpeg)}B mode={mode}')

    try:
        resp, clean = process_camera(jpeg, mode, device_id)
        state.set_last_response(device_id, {
            'text': clean, 'timestamp': time.time(), 'mode': f'cam:{mode}'
        })
        return Response(resp, mimetype='application/octet-stream')
    except Exception as e:
        print(f'[ERROR] cam: {e}')
        traceback.print_exc()
        err = f'Error: {str(e)[:60]}'
        state.set_last_response(device_id, {
            'text': err, 'timestamp': time.time(), 'mode': 'error'
        })
        return Response(
            build_response(err, b''), mimetype='application/octet-stream'
        )


# ── Screen Mirror ────────────────────────────────────────

@app.route('/screen-update', methods=['POST'])
@require_device_key
def screen_update():
    data = request.get_data()
    if len(data) == 1024:
        state.set_screen_buf(request.device_id, data)
    return 'OK'


@app.route('/screen')
@require_auth
def get_screen():
    fb = state.get_screen_buf(request.device_id)
    buf = render_oled_png(fb)
    return send_file(buf, mimetype='image/png')


# ── App Data (CRUD) ─────────────────────────────────────
# All routes use request.device_id set by require_auth
# require_auth accepts both session cookies (web) and API keys (ESP32)

@app.route('/reminders-and-tasks', methods=['GET'])
@require_auth
def reminders_and_tasks_route():
    """Combined reminders + tasks for device (fmt=lines). R|id|text and T|id|title."""
    did = request.device_id
    if request.args.get('fmt') != 'lines':
        return jsonify({'error': 'use fmt=lines'}), 400
    lines = []
    for r in get_reminders(did):
        lines.append(f'R|{r["id"]}|{r.get("text", "?")}')
    for t in get_tasks(did):
        lines.append(f'T|{t["id"]}|{t.get("title", "?")}')
    return '\n'.join(lines) if lines else 'No items yet.\nUse Voice to add!'


@app.route('/reminders', methods=['GET', 'POST', 'PUT', 'DELETE'])
@require_auth
def reminders_route():
    did = request.device_id
    if request.method == 'GET':
        items = get_reminders(did)
        if request.args.get('fmt') == 'json':
            return jsonify(items)
        if request.args.get('fmt') == 'lines':
            return '\n'.join(f'{i["id"]}|{i.get("text", "?")}' for i in items)
        if not items:
            return 'No reminders yet.\nSay "remind me to..." in Voice!'
        return '\n'.join(f'\u2022 {i.get("text", "?")}' for i in items)
    if request.method == 'POST':
        body = request.get_json() or {}
        text = sanitize_text(body.get('text', ''), 500)
        if not text:
            return jsonify({'error': 'text required'}), 400
        due_date = sanitize_text(body.get('due_date', ''), 20) or None
        priority = sanitize_text(body.get('priority', 'medium'), 10)
        item = add_reminder(text, did, due_date=due_date, priority=priority)
        return jsonify(item)
    if request.method == 'PUT':
        body = request.get_json() or {}
        rid = body.get('id', '')
        if not rid:
            return jsonify({'error': 'id required'}), 400
        kwargs = {}
        if 'text' in body:
            kwargs['text'] = sanitize_text(body['text'], 500)
        if 'due_date' in body:
            kwargs['due_date'] = sanitize_text(body['due_date'], 20) or None
        if 'priority' in body:
            kwargs['priority'] = sanitize_text(body['priority'], 10)
        if 'completed' in body:
            kwargs['completed'] = 1 if body['completed'] else 0
        item = update_reminder(rid, did, **kwargs)
        if not item:
            return jsonify({'error': 'not found'}), 404
        return jsonify(item)
    rid = request.args.get('id', '')
    if not rid:
        return jsonify({'error': 'valid id required'}), 400
    delete_reminder(rid, did)
    return jsonify({'status': 'ok'})


@app.route('/alarms', methods=['GET', 'POST', 'PUT', 'DELETE'])
@require_auth
def alarms_route():
    did = request.device_id
    if request.method == 'GET':
        items = get_alarms(did)
        if request.args.get('fmt') == 'json':
            return jsonify(items)
        if request.args.get('fmt') == 'lines':
            return '\n'.join(
                f'{i["id"]}|{i.get("time", "?")} {i.get("text", "")}'.strip()
                for i in items
            )
        if not items:
            return 'No alarms yet.\nSay "set alarm at..." in Voice!'
        return '\n'.join(
            f'\u2022 {i.get("time", "?")} {i.get("text", "")}' for i in items
        )
    if request.method == 'POST':
        body = request.get_json() or {}
        alarm_time = sanitize_text(body.get('time', ''), 20)
        text = sanitize_text(body.get('text', ''), 200)
        if not alarm_time:
            return jsonify({'error': 'time required'}), 400
        repeat = sanitize_text(body.get('repeat', 'none'), 20)
        item = add_alarm(alarm_time, text, did, repeat=repeat)
        return jsonify(item)
    if request.method == 'PUT':
        body = request.get_json() or {}
        aid = body.get('id', '')
        if not aid:
            return jsonify({'error': 'id required'}), 400
        kwargs = {}
        if 'time' in body:
            kwargs['time'] = sanitize_text(body['time'], 20)
        if 'text' in body:
            kwargs['text'] = sanitize_text(body['text'], 200)
        if 'repeat' in body:
            kwargs['repeat'] = sanitize_text(body['repeat'], 20)
        if 'enabled' in body:
            kwargs['enabled'] = 1 if body['enabled'] else 0
        item = update_alarm(aid, did, **kwargs)
        if not item:
            return jsonify({'error': 'not found'}), 404
        return jsonify(item)
    aid = request.args.get('id', '')
    if not aid:
        return jsonify({'error': 'valid id required'}), 400
    delete_alarm(aid, did)
    return jsonify({'status': 'ok'})


@app.route('/contacts', methods=['GET', 'POST', 'PUT', 'DELETE'])
@require_auth
def contacts_route():
    did = request.device_id
    if request.method == 'GET':
        items = get_contacts(did)
        if request.args.get('fmt') == 'json':
            return jsonify(items)
        if request.args.get('fmt') == 'lines':
            return '\n'.join(
                f'{i["id"]}|{i.get("name", "?")}|{i.get("user_id") or ""}' for i in items
            )
        return '\n'.join(f'\u2022 {i.get("name", "?")}' for i in items)
    if request.method == 'POST':
        body = request.get_json() or {}
        name = sanitize_text(body.get('name', ''), 100)
        phone = sanitize_text(body.get('phone', ''), 20)
        if not name:
            return jsonify({'error': 'name required'}), 400
        email = sanitize_text(body.get('email', ''), 100)
        birthday = sanitize_text(body.get('birthday', ''), 20)
        relationship = sanitize_text(body.get('relationship', ''), 50)
        notes = sanitize_text(body.get('notes', ''), 500)
        item = add_contact(name, did, phone=phone, email=email, birthday=birthday,
                           relationship=relationship, notes=notes)
        return jsonify(item)
    if request.method == 'PUT':
        body = request.get_json() or {}
        cid = body.get('id', '')
        if not cid:
            return jsonify({'error': 'id required'}), 400
        kwargs = {}
        for field in ('name', 'phone', 'email', 'birthday', 'relationship', 'notes', 'user_id'):
            if field in body:
                if field == 'user_id':
                    kwargs[field] = sanitize_text(str(body[field] or ''), 64) or None
                else:
                    max_len = {'name': 100, 'phone': 20, 'email': 100,
                               'birthday': 20, 'relationship': 50, 'notes': 500}
                    kwargs[field] = sanitize_text(body[field], max_len.get(field, 200))
        item = update_contact(cid, did, **kwargs)
        if not item:
            return jsonify({'error': 'not found'}), 404
        return jsonify(item)
    cid = request.args.get('id', '')
    if not cid:
        return jsonify({'error': 'valid id required'}), 400
    delete_contact(cid, did)
    return jsonify({'status': 'ok'})


# ── Messages (user-to-user, e.g. family -> device user) ───

@app.route('/messages', methods=['GET', 'POST'])
@require_auth
def messages_route():
    """GET: inbox for current user. POST: send message (body + to_user_id, or audio/wav + to_user_id)."""
    if request.method == 'GET':
        user_id = getattr(request, 'user_id', None)
        if not user_id:
            return jsonify({'error': 'login required for inbox'}), 401
        unread_only = request.args.get('unread') == '1'
        items = get_messages_for_user(user_id, limit=80, unread_only=unread_only)
        return jsonify(items)
    # POST: send message
    from_user_id = getattr(request, 'user_id', None) or get_device_user_id(getattr(request, 'device_id', ''))
    if not from_user_id:
        return jsonify({'error': 'device must be linked to a user to send messages'}), 403
    to_user_id = request.args.get('to_user_id') or (request.get_json() or {}).get('to_user_id')
    body = ''
    if request.content_type and 'audio' in request.content_type:
        wav = request.get_data()
        if wav:
            try:
                from ai import _transcribe_wav
                body = _transcribe_wav(wav)
            except Exception as e:
                print(f'[messages] transcribe: {e}')
                body = '[voice message]'
    else:
        body = (request.get_json() or {}).get('body', '')
    if not to_user_id:
        return jsonify({'error': 'to_user_id required'}), 400
    if not body:
        return jsonify({'error': 'body required'}), 400
    to_user_id = sanitize_text(str(to_user_id), 64)
    add_message(from_user_id, to_user_id, body, device_id=getattr(request, 'device_id', None))
    return jsonify({'status': 'ok'})


@app.route('/messages/<mid>/read', methods=['POST', 'PUT'])
@require_login
def message_mark_read(mid):
    mark_message_read(sanitize_text(mid, 64), request.user_id)
    return jsonify({'status': 'ok'})


@app.route('/notes', methods=['GET', 'POST', 'PUT', 'DELETE'])
@require_auth
def notes_route():
    did = request.device_id
    if request.method == 'GET':
        items = get_notes(did)
        if request.args.get('fmt') == 'json':
            return jsonify(items)
        if request.args.get('fmt') == 'lines':
            return '\n'.join(
                f'{i["id"]}|{i.get("title", i.get("content", "?")[:40])}'
                for i in items
            )
        if not items:
            return 'No notes yet.\nSay "take a note..." in Voice!'
        return '\n'.join(
            f'\u2022 {i.get("title", "Untitled")}: {i.get("content", "")[:60]}'
            for i in items
        )
    if request.method == 'POST':
        body = request.get_json() or {}
        content = sanitize_text(body.get('content', ''), 2000)
        title = sanitize_text(body.get('title', ''), 100)
        if not content:
            return jsonify({'error': 'content required'}), 400
        category = sanitize_text(body.get('category', 'general'), 50)
        pinned = 1 if body.get('pinned') else 0
        item = add_note(content, title, did, category=category, pinned=pinned)
        return jsonify(item)
    if request.method == 'PUT':
        body = request.get_json() or {}
        nid = body.get('id', '')
        if not nid:
            return jsonify({'error': 'id required'}), 400
        content = sanitize_text(body.get('content', ''), 2000) if 'content' in body else None
        title = sanitize_text(body.get('title', ''), 100) if 'title' in body else None
        category = sanitize_text(body.get('category', ''), 50) if 'category' in body else None
        pinned = (1 if body['pinned'] else 0) if 'pinned' in body else None
        item = update_note(nid, content=content, title=title, category=category,
                           pinned=pinned, device_id=did)
        if not item:
            return jsonify({'error': 'note not found'}), 404
        return jsonify(item)
    nid = request.args.get('id', '')
    if not nid:
        return jsonify({'error': 'valid id required'}), 400
    delete_note(nid, did)
    return jsonify({'status': 'ok'})


# ── Tasks ────────────────────────────────────────────────

@app.route('/tasks', methods=['GET', 'POST', 'PUT', 'DELETE'])
@require_auth
def tasks_route():
    did = request.device_id
    if request.method == 'GET':
        items = get_tasks(did)
        if request.args.get('fmt') == 'json':
            return jsonify(items)
        if request.args.get('fmt') == 'lines':
            return '\n'.join(
                f'{i["id"]}|{"[x] " if i.get("completed") else "[ ] "}{i.get("title", "?")}'
                for i in items
            )
        if not items:
            return 'No tasks yet.\nSay "add task..." in Voice!'
        return '\n'.join(
            f'{"[x]" if i.get("completed") else "[ ]"} {i.get("title", "?")}'
            for i in items
        )
    if request.method == 'POST':
        body = request.get_json() or {}
        title = sanitize_text(body.get('title', ''), 200)
        if not title:
            return jsonify({'error': 'title required'}), 400
        description = sanitize_text(body.get('description', ''), 1000)
        due_date = sanitize_text(body.get('due_date', ''), 20) or None
        priority = sanitize_text(body.get('priority', 'medium'), 10)
        category = sanitize_text(body.get('category', 'general'), 50)
        item = add_task(title, did, description=description, due_date=due_date,
                        priority=priority, category=category)
        return jsonify(item)
    if request.method == 'PUT':
        body = request.get_json() or {}
        tid = body.get('id', '')
        if not tid:
            return jsonify({'error': 'id required'}), 400
        if 'toggle' in body:
            result = toggle_task(tid, did)
            if result is None:
                return jsonify({'error': 'not found'}), 404
            return jsonify({'completed': result})
        kwargs = {}
        for field in ('title', 'description', 'due_date', 'priority', 'category'):
            if field in body:
                kwargs[field] = sanitize_text(str(body[field]), 200)
        if 'completed' in body:
            kwargs['completed'] = 1 if body['completed'] else 0
        item = update_task(tid, did, **kwargs)
        if not item:
            return jsonify({'error': 'not found'}), 404
        return jsonify(item)
    tid = request.args.get('id', '')
    if not tid:
        return jsonify({'error': 'valid id required'}), 400
    delete_task(tid, did)
    return jsonify({'status': 'ok'})


# ── Knowledge / Memory ──────────────────────────────────

@app.route('/knowledge', methods=['GET', 'POST', 'DELETE'])
@require_auth
def knowledge_route():
    did = request.device_id
    if request.method == 'GET':
        items = get_all_knowledge(did)
        return jsonify(items)
    if request.method == 'POST':
        body = request.get_json() or {}
        content = sanitize_text(body.get('content', ''), 1000)
        if not content:
            return jsonify({'error': 'content required'}), 400
        subject = sanitize_text(body.get('subject', ''), 200)
        category = sanitize_text(body.get('category', 'general'), 50)
        tags = sanitize_text(body.get('tags', ''), 200)
        importance = min(1.0, max(0.0, float(body.get('importance', 0.5))))
        item = add_knowledge(did, content, subject=subject, category=category,
                             tags=tags, importance=importance, source='manual')
        return jsonify(item)
    kid = request.args.get('id', '')
    if not kid:
        return jsonify({'error': 'valid id required'}), 400
    delete_knowledge(kid, did)
    return jsonify({'status': 'ok'})


@app.route('/knowledge/search')
@require_auth
def knowledge_search():
    did = request.device_id
    q = request.args.get('q', '')
    limit = min(20, int(request.args.get('limit', 8)))
    results = search_knowledge(did, q, limit=limit)
    return jsonify(results)


@app.route('/knowledge/stats')
@require_auth
def knowledge_stats():
    did = request.device_id
    stats = get_knowledge_stats(did)
    return jsonify(stats)


# ── Profile & History ────────────────────────────────────

@app.route('/profile', methods=['GET', 'POST'])
@require_auth
def profile_route():
    did = request.device_id
    if request.method == 'GET':
        return jsonify(get_profile(did))
    body = request.get_json() or {}
    safe = {}
    if 'name' in body:
        safe['name'] = sanitize_text(body['name'], 100)
    if 'notes' in body:
        safe['notes'] = strip_action_injection(sanitize_text(body['notes'], 500))
    if 'language' in body:
        safe['language'] = sanitize_text(body['language'], 50)
    if 'interests' in body and isinstance(body['interests'], list):
        safe['interests'] = [sanitize_text(i, 50) for i in body['interests'][:20]]
    update_profile(safe, did)
    return jsonify(get_profile(did))


@app.route('/history', methods=['GET', 'DELETE'])
@require_auth
def history_route():
    did = request.device_id
    if request.method == 'DELETE':
        clear_history(did)
        return jsonify({'status': 'ok'})
    return jsonify(get_history(did))


# ── Remote Control ───────────────────────────────────────

@app.route('/pending')
@require_device_key
def get_pending():
    return state.get_pending_cmd(request.device_id)


VALID_TRIGGERS = (
    'voice', 'camera', 'nav_left', 'nav_right', 'nav_select', 'replay'
)


@app.route('/trigger/<mode>', methods=['POST'])
@require_login
def trigger(mode):
    if mode in VALID_TRIGGERS:
        state.set_pending_cmd(request.device_id, mode)
        return jsonify({'status': 'ok', 'cmd': mode})
    return jsonify({'error': 'unknown'}), 400


VBTN_MAP = {
    'left': 'nav_left', 'right': 'nav_right', 'select': 'nav_select'
}


@app.route('/vbtn/<btn>', methods=['POST'])
@require_login
def vbtn(btn):
    cmd = VBTN_MAP.get(btn)
    if cmd:
        state.set_pending_cmd(request.device_id, cmd)
        return jsonify({'ok': True, 'cmd': cmd})
    return jsonify({'error': btn}), 400


@app.route('/last-response')
@require_auth
def get_last():
    return jsonify(state.get_last_response(request.device_id))


@app.route('/debug-camera')
@require_login
def debug_cam():
    p = os.path.join(BASE_DIR, 'debug_camera.jpg')
    return send_file(p, mimetype='image/jpeg') if os.path.exists(p) else ('', 404)


# ── Auth Routes ──────────────────────────────────────────

AUTH_HTML = """<!DOCTYPE html>
<html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Musa3ed — {{ page_title }}</title>
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700&display=swap');
* { box-sizing: border-box; margin: 0; padding: 0 }
body { font-family: 'Inter', sans-serif; background: #060612; color: #e0e4ef;
  min-height: 100vh; display: flex; align-items: center; justify-content: center }
.card { background: #0a0e2a; border: 1px solid #1a2050; border-radius: 16px;
  padding: 40px; width: 360px; text-align: center }
h1 { font-size: 1.4em; margin-bottom: 8px;
  background: linear-gradient(90deg, #00d2ff, #7b2ff7);
  -webkit-background-clip: text; -webkit-text-fill-color: transparent }
.sub { color: #3a4570; font-size: .8em; margin-bottom: 24px }
input { width: 100%; padding: 12px 16px; border: 1px solid #1a2848; border-radius: 10px;
  background: #0c1228; color: #e0e4ef; font-size: .9em; margin-bottom: 12px;
  outline: none; transition: border .2s }
input:focus { border-color: #667eea }
button { width: 100%; padding: 12px; border: none; border-radius: 10px;
  background: linear-gradient(135deg, #667eea, #764ba2); color: #fff;
  font-weight: 600; cursor: pointer; font-size: .95em; transition: opacity .2s }
button:hover { opacity: .9 }
.err { color: #f5576c; font-size: .8em; margin-top: 8px }
.ok { color: #34d399; font-size: .8em; margin-top: 8px }
.link { color: #667eea; font-size: .85em; margin-top: 16px; display: block; text-decoration: none }
.link:hover { text-decoration: underline }
</style></head><body>
<div class="card">
  <h1>Musa3ed</h1>
  <div class="sub">{{ subtitle }}</div>
  <form method="POST" action="{{ action }}">
    <input name="username" placeholder="Username" required autocomplete="username"
      {% if username_value %}value="{{ username_value }}"{% endif %}>
    <input name="password" type="password" placeholder="Password" required autocomplete="{{ pw_auto }}">
    <button type="submit">{{ btn_text }}</button>
  </form>
  {% if error %}<div class="err">{{ error }}</div>{% endif %}
  {% if success %}<div class="ok">{{ success }}</div>{% endif %}
  <a class="link" href="{{ alt_link }}">{{ alt_text }}</a>
</div></body></html>"""


# ── Companion App (served from backend) ──────────────────

@app.route('/app')
@app.route('/app/<path:filename>')
def companion_app(filename='index.html'):
    """Serve the companion web app — same-origin eliminates CORS issues."""
    filepath = os.path.join(FRONTEND_DIR, filename)
    if os.path.isfile(filepath):
        return send_file(filepath)
    return send_file(os.path.join(FRONTEND_DIR, 'index.html'))


# ── JSON Auth API (for SPA / companion app) ──────────────

@app.route('/api/login', methods=['POST'])
def api_login():
    """JSON login — returns session token for Bearer auth."""
    body = request.get_json() or {}
    username = sanitize_text(body.get('username', ''), 50)
    password = body.get('password', '')
    token, user = check_login(username, password)
    if token:
        resp = jsonify({'token': token, 'user': {
            'id': user['id'], 'username': user['username'],
        }})
        resp.set_cookie(
            'm3_session', token,
            max_age=86400 * 7, httponly=True, samesite='Lax'
        )
        return resp
    return jsonify({'error': 'Invalid username or password'}), 401


@app.route('/api/register', methods=['POST'])
def api_register():
    """JSON registration — returns new user info and session token for auto sign-in."""
    body = request.get_json() or {}
    username = sanitize_text(body.get('username', ''), 50)
    password = body.get('password', '')
    try:
        user = do_register(username, password)
        token = create_session(user['id'])
        resp = jsonify({
            'user': {'id': user['id'], 'username': user['username']},
            'token': token,
        })
        resp.status_code = 201
        resp.set_cookie(
            'm3_session', token,
            max_age=86400 * 7, httponly=True, samesite='Lax'
        )
        return resp
    except ValueError as e:
        return jsonify({'error': str(e)}), 400


# ── HTML Auth Routes (for dashboard) ─────────────────────

@app.route('/login', methods=['GET', 'POST'])
def login_route():
    if request.method == 'GET':
        return render_template_string(AUTH_HTML,
            page_title='Sign In', subtitle='Sign in to Dashboard',
            action='/login', btn_text='Sign In', pw_auto='current-password',
            alt_link='/register', alt_text='Create an account',
            error=None, success=request.args.get('registered'),
            username_value=request.args.get('u', ''))
    username = sanitize_text(request.form.get('username', ''), 50)
    password = request.form.get('password', '')
    token, user = check_login(username, password)
    if token:
        resp = make_response(redirect('/dashboard'))
        resp.set_cookie(
            'm3_session', token,
            max_age=86400 * 7, httponly=True, samesite='Lax'
        )
        return resp
    return render_template_string(AUTH_HTML,
        page_title='Sign In', subtitle='Sign in to Dashboard',
        action='/login', btn_text='Sign In', pw_auto='current-password',
        alt_link='/register', alt_text='Create an account',
        error='Invalid username or password', success=None,
        username_value=username), 401


@app.route('/register', methods=['GET', 'POST'])
def register_route():
    if request.method == 'GET':
        return render_template_string(AUTH_HTML,
            page_title='Register', subtitle='Create a new account',
            action='/register', btn_text='Create Account', pw_auto='new-password',
            alt_link='/login', alt_text='Already have an account? Sign in',
            error=None, success=None, username_value='')
    username = sanitize_text(request.form.get('username', ''), 50)
    password = request.form.get('password', '')
    try:
        user = do_register(username, password)
        return redirect(f'/login?registered=Account+created!+Sign+in.&u={username}')
    except ValueError as e:
        return render_template_string(AUTH_HTML,
            page_title='Register', subtitle='Create a new account',
            action='/register', btn_text='Create Account', pw_auto='new-password',
            alt_link='/login', alt_text='Already have an account? Sign in',
            error=str(e), success=None, username_value=username), 400


@app.route('/logout', methods=['POST', 'GET'])
def logout_route():
    token = request.cookies.get('m3_session', '')
    if token:
        do_logout(token)
    resp = make_response(redirect('/login'))
    resp.delete_cookie('m3_session')
    return resp


# ── Device Management ────────────────────────────────────

@app.route('/devices', methods=['GET', 'POST'])
@require_login
def devices_route():
    if request.method == 'GET':
        devices = get_user_devices(request.user_id)
        return jsonify(devices)
    body = request.get_json() or {}
    name = sanitize_text(body.get('name', 'ESP32'), 50)
    device_id, api_key = register_device(name, user_id=request.user_id)
    return jsonify({'device_id': device_id, 'api_key': api_key})


# ── User Info ──────────────────────────────────────────

@app.route('/me')
@require_login
def me_route():
    """Return current user info for the frontend."""
    from database import get_user_by_id
    user = get_user_by_id(request.user_id)
    devices = get_user_devices(request.user_id)
    return jsonify({
        'user_id': request.user_id,
        'username': user['username'] if user else 'unknown',
        'device_id': request.device_id,
        'devices': devices,
    })


# ── Health & Dashboard ───────────────────────────────────

@app.route('/')
def health():
    return 'Musa3ed (M3) Backend OK'


@app.route('/dashboard')
@require_login
def dashboard():
    return send_file(os.path.join(BASE_DIR, 'templates', 'dashboard.html'))


# ── Scheduler: reminders & alarms ─────────────────────────

_alarm_fired_today = set()  # (device_id, alarm_id, date_str)
_scheduler_lock = threading.Lock()


def _scheduler_loop():
    from datetime import datetime
    while True:
        try:
            time.sleep(60)
            today = datetime.now().strftime('%Y-%m-%d')
            for did in get_device_ids_with_reminders_or_alarms():
                for r in get_due_reminders(did):
                    state.push_notification(did, 'reminder', r['id'], r.get('text', ''))
                    update_reminder(r['id'], did, completed=1)
                for a in get_firing_alarms(did):
                    key = (did, a['id'], today)
                    with _scheduler_lock:
                        if key in _alarm_fired_today:
                            continue
                        _alarm_fired_today.add(key)
                    msg = a.get('text') or a.get('time', 'Alarm')
                    state.push_notification(did, 'alarm', a['id'], msg)
            with _scheduler_lock:
                to_drop = {k for k in _alarm_fired_today if k[2] != today}
                _alarm_fired_today.difference_update(to_drop)
        except Exception as e:
            logging.exception('scheduler: %s', e)


# ── Main ─────────────────────────────────────────────────

if __name__ == '__main__':
    init_db()
    t = threading.Thread(target=_scheduler_loop, daemon=True)
    t.start()
    print('=' * 55)
    print('  Musa3ed (M3) AI Backend')
    print(f'  Chat: {CHAT_MODEL} | TTS: {TTS_MODEL}/{TTS_VOICE}')
    p = get_profile()
    print(f'  Memory: {len(get_history())} history, profile: {p.get("name")}')
    print(f'  PC Mic: {"available" if PC_MIC_AVAILABLE else "not available"}')
    print(f'  ESP32:  POST /ask-esp32-audio')
    print(f'  Web:    POST /ask-web-audio')
    print(f'  Companion: http://localhost:5000/app')
    print(f'  Dashboard: http://localhost:5000/dashboard')
    print('=' * 55)
    app.run(host='0.0.0.0', port=5000, debug=False, threaded=True)
