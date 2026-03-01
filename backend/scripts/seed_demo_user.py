#!/usr/bin/env python3
"""
Seed a pre-populated demo account for screenshots and report deliverables.

Creates user "demo" / "demo123" with one device and full content:
reminders, alarms, contacts, notes, tasks, knowledge, profile, voice history.

Idempotent: if user "demo" already exists, all demo data for that device
is cleared and re-seeded so you can re-run to refresh content.

Run from repo root: python backend/scripts/seed_demo_user.py
Or from backend:  python scripts/seed_demo_user.py
"""

import os
import sys

# Ensure backend is on path and DB path is correct (backend/m3.db)
_backend = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if _backend not in sys.path:
    sys.path.insert(0, _backend)
os.chdir(_backend)

import database

DEMO_USERNAME = 'demo'
DEMO_PASSWORD = 'demo123'
DEMO_DEVICE_NAME = 'Demo M3 Device'


def _clear_demo_data(device_id):
    """Remove all reminders, alarms, contacts, notes, tasks, knowledge, history for device."""
    conn = database._get_conn()
    for table in ('reminders', 'alarms', 'contacts', 'notes', 'tasks', 'knowledge', 'history'):
        conn.execute(f'DELETE FROM {table} WHERE device_id=?', (device_id,))
    conn.commit()


