"""
Musa3ed (M3) AI Assistant — Database Layer
==================================
SQLite storage with WAL mode for concurrent access. Thread-safe
connections via thread-local storage. Multi-user, multi-device
isolation with automatic migration from legacy storage.

"""

import os, sqlite3, time, json, hashlib, secrets, threading
from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash
from config import BASE_DIR

DB_PATH = os.path.join(BASE_DIR, 'm3.db')

_local = threading.local()


def _get_conn():
    """Return a per-thread SQLite connection (created on first call)."""
    if not hasattr(_local, 'conn') or _local.conn is None:
        _local.conn = sqlite3.connect(DB_PATH, timeout=10)
        _local.conn.row_factory = sqlite3.Row
        _local.conn.execute("PRAGMA journal_mode=WAL")
        _local.conn.execute("PRAGMA foreign_keys=ON")
    return _local.conn


def init_db():
    """Create all tables if they don't exist, run migration if needed."""
    conn = _get_conn()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id          TEXT PRIMARY KEY,
            username    TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            created_at  REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS devices (
            id          TEXT PRIMARY KEY,
            user_id     TEXT,
            name        TEXT NOT NULL DEFAULT 'ESP32',
            api_key     TEXT UNIQUE NOT NULL,
            created_at  REAL NOT NULL,
            last_seen   REAL NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS reminders (
            id          TEXT PRIMARY KEY,
            device_id   TEXT NOT NULL DEFAULT 'default',
            text        TEXT NOT NULL,
            created_at  REAL NOT NULL,
            FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS alarms (
            id          TEXT PRIMARY KEY,
            device_id   TEXT NOT NULL DEFAULT 'default',
            time        TEXT NOT NULL,
            text        TEXT NOT NULL DEFAULT '',
            created_at  REAL NOT NULL,
            FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS contacts (
            id          TEXT PRIMARY KEY,
            device_id   TEXT NOT NULL DEFAULT 'default',
            name        TEXT NOT NULL,
            phone       TEXT NOT NULL DEFAULT '',
            created_at  REAL NOT NULL,
            FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS notes (
            id          TEXT PRIMARY KEY,
            device_id   TEXT NOT NULL DEFAULT 'default',
            title       TEXT NOT NULL DEFAULT '',
            content     TEXT NOT NULL,
            created_at  REAL NOT NULL,
            updated_at  REAL NOT NULL,
            FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS history (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id   TEXT NOT NULL DEFAULT 'default',
            role        TEXT NOT NULL,
            text        TEXT NOT NULL,
            timestamp   REAL NOT NULL,
            FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS profile (
            device_id   TEXT PRIMARY KEY,
            name        TEXT NOT NULL DEFAULT 'User',
            language    TEXT NOT NULL DEFAULT 'English',
            notes       TEXT NOT NULL DEFAULT 'New user. Learning preferences.',
            interests   TEXT NOT NULL DEFAULT '[]',
            FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS sessions (
            token       TEXT PRIMARY KEY,
            user_id     TEXT NOT NULL,
            created_at  REAL NOT NULL,
            expires_at  REAL NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS knowledge (
            id          TEXT PRIMARY KEY,
            device_id   TEXT NOT NULL,
            category    TEXT NOT NULL DEFAULT 'general',
            subject     TEXT NOT NULL DEFAULT '',
            relation    TEXT NOT NULL DEFAULT '',
            content     TEXT NOT NULL,
            tags        TEXT NOT NULL DEFAULT '',
            importance  REAL NOT NULL DEFAULT 0.5,
            access_count INTEGER NOT NULL DEFAULT 0,
            created_at  REAL NOT NULL,
            last_accessed REAL NOT NULL,
            source      TEXT NOT NULL DEFAULT 'conversation',
            FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS tasks (
            id          TEXT PRIMARY KEY,
            device_id   TEXT NOT NULL,
            title       TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            due_date    TEXT DEFAULT NULL,
            priority    TEXT NOT NULL DEFAULT 'medium',
            completed   INTEGER NOT NULL DEFAULT 0,
            category    TEXT NOT NULL DEFAULT 'general',
            created_at  REAL NOT NULL,
            updated_at  REAL NOT NULL,
            FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
        );
    """)

    # Add user_id column to devices if missing (upgrade path)
    try:
        conn.execute("SELECT user_id FROM devices LIMIT 1")
    except sqlite3.OperationalError:
        conn.execute("ALTER TABLE devices ADD COLUMN user_id TEXT REFERENCES users(id) ON DELETE SET NULL")

    # Migrate sessions table: rename username -> user_id if needed
    cols = [row[1] for row in conn.execute("PRAGMA table_info(sessions)").fetchall()]
    if 'username' in cols and 'user_id' not in cols:
        conn.execute("ALTER TABLE sessions RENAME COLUMN username TO user_id")

    # Upgrade reminders: add due_date, priority, completed
    rem_cols = {row[1] for row in conn.execute("PRAGMA table_info(reminders)").fetchall()}
    for col, defn in [('due_date', 'TEXT'), ('priority', "TEXT DEFAULT 'medium'"), ('completed', 'INTEGER DEFAULT 0')]:
        if col not in rem_cols:
            conn.execute(f"ALTER TABLE reminders ADD COLUMN {col} {defn}")

    # Upgrade alarms: add repeat, enabled
    alm_cols = {row[1] for row in conn.execute("PRAGMA table_info(alarms)").fetchall()}
    for col, defn in [('repeat', "TEXT DEFAULT 'none'"), ('enabled', 'INTEGER DEFAULT 1')]:
        if col not in alm_cols:
            conn.execute(f"ALTER TABLE alarms ADD COLUMN {col} {defn}")

    # Upgrade contacts: add email, birthday, relationship, notes, user_id (linked backend user for messaging)
    con_cols = {row[1] for row in conn.execute("PRAGMA table_info(contacts)").fetchall()}
    for col, defn in [('email', "TEXT DEFAULT ''"), ('birthday', "TEXT DEFAULT ''"), ('relationship', "TEXT DEFAULT ''"), ('notes', "TEXT DEFAULT ''"), ('user_id', "TEXT DEFAULT NULL REFERENCES users(id)")]:
        if col not in con_cols:
            conn.execute(f"ALTER TABLE contacts ADD COLUMN {col} {defn}")

    # Messages table (user-to-user, e.g. family -> device user)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id          TEXT PRIMARY KEY,
            from_user_id TEXT NOT NULL,
            to_user_id   TEXT NOT NULL,
            device_id    TEXT,
            body         TEXT NOT NULL,
            created_at   REAL NOT NULL,
            read_at      REAL,
            FOREIGN KEY (from_user_id) REFERENCES users(id),
            FOREIGN KEY (to_user_id) REFERENCES users(id)
        )
    """)

    # Upgrade notes: add category, pinned
    note_cols = {row[1] for row in conn.execute("PRAGMA table_info(notes)").fetchall()}
    for col, defn in [('category', "TEXT DEFAULT 'general'"), ('pinned', 'INTEGER DEFAULT 0')]:
        if col not in note_cols:
            conn.execute(f"ALTER TABLE notes ADD COLUMN {col} {defn}")

    # Ensure the default device always exists (for backward compat)
    conn.execute("""
        INSERT OR IGNORE INTO devices (id, name, api_key, created_at, last_seen)
        VALUES ('default', 'Default Device', 'default-key', ?, ?)
    """, (time.time(), time.time()))
    conn.execute("""
        INSERT OR IGNORE INTO profile (device_id) VALUES ('default')
    """)
    conn.commit()
    conn.execute("PRAGMA foreign_keys=ON")
    _migrate_json()
    _seed_admin()


def _seed_admin():
    """Create initial admin user from env vars if no users exist."""
    conn = _get_conn()
    count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if count > 0:
        return
    admin_user = os.getenv('DASHBOARD_USER', 'admin')
    admin_pass = os.getenv('DASHBOARD_PASS', 'admin')
    uid = _make_id()
    conn.execute(
        "INSERT INTO users (id, username, password_hash, created_at) VALUES (?,?,?,?)",
        (uid, admin_user, generate_password_hash(admin_pass, method='pbkdf2:sha256'), time.time())
    )
    # Link default device to admin
    conn.execute("UPDATE devices SET user_id=? WHERE id='default'", (uid,))
    conn.commit()
    print(f'[DB] Seeded admin user: {admin_user}')


def _make_id():
    return hashlib.sha256(
        f'{time.time()}{secrets.token_hex(8)}'.encode()
    ).hexdigest()[:16]


def _migrate_json():
    """One-time migration: import existing JSON data into SQLite."""
    data_dir = os.path.join(BASE_DIR, 'data')
    marker = os.path.join(data_dir, '.migrated')
    if os.path.exists(marker) or not os.path.isdir(data_dir):
        return

    conn = _get_conn()
    now = time.time()

    rpath = os.path.join(data_dir, 'reminders.json')
    if os.path.exists(rpath):
        try:
            with open(rpath, encoding='utf-8') as f:
                for item in json.load(f):
                    conn.execute(
                        "INSERT OR IGNORE INTO reminders (id, device_id, text, created_at) VALUES (?,?,?,?)",
                        (item.get('id', str(int(now))), 'default', item.get('text', ''), now)
                    )
        except Exception as e:
            print(f'[MIGRATE] reminders: {e}')

    apath = os.path.join(data_dir, 'alarms.json')
    if os.path.exists(apath):
        try:
            with open(apath, encoding='utf-8') as f:
                for item in json.load(f):
                    conn.execute(
                        "INSERT OR IGNORE INTO alarms (id, device_id, time, text, created_at) VALUES (?,?,?,?,?)",
                        (item.get('id', str(int(now))), 'default',
                         item.get('time', ''), item.get('text', ''), now)
                    )
        except Exception as e:
            print(f'[MIGRATE] alarms: {e}')

    cpath = os.path.join(data_dir, 'contacts.json')
    if os.path.exists(cpath):
        try:
            with open(cpath, encoding='utf-8') as f:
                for item in json.load(f):
                    conn.execute(
                        "INSERT OR IGNORE INTO contacts (id, device_id, name, phone, created_at) VALUES (?,?,?,?,?)",
                        (item.get('id', str(int(now))), 'default',
                         item.get('name', ''), item.get('phone', ''), now)
                    )
        except Exception as e:
            print(f'[MIGRATE] contacts: {e}')

    hpath = os.path.join(data_dir, 'history.json')
    if os.path.exists(hpath):
        try:
            with open(hpath, encoding='utf-8') as f:
                for item in json.load(f):
                    conn.execute(
                        "INSERT INTO history (device_id, role, text, timestamp) VALUES (?,?,?,?)",
                        ('default', item.get('role', 'user'),
                         item.get('text', ''), item.get('time', now))
                    )
        except Exception as e:
            print(f'[MIGRATE] history: {e}')

    ppath = os.path.join(data_dir, 'profile.json')
    if os.path.exists(ppath):
        try:
            with open(ppath, encoding='utf-8') as f:
                p = json.load(f)
                conn.execute("""
                    UPDATE profile SET name=?, language=?, notes=?, interests=?
                    WHERE device_id='default'
                """, (
                    p.get('name', 'User'),
                    p.get('language', 'English'),
                    p.get('notes', ''),
                    json.dumps(p.get('interests', []))
                ))
        except Exception as e:
            print(f'[MIGRATE] profile: {e}')

    conn.commit()
    try:
        with open(marker, 'w') as f:
            f.write(f'migrated at {now}')
    except Exception:
        pass
    print('[DB] JSON -> SQLite migration complete')


# ── User CRUD ──────────────────────────────────

def create_user(username, password):
    """Register a new user. Returns user dict or raises ValueError."""
    conn = _get_conn()
    existing = conn.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()
    if existing:
        raise ValueError('Username already taken')
    uid = _make_id()
    now = time.time()
    pw_hash = generate_password_hash(password, method='pbkdf2:sha256')
    conn.execute(
        "INSERT INTO users (id, username, password_hash, created_at) VALUES (?,?,?,?)",
        (uid, username, pw_hash, now)
    )
    # Create a default device for this user
    dev_id, api_key = register_device(f"{username}'s Device", user_id=uid)
    conn.commit()
    return {'id': uid, 'username': username, 'device_id': dev_id, 'api_key': api_key}


def verify_user(username, password):
    """Check credentials. Returns user dict or None."""
    conn = _get_conn()
    row = conn.execute(
        "SELECT id, username, password_hash FROM users WHERE username=?", (username,)
    ).fetchone()
    if not row:
        return None
    if not check_password_hash(row['password_hash'], password):
        return None
    return {'id': row['id'], 'username': row['username']}


def get_user_by_id(user_id):
    conn = _get_conn()
    row = conn.execute("SELECT id, username FROM users WHERE id=?", (user_id,)).fetchone()
    return dict(row) if row else None


def get_user_device_id(user_id):
    """Get the primary device_id for a user. Creates one if none exists."""
    conn = _get_conn()
    row = conn.execute(
        "SELECT id FROM devices WHERE user_id=? ORDER BY created_at LIMIT 1", (user_id,)
    ).fetchone()
    if row:
        return row['id']
    user = get_user_by_id(user_id)
    if not user:
        return 'default'
    dev_name = f"{user['username']}'s Device"
    dev_id, _ = register_device(dev_name, user_id=user_id)
    return dev_id


def get_user_devices(user_id):
    """Get all devices belonging to a user."""
    conn = _get_conn()
    rows = conn.execute(
        "SELECT id, name, api_key, created_at, last_seen FROM devices WHERE user_id=?",
        (user_id,)
    ).fetchall()
    return [dict(r) for r in rows]


# ── Device CRUD ──────────────────────────────────

def register_device(name='ESP32', user_id=None):
    """Register a new device, return (device_id, api_key)."""
    conn = _get_conn()
    device_id = _make_id()[:12]
    api_key = secrets.token_urlsafe(32)
    now = time.time()
    conn.execute(
        "INSERT INTO devices (id, user_id, name, api_key, created_at, last_seen) VALUES (?,?,?,?,?,?)",
        (device_id, user_id, name, api_key, now, now)
    )
    conn.execute("INSERT OR IGNORE INTO profile (device_id) VALUES (?)", (device_id,))
    conn.commit()
    return device_id, api_key


def get_device_by_key(api_key):
    """Look up a device by its API key. Returns dict or None."""
    conn = _get_conn()
    row = conn.execute("SELECT * FROM devices WHERE api_key=?", (api_key,)).fetchone()
    if row:
        conn.execute("UPDATE devices SET last_seen=? WHERE id=?", (time.time(), row['id']))
        conn.commit()
        return dict(row)
    return None


def get_device_user_id(device_id):
    """Return user_id for a device, or None."""
    conn = _get_conn()
    row = conn.execute("SELECT user_id FROM devices WHERE id=?", (device_id,)).fetchone()
    return row['user_id'] if row and row['user_id'] else None


def list_devices():
    conn = _get_conn()
    return [dict(r) for r in conn.execute(
        "SELECT id, name, user_id, created_at, last_seen FROM devices"
    ).fetchall()]


# ── Reminder CRUD ────────────────────────────────

def get_reminders(device_id='default'):
    conn = _get_conn()
    rows = conn.execute(
        "SELECT id, text, due_date, priority, completed, created_at FROM reminders "
        "WHERE device_id=? ORDER BY completed, created_at",
        (device_id,)
    ).fetchall()
    return [dict(r) for r in rows]


def add_reminder(text, device_id='default', due_date=None, priority='medium'):
    conn = _get_conn()
    rid = f"{int(time.time())}_{secrets.token_hex(4)}"
    conn.execute(
        "INSERT INTO reminders (id, device_id, text, due_date, priority, completed, created_at) "
        "VALUES (?,?,?,?,?,0,?)",
        (rid, device_id, text[:500], due_date, priority, time.time())
    )
    conn.commit()
    return {'id': rid, 'text': text[:500], 'due_date': due_date, 'priority': priority, 'completed': 0}


def update_reminder(rid, device_id='default', **kwargs):
    conn = _get_conn()
    row = conn.execute("SELECT * FROM reminders WHERE id=? AND device_id=?", (rid, device_id)).fetchone()
    if not row:
        return None
    sets, vals = [], []
    for col in ('text', 'due_date', 'priority', 'completed'):
        if col in kwargs:
            sets.append(f'{col}=?')
            vals.append(kwargs[col])
    if not sets:
        return dict(row)
    vals.extend([rid, device_id])
    conn.execute(f"UPDATE reminders SET {','.join(sets)} WHERE id=? AND device_id=?", vals)
    conn.commit()
    return dict(conn.execute("SELECT id,text,due_date,priority,completed,created_at FROM reminders WHERE id=?", (rid,)).fetchone())


def toggle_reminder(rid, device_id='default'):
    conn = _get_conn()
    row = conn.execute("SELECT completed FROM reminders WHERE id=? AND device_id=?", (rid, device_id)).fetchone()
    if not row:
        return None
    new_val = 0 if row['completed'] else 1
    conn.execute("UPDATE reminders SET completed=? WHERE id=? AND device_id=?", (new_val, rid, device_id))
    conn.commit()
    return new_val


def delete_reminder(rid, device_id='default'):
    conn = _get_conn()
    conn.execute("DELETE FROM reminders WHERE id=? AND device_id=?", (rid, device_id))
    conn.commit()


def delete_reminder_by_text(text, device_id='default'):
    conn = _get_conn()
    escaped = text.lower().replace('%', '').replace('_', '')
    conn.execute(
        "DELETE FROM reminders WHERE device_id=? AND LOWER(text) LIKE ?",
        (device_id, f'%{escaped}%')
    )
    conn.commit()


def get_due_reminders(device_id='default'):
    """Reminders that are due (due_date <= now) and not completed."""
    conn = _get_conn()
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M')
    rows = conn.execute(
        "SELECT id, text, due_date FROM reminders "
        "WHERE device_id=? AND completed=0 AND due_date IS NOT NULL AND due_date <= ?",
        (device_id, now_str)
    ).fetchall()
    return [dict(r) for r in rows]


# ── Alarm CRUD ───────────────────────────────────

def get_alarms(device_id='default'):
    conn = _get_conn()
    rows = conn.execute(
        "SELECT id, time, text, repeat, enabled, created_at FROM alarms "
        "WHERE device_id=? ORDER BY time",
        (device_id,)
    ).fetchall()
    return [dict(r) for r in rows]


def add_alarm(alarm_time, text='', device_id='default', repeat='none'):
    conn = _get_conn()
    aid = f"{int(time.time())}_{secrets.token_hex(4)}"
    conn.execute(
        "INSERT INTO alarms (id, device_id, time, text, repeat, enabled, created_at) "
        "VALUES (?,?,?,?,?,1,?)",
        (aid, device_id, alarm_time, text or f'Alarm {alarm_time}', repeat, time.time())
    )
    conn.commit()
    return {'id': aid, 'time': alarm_time, 'text': text or f'Alarm {alarm_time}',
            'repeat': repeat, 'enabled': 1}


def update_alarm(aid, device_id='default', **kwargs):
    conn = _get_conn()
    row = conn.execute("SELECT * FROM alarms WHERE id=? AND device_id=?", (aid, device_id)).fetchone()
    if not row:
        return None
    sets, vals = [], []
    for col in ('time', 'text', 'repeat', 'enabled'):
        if col in kwargs:
            sets.append(f'{col}=?')
            vals.append(kwargs[col])
    if not sets:
        return dict(row)
    vals.extend([aid, device_id])
    conn.execute(f"UPDATE alarms SET {','.join(sets)} WHERE id=? AND device_id=?", vals)
    conn.commit()
    return dict(conn.execute("SELECT id,time,text,repeat,enabled,created_at FROM alarms WHERE id=?", (aid,)).fetchone())


def toggle_alarm(aid, device_id='default'):
    conn = _get_conn()
    row = conn.execute("SELECT enabled FROM alarms WHERE id=? AND device_id=?", (aid, device_id)).fetchone()
    if not row:
        return None
    new_val = 0 if row['enabled'] else 1
    conn.execute("UPDATE alarms SET enabled=? WHERE id=? AND device_id=?", (new_val, aid, device_id))
    conn.commit()
    return new_val


def delete_alarm(aid, device_id='default'):
    conn = _get_conn()
    conn.execute("DELETE FROM alarms WHERE id=? AND device_id=?", (aid, device_id))
    conn.commit()


def get_firing_alarms(device_id='default'):
    """Alarms that should fire now (enabled and time matches current HH:MM)."""
    conn = _get_conn()
    now_hm = datetime.now().strftime('%H:%M')
    now_hm_sec = datetime.now().strftime('%H:%M:%S')
    rows = conn.execute(
        "SELECT id, time, text FROM alarms "
        "WHERE device_id=? AND enabled=1 AND (time=? OR time=?)",
        (device_id, now_hm, now_hm_sec)
    ).fetchall()
    return [dict(r) for r in rows]


def get_device_ids_with_reminders_or_alarms():
    """Return distinct device_ids that have at least one reminder or alarm."""
    conn = _get_conn()
    rows = conn.execute(
        "SELECT DISTINCT device_id FROM reminders "
        "UNION SELECT DISTINCT device_id FROM alarms"
    ).fetchall()
    return [r[0] for r in rows]


# ── Contact CRUD ─────────────────────────────────

DEFAULT_CONTACT_NAMES = ['Ali', 'Anas']


def get_contacts(device_id='default'):
    conn = _get_conn()
    rows = conn.execute(
        "SELECT id, name, phone, email, birthday, relationship, notes, user_id, created_at "
        "FROM contacts WHERE device_id=? ORDER BY name",
        (device_id,)
    ).fetchall()
    result = [dict(r) for r in rows]
    if not result:
        now = time.time()
        for name in DEFAULT_CONTACT_NAMES:
            cid = f"{int(now)}_{secrets.token_hex(4)}"
            conn.execute(
                "INSERT INTO contacts (id, device_id, name, created_at) VALUES (?,?,?,?)",
                (cid, device_id, name, now)
            )
        conn.commit()
        rows = conn.execute(
            "SELECT id, name, phone, email, birthday, relationship, notes, user_id, created_at "
            "FROM contacts WHERE device_id=? ORDER BY name",
            (device_id,)
        ).fetchall()
        return [dict(r) for r in rows]
    return result


def add_contact(name, device_id='default', phone='', email='', birthday='',
                relationship='', notes='', user_id=None):
    conn = _get_conn()
    cid = f"{int(time.time())}_{secrets.token_hex(4)}"
    conn.execute(
        "INSERT INTO contacts (id, device_id, name, phone, email, birthday, "
        "relationship, notes, user_id, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (cid, device_id, name[:100], phone[:20], email[:100],
         birthday[:20], relationship[:50], notes[:500], user_id, time.time())
    )
    conn.commit()
    return {'id': cid, 'name': name[:100], 'phone': phone[:20], 'email': email[:100]}


def update_contact(cid, device_id='default', **kwargs):
    conn = _get_conn()
    row = conn.execute("SELECT * FROM contacts WHERE id=? AND device_id=?", (cid, device_id)).fetchone()
    if not row:
        return None
    sets, vals = [], []
    for col in ('name', 'phone', 'email', 'birthday', 'relationship', 'notes', 'user_id'):
        if col in kwargs:
            sets.append(f'{col}=?')
            vals.append(kwargs[col])
    if not sets:
        return dict(row)
    vals.extend([cid, device_id])
    conn.execute(f"UPDATE contacts SET {','.join(sets)} WHERE id=? AND device_id=?", vals)
    conn.commit()
    return dict(conn.execute(
        "SELECT id,name,phone,email,birthday,relationship,notes,user_id,created_at FROM contacts WHERE id=?",
        (cid,)
    ).fetchone())


def delete_contact(cid, device_id='default'):
    conn = _get_conn()
    conn.execute("DELETE FROM contacts WHERE id=? AND device_id=?", (cid, device_id))
    conn.commit()


# ── Messages (user-to-user) ──────────────────────

def add_message(from_user_id, to_user_id, body, device_id=None):
    conn = _get_conn()
    mid = f"{int(time.time())}_{secrets.token_hex(4)}"
    conn.execute(
        "INSERT INTO messages (id, from_user_id, to_user_id, device_id, body, created_at) "
        "VALUES (?,?,?,?,?,?)",
        (mid, from_user_id, to_user_id, device_id, body[:2000], time.time())
    )
    conn.commit()
    return {'id': mid, 'from_user_id': from_user_id, 'to_user_id': to_user_id, 'body': body[:2000]}


def get_messages_for_user(to_user_id, limit=50, unread_only=False):
    """Inbox for a user (messages where they are the recipient)."""
    conn = _get_conn()
    q = (
        "SELECT m.id, m.from_user_id, m.to_user_id, m.device_id, m.body, m.created_at, m.read_at "
        "FROM messages m WHERE m.to_user_id=? "
    )
    if unread_only:
        q += "AND m.read_at IS NULL "
    q += "ORDER BY m.created_at DESC LIMIT ?"
    rows = conn.execute(q, (to_user_id, limit)).fetchall()
    return [dict(r) for r in rows]


def mark_message_read(mid, to_user_id):
    """Mark a message as read (only recipient can mark)."""
    conn = _get_conn()
    conn.execute(
        "UPDATE messages SET read_at=? WHERE id=? AND to_user_id=?",
        (time.time(), mid, to_user_id)
    )
    conn.commit()


# ── Notes CRUD ───────────────────────────────────

def get_notes(device_id='default'):
    conn = _get_conn()
    rows = conn.execute(
        "SELECT id, title, content, category, pinned, created_at, updated_at FROM notes "
        "WHERE device_id=? ORDER BY pinned DESC, updated_at DESC",
        (device_id,)
    ).fetchall()
    return [dict(r) for r in rows]


def add_note(content, title='', device_id='default', category='general', pinned=0):
    conn = _get_conn()
    nid = f"{int(time.time())}_{secrets.token_hex(4)}"
    now = time.time()
    if not title:
        title = content.split('\n')[0][:60]
    conn.execute(
        "INSERT INTO notes (id, device_id, title, content, category, pinned, "
        "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
        (nid, device_id, title[:100], content[:2000], category[:50], pinned, now, now)
    )
    conn.commit()
    return {'id': nid, 'title': title[:100], 'content': content[:2000],
            'category': category, 'pinned': pinned}


def update_note(nid, content=None, title=None, category=None, pinned=None,
                device_id='default'):
    conn = _get_conn()
    note = conn.execute(
        "SELECT * FROM notes WHERE id=? AND device_id=?", (nid, device_id)
    ).fetchone()
    if not note:
        return None
    new_content = content[:2000] if content is not None else note['content']
    new_title = title[:100] if title is not None else note['title']
    new_category = category if category is not None else note['category']
    new_pinned = pinned if pinned is not None else note['pinned']
    conn.execute(
        "UPDATE notes SET title=?, content=?, category=?, pinned=?, updated_at=? "
        "WHERE id=? AND device_id=?",
        (new_title, new_content, new_category, new_pinned, time.time(), nid, device_id)
    )
    conn.commit()
    return {'id': nid, 'title': new_title, 'content': new_content,
            'category': new_category, 'pinned': new_pinned}


def delete_note(nid, device_id='default'):
    conn = _get_conn()
    conn.execute("DELETE FROM notes WHERE id=? AND device_id=?", (nid, device_id))
    conn.commit()


def delete_note_by_text(text, device_id='default'):
    conn = _get_conn()
    escaped = text.lower().replace('%', '').replace('_', '')
    conn.execute(
        "DELETE FROM notes WHERE device_id=? AND LOWER(content) LIKE ?",
        (device_id, f'%{escaped}%')
    )
    conn.commit()


# ── History CRUD ─────────────────────────────────

MAX_HISTORY = 50


def get_history(device_id='default'):
    conn = _get_conn()
    rows = conn.execute("""
        SELECT role, text, timestamp as time FROM history
        WHERE device_id=? ORDER BY timestamp
    """, (device_id,)).fetchall()
    return [dict(r) for r in rows]


def add_history(role, text, device_id='default'):
    conn = _get_conn()
    conn.execute(
        "INSERT INTO history (device_id, role, text, timestamp) VALUES (?,?,?,?)",
        (device_id, role, text[:500], time.time())
    )
    conn.execute("""
        DELETE FROM history WHERE device_id=? AND id NOT IN (
            SELECT id FROM history WHERE device_id=? ORDER BY timestamp DESC LIMIT ?
        )
    """, (device_id, device_id, MAX_HISTORY))
    conn.commit()


def clear_history(device_id='default'):
    conn = _get_conn()
    conn.execute("DELETE FROM history WHERE device_id=?", (device_id,))
    conn.commit()


# ── Profile CRUD ─────────────────────────────────

DEFAULT_PROFILE = {
    'name': 'User',
    'language': 'English',
    'notes': 'New user. Learning preferences.',
    'interests': [],
}


def get_profile(device_id='default'):
    conn = _get_conn()
    row = conn.execute("SELECT * FROM profile WHERE device_id=?", (device_id,)).fetchone()
    if not row:
        conn.execute("INSERT OR IGNORE INTO profile (device_id) VALUES (?)", (device_id,))
        conn.commit()
        return dict(DEFAULT_PROFILE)
    p = dict(row)
    p.pop('device_id', None)
    try:
        p['interests'] = json.loads(p.get('interests', '[]'))
    except (json.JSONDecodeError, TypeError):
        p['interests'] = []
    return p


def update_profile(updates, device_id='default'):
    conn = _get_conn()
    current = get_profile(device_id)
    current.update(updates)
    interests = json.dumps(current.get('interests', []))
    conn.execute("""
        UPDATE profile SET name=?, language=?, notes=?, interests=?
        WHERE device_id=?
    """, (
        current.get('name', 'User')[:100],
        current.get('language', 'English')[:50],
        current.get('notes', '')[:500],
        interests,
        device_id
    ))
    conn.commit()


# ── Session CRUD ─────────────────────────────────

SESSION_TTL = 86400 * 7  # 7 days


def create_session(user_id):
    conn = _get_conn()
    token = secrets.token_urlsafe(32)
    now = time.time()
    conn.execute(
        "INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?,?,?,?)",
        (token, user_id, now, now + SESSION_TTL)
    )
    conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
    conn.commit()
    return token


def validate_session(token):
    """Return user_id if session is valid, else None."""
    if not token:
        return None
    conn = _get_conn()
    row = conn.execute(
        "SELECT user_id FROM sessions WHERE token=? AND expires_at > ?",
        (token, time.time())
    ).fetchone()
    return row['user_id'] if row else None


def delete_session(token):
    conn = _get_conn()
    conn.execute("DELETE FROM sessions WHERE token=?", (token,))
    conn.commit()


# ── Tasks CRUD ──────────────────────────────────────

def get_tasks(device_id='default'):
    conn = _get_conn()
    rows = conn.execute(
        "SELECT id, title, description, due_date, priority, completed, category, "
        "created_at, updated_at FROM tasks WHERE device_id=? "
        "ORDER BY completed, CASE priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 "
        "ELSE 2 END, created_at",
        (device_id,)
    ).fetchall()
    return [dict(r) for r in rows]


def add_task(title, device_id='default', description='', due_date=None,
             priority='medium', category='general'):
    conn = _get_conn()
    tid = f"{int(time.time())}_{secrets.token_hex(4)}"
    now = time.time()
    conn.execute(
        "INSERT INTO tasks (id, device_id, title, description, due_date, priority, "
        "completed, category, created_at, updated_at) VALUES (?,?,?,?,?,?,0,?,?,?)",
        (tid, device_id, title[:200], description[:1000], due_date,
         priority, category[:50], now, now)
    )
    conn.commit()
    return {'id': tid, 'title': title[:200], 'description': description[:1000],
            'due_date': due_date, 'priority': priority, 'completed': 0,
            'category': category}


def update_task(tid, device_id='default', **kwargs):
    conn = _get_conn()
    row = conn.execute("SELECT * FROM tasks WHERE id=? AND device_id=?", (tid, device_id)).fetchone()
    if not row:
        return None
    sets, vals = [], []
    for col in ('title', 'description', 'due_date', 'priority', 'completed', 'category'):
        if col in kwargs:
            sets.append(f'{col}=?')
            vals.append(kwargs[col])
    sets.append('updated_at=?')
    vals.append(time.time())
    vals.extend([tid, device_id])
    conn.execute(f"UPDATE tasks SET {','.join(sets)} WHERE id=? AND device_id=?", vals)
    conn.commit()
    return dict(conn.execute(
        "SELECT id,title,description,due_date,priority,completed,category,"
        "created_at,updated_at FROM tasks WHERE id=?", (tid,)
    ).fetchone())


def toggle_task(tid, device_id='default'):
    conn = _get_conn()
    row = conn.execute("SELECT completed FROM tasks WHERE id=? AND device_id=?", (tid, device_id)).fetchone()
    if not row:
        return None
    new_val = 0 if row['completed'] else 1
    conn.execute("UPDATE tasks SET completed=?, updated_at=? WHERE id=? AND device_id=?",
                 (new_val, time.time(), tid, device_id))
    conn.commit()
    return new_val


def delete_task(tid, device_id='default'):
    conn = _get_conn()
    conn.execute("DELETE FROM tasks WHERE id=? AND device_id=?", (tid, device_id))
    conn.commit()


# ── Knowledge CRUD ──────────────────────────────────

def add_knowledge(device_id, content, subject='', relation='', category='general',
                  tags='', importance=0.5, source='conversation'):
    conn = _get_conn()
    kid = f"{int(time.time())}_{secrets.token_hex(4)}"
    now = time.time()
    conn.execute(
        "INSERT INTO knowledge (id, device_id, category, subject, relation, content, "
        "tags, importance, access_count, created_at, last_accessed, source) "
        "VALUES (?,?,?,?,?,?,?,?,0,?,?,?)",
        (kid, device_id, category[:50], subject[:200], relation[:100],
         content[:1000], tags[:200], importance, now, now, source[:50])
    )
    conn.commit()
    return {'id': kid, 'subject': subject, 'content': content, 'category': category}


def search_knowledge(device_id, query, limit=8):
    conn = _get_conn()
    words = [w.strip().lower() for w in query.split() if len(w.strip()) > 1]
    if not words:
        rows = conn.execute(
            "SELECT * FROM knowledge WHERE device_id=? "
            "ORDER BY importance DESC, last_accessed DESC LIMIT ?",
            (device_id, limit)
        ).fetchall()
        for r in rows:
            conn.execute("UPDATE knowledge SET access_count=access_count+1, last_accessed=? WHERE id=?",
                         (time.time(), r['id']))
        conn.commit()
        return [dict(r) for r in rows]

    conditions = []
    params = [device_id]
    for w in words[:6]:
        safe_w = w.replace('%', '').replace('_', '')
        conditions.append(
            "(LOWER(subject) LIKE ? OR LOWER(content) LIKE ? OR LOWER(tags) LIKE ?)"
        )
        params.extend([f'%{safe_w}%'] * 3)

    where = ' OR '.join(conditions)
    rows = conn.execute(
        f"SELECT * FROM knowledge WHERE device_id=? AND ({where}) "
        f"ORDER BY importance DESC, last_accessed DESC LIMIT ?",
        params + [limit]
    ).fetchall()

    for r in rows:
        conn.execute("UPDATE knowledge SET access_count=access_count+1, last_accessed=? WHERE id=?",
                     (time.time(), r['id']))
    conn.commit()
    return [dict(r) for r in rows]


def get_all_knowledge(device_id):
    conn = _get_conn()
    rows = conn.execute(
        "SELECT * FROM knowledge WHERE device_id=? ORDER BY category, created_at DESC",
        (device_id,)
    ).fetchall()
    return [dict(r) for r in rows]


def get_knowledge_stats(device_id):
    conn = _get_conn()
    total = conn.execute("SELECT COUNT(*) FROM knowledge WHERE device_id=?", (device_id,)).fetchone()[0]
    cats = conn.execute(
        "SELECT category, COUNT(*) as cnt FROM knowledge WHERE device_id=? GROUP BY category",
        (device_id,)
    ).fetchall()
    return {'total': total, 'categories': {r['category']: r['cnt'] for r in cats}}


def delete_knowledge(kid, device_id):
    conn = _get_conn()
    conn.execute("DELETE FROM knowledge WHERE id=? AND device_id=?", (kid, device_id))
    conn.commit()
