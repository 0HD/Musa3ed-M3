"""
M3 AI Assistant — Shared Mutable State
=======================================
All global mutable state lives here to avoid circular imports.
State is keyed by device_id so multiple users/devices are isolated.
Use `import state` and access via `state.variable` for reassignable values.
"""

import threading

# Remote command queue: device_id -> cmd (each device has its own pending command)
pending_cmd  = {}
pending_lock = threading.Lock()

# Last AI response per device (for dashboard polling): device_id -> {text, timestamp, mode}
last_response = {}
_last_response_lock = threading.Lock()

# OLED screen buffer per device: device_id -> 1024 bytes (128×64 monochrome)
screen_buf  = {}
screen_lock = threading.Lock()

# Defaults for missing keys
DEFAULT_LAST_RESPONSE = {'text': '', 'timestamp': 0, 'mode': ''}
DEFAULT_SCREEN_BYTES = 1024


# Notifications (reminders/alarms) per device: list of (type, id, message)
pending_notifications = {}
_notifications_lock = threading.Lock()


def get_pending_cmd(device_id):
    """Get and clear pending command or first notification for this device. Returns 'none' if none."""
    with pending_lock:
        with _notifications_lock:
            notifs = pending_notifications.get(device_id, [])
            if notifs:
                t, nid, msg = notifs.pop(0)
                if not notifs:
                    del pending_notifications[device_id]
                else:
                    pending_notifications[device_id] = notifs
                # Keep payload under 24 chars for firmware buffer: type|id|msg (msg truncated)
                safe_msg = (msg or '')[:16].replace('\n', ' ').replace('|', ' ')
                return f'{t}|{nid}|{safe_msg}'
        return pending_cmd.pop(device_id, None) or 'none'


def set_pending_cmd(device_id, cmd):
    """Set pending command for this device."""
    with pending_lock:
        pending_cmd[device_id] = cmd


def push_notification(device_id, ntype, nid, message):
    """Queue a reminder or alarm notification for the device."""
    with _notifications_lock:
        if device_id not in pending_notifications:
            pending_notifications[device_id] = []
        pending_notifications[device_id].append((ntype, nid, message or ''))


def get_last_response(device_id):
    """Get last response dict for this device."""
    with _last_response_lock:
        return last_response.get(device_id, dict(DEFAULT_LAST_RESPONSE))


def set_last_response(device_id, data):
    """Update last response for this device."""
    with _last_response_lock:
        if device_id not in last_response:
            last_response[device_id] = dict(DEFAULT_LAST_RESPONSE)
        last_response[device_id].update(data)


def get_screen_buf(device_id):
    """Get 1024-byte screen buffer for this device."""
    with screen_lock:
        return screen_buf.get(device_id, bytes(DEFAULT_SCREEN_BYTES))


def set_screen_buf(device_id, data):
    """Set screen buffer for this device (must be 1024 bytes)."""
    if len(data) != DEFAULT_SCREEN_BYTES:
        return
    with screen_lock:
        screen_buf[device_id] = bytes(data)


# PC mic async recording state (device_id set by ask_start before starting thread)
pc_mic_device_id = None
rec_status = 'idle'
rec_result = None
rec_lock   = threading.Lock()
rec_cancel = threading.Event()

# Last camera image per device (for post-capture actions without re-upload)
last_camera_jpeg = {}
last_camera_lock = threading.Lock()