def main():
    database.init_db()
    conn = database._get_conn()

    # Resolve or create demo user and device
    row = conn.execute("SELECT id FROM users WHERE username=?", (DEMO_USERNAME,)).fetchone()
    if row:
        user_id = row['id']
        device_id = database.get_user_device_id(user_id)
        print(f'[seed_demo] Demo user already exists. Re-seeding data for device {device_id}.')
        conn.execute("UPDATE devices SET name=? WHERE id=?", (DEMO_DEVICE_NAME, device_id))
        conn.commit()
        _clear_demo_data(device_id)
    else:
        try:
            out = database.create_user(DEMO_USERNAME, DEMO_PASSWORD)
        except ValueError as e:
            print(f'[seed_demo] Error: {e}')
            sys.exit(1)
        user_id = out['id']
        device_id = out['device_id']
        api_key = out['api_key']
        conn.execute("UPDATE devices SET name=? WHERE id=?", (DEMO_DEVICE_NAME, device_id))
        conn.commit()
        print(f'[seed_demo] Created user "{DEMO_USERNAME}" and device "{DEMO_DEVICE_NAME}".')

    # Re-fetch API key if we just re-seeded existing user
    api_key_row = conn.execute("SELECT api_key FROM devices WHERE id=?", (device_id,)).fetchone()
    api_key = api_key_row['api_key'] if api_key_row else '(see device list in dashboard)'

    # ── Reminders (3–5) ──
    database.add_reminder('Take aspirin at 8 PM', device_id=device_id, due_date='2025-03-02 20:00', priority='high')
    database.add_reminder('Call doctor for follow-up', device_id=device_id, due_date='2025-03-05 10:00', priority='medium')
    database.add_reminder('Buy groceries', device_id=device_id, priority='medium')
    database.add_reminder('Pick up prescription', device_id=device_id, due_date='2025-03-03 14:00', priority='high')
    database.add_reminder('Exercise 30 min', device_id=device_id, priority='low')

    # ── Alarms (2–3) ──
    database.add_alarm('07:00', 'Wake up', device_id=device_id, repeat='daily')
    database.add_alarm('12:00', 'Lunch reminder', device_id=device_id, repeat='daily')
    database.add_alarm('21:00', 'Wind down', device_id=device_id, repeat='none')

    # ── Contacts (3–5) ──
    database.add_contact('Dr. Smith', device_id=device_id, phone='+966501234567', email='dr.smith@clinic.com', relationship='Doctor')
    database.add_contact('Family', device_id=device_id, phone='+966509876543', relationship='Family')
    database.add_contact('Emergency', device_id=device_id, phone='997', relationship='Emergency')
    database.add_contact('Ahmed', device_id=device_id, phone='+966551112233', email='ahmed@example.com', relationship='Friend')
    database.add_contact('Caregiver', device_id=device_id, phone='+966552223344', relationship='Caregiver')

    # ── Notes (3–4, 1–2 pinned) ──
    database.add_note('Morning routine: meds, breakfast, short walk.', title='Daily routine', device_id=device_id, category='health', pinned=1)
    database.add_note('Backup codes for 2FA are in the drawer.', title='Security notes', device_id=device_id, category='general', pinned=1)
    database.add_note('Recipe: boil pasta 10 min, add sauce and basil.', title='Pasta recipe', device_id=device_id, category='general', pinned=0)
    database.add_note('WiFi: HomeNetwork / pass: demo2025', title='WiFi', device_id=device_id, category='general', pinned=0)

    # ── Tasks (3–5, mix completed and active) ──
    t1 = database.add_task('Set up medication reminder', device_id=device_id, due_date='2025-03-01', priority='high')
    t2 = database.add_task('Review weekly goals', device_id=device_id, due_date='2025-03-07', priority='medium')
    t3 = database.add_task('Call family', device_id=device_id, priority='medium')
    database.add_task('Read 20 pages', device_id=device_id, due_date='2025-03-02', priority='low')
    database.add_task('Back up phone', device_id=device_id, priority='low')
    database.update_task(t1['id'], device_id=device_id, completed=1)
    database.update_task(t2['id'], device_id=device_id, completed=1)

    # ── Knowledge (5–8) ──
    database.add_knowledge(device_id, 'User prefers morning meetings.', subject='Schedule', relation='preference', category='preferences', importance=0.8)
    database.add_knowledge(device_id, 'Allergy: peanuts. Avoid all peanut products.', subject='Allergies', relation='medical', category='health', importance=1.0)
    database.add_knowledge(device_id, 'Ahmed', subject='User name', relation='name', category='profile', importance=0.9)
    database.add_knowledge(device_id, 'Takes blood pressure medication at 8 AM and 8 PM.', subject='Medication', relation='schedule', category='health', importance=0.9)
    database.add_knowledge(device_id, 'Primary language: Arabic; also comfortable in English.', subject='Language', relation='preference', category='profile', importance=0.7)
    database.add_knowledge(device_id, 'Likes brief, concise answers rather than long explanations.', subject='Communication', relation='preference', category='preferences', importance=0.6)
    database.add_knowledge(device_id, 'Emergency contact: Family at +966509876543', subject='Emergency', relation='contact', category='contacts', importance=1.0)

    # ── Profile ──
    database.update_profile({
        'name': 'Demo User',
        'language': 'English',
        'notes': 'Pre-populated demo account for report screenshots and testing.',
    }, device_id=device_id)

    # ── History (4–6 turns for Voice tab) ──
    turns = [
        ('user', 'What is the weather like today?'),
        ('assistant', 'I don’t have access to live weather. You can ask me to set a reminder or check your schedule.'),
        ('user', 'Remind me to take my medicine at 8 PM.'),
        ('assistant', 'Done. I’ve added a reminder for 8 PM to take your medicine.'),
        ('user', 'Who is my doctor?'),
        ('assistant', 'Dr. Smith is in your contacts. You can call or message from the Contacts app.'),
    ]
    for role, text in turns:
        database.add_history(role, text, device_id=device_id)

    print('')
    print('Demo account ready.')
    print('  Username:  ', DEMO_USERNAME)
    print('  Password:  ', DEMO_PASSWORD)
    print('  Device:    ', DEMO_DEVICE_NAME)
    print('  Device ID: ', device_id)
    print('  API Key:   ', api_key)
    print('')
    print('Log in at /dashboard or the companion app, then capture screenshots.')
    print('Paste the API key into the ESP32 config or the Device page for hardware testing.')
    print('')


if __name__ == '__main__':
    main()
