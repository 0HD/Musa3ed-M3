"""
M3 AI Assistant — ACTION Parser & Executor
============================================
Extracts ACTION lines from AI responses and executes them to dynamically
manage reminders, alarms, contacts, notes, tasks, knowledge, and the
user profile.

The AI is instructed (via the system prompt) to append ACTION lines at
the end of its natural-language response. This module strips those lines
before they reach the user and executes the corresponding database
operations.

"""

from database import (
    add_reminder, delete_reminder_by_text, toggle_reminder,
    add_alarm, add_contact, update_contact,
    add_note, delete_note_by_text,
    add_task, update_task, delete_task, get_tasks,
    get_profile, update_profile, get_contacts,
)
from memory import add_knowledge

KNOWN_ACTIONS = frozenset({
    'ADD_REMINDER', 'REMOVE_REMINDER', 'TOGGLE_REMINDER',
    'ADD_ALARM',
    'ADD_CONTACT', 'UPDATE_CONTACT',
    'ADD_NOTE', 'REMOVE_NOTE',
    'ADD_TASK', 'COMPLETE_TASK', 'REMOVE_TASK',
    'REMEMBER',
    'SET_NAME', 'SET_LANGUAGE',
    'NOTE',
})


def parse_and_execute_actions(ai_text, device_id='default'):
    """Extract ACTION lines from AI response, execute them, return clean text.

    Lines beginning with ``ACTION:`` are removed from the user-facing text
    and dispatched to :func:`execute_action`.  Unrecognised or malformed
    action lines are silently discarded.
    """
    lines = ai_text.split('\n')
    clean_lines = []
    actions_taken = []

    for line in lines:
        stripped = line.strip()
        if stripped.startswith('ACTION:'):
            parts = stripped.split(':', 2)
            if len(parts) >= 3:
                action, data = parts[1].strip(), parts[2].strip()
                if action in KNOWN_ACTIONS:
                    try:
                        execute_action(action, data, device_id)
                        actions_taken.append(f'{action}:{data}')
                    except Exception as e:
                        print(f'[ACTION ERROR] {action}: {e}')
        else:
            clean_lines.append(line)

    if actions_taken:
        print(f'[ACTIONS] {actions_taken}')

    return '\n'.join(clean_lines).strip()


def execute_action(action, data, device_id='default'):
    """Dispatch a single action to the appropriate database function."""

    if action == 'ADD_REMINDER':
        add_reminder(data, device_id)
        print(f'[+] Reminder: {data}')

    elif action == 'REMOVE_REMINDER':
        delete_reminder_by_text(data, device_id)
        print(f'[-] Reminder: {data}')

    elif action == 'TOGGLE_REMINDER':
        from database import get_reminders
        rems = get_reminders(device_id)
        kw = data.lower()
        for r in rems:
            if kw in r.get('text', '').lower():
                toggle_reminder(r['id'], device_id)
                print(f'[~] Reminder toggled: {r["text"]}')
                break

    elif action == 'ADD_ALARM':
        add_alarm(data, '', device_id)
        print(f'[+] Alarm: {data}')

    elif action == 'ADD_CONTACT':
        add_contact(data, device_id)
        print(f'[+] Contact: {data}')

    elif action == 'UPDATE_CONTACT':
        _handle_update_contact(data, device_id)

    elif action == 'ADD_NOTE':
        add_note(data, device_id=device_id)
        print(f'[+] Note: {data[:60]}')

    elif action == 'REMOVE_NOTE':
        delete_note_by_text(data, device_id)
        print(f'[-] Note: {data}')

    elif action == 'ADD_TASK':
        add_task(data, device_id)
        print(f'[+] Task: {data}')

    elif action == 'COMPLETE_TASK':
        tasks = get_tasks(device_id)
        kw = data.lower()
        for t in tasks:
            if kw in t.get('title', '').lower() and not t.get('completed'):
                update_task(t['id'], device_id, completed=1)
                print(f'[~] Task completed: {t["title"]}')
                break

    elif action == 'REMOVE_TASK':
        tasks = get_tasks(device_id)
        kw = data.lower()
        for t in tasks:
            if kw in t.get('title', '').lower():
                delete_task(t['id'], device_id)
                print(f'[-] Task: {t["title"]}')
                break

    elif action == 'REMEMBER':
        _handle_remember(data, device_id)

    elif action == 'SET_NAME':
        update_profile({'name': data}, device_id)
        print(f'[PROFILE] Name: {data}')

    elif action == 'SET_LANGUAGE':
        update_profile({'language': data}, device_id)
        print(f'[PROFILE] Language: {data}')

    elif action == 'NOTE':
        p = get_profile(device_id)
        notes = p.get('notes', '')
        update_profile({'notes': (notes + '. ' + data)[-500:]}, device_id)
        print(f'[PROFILE] Note: {data}')


def _handle_remember(data, device_id):
    """Parse REMEMBER data: category|subject|content or just free text."""
    parts = data.split('|', 2)
    if len(parts) == 3:
        category, subject, content = parts[0].strip(), parts[1].strip(), parts[2].strip()
    elif len(parts) == 2:
        category, subject, content = 'general', parts[0].strip(), parts[1].strip()
    else:
        category, subject, content = 'general', '', data.strip()
    add_knowledge(device_id, content, subject=subject, category=category,
                  tags=subject, importance=0.6, source='conversation')
    print(f'[MEMORY] {category}/{subject}: {content[:60]}')


def _handle_update_contact(data, device_id):
    """Parse UPDATE_CONTACT data: name|field=value."""
    parts = data.split('|', 1)
    if len(parts) < 2:
        return
    name_kw = parts[0].strip().lower()
    field_part = parts[1].strip()
    if '=' not in field_part:
        return
    field, value = field_part.split('=', 1)
    field = field.strip().lower()
    value = value.strip()
    contacts = get_contacts(device_id)
    for c in contacts:
        if name_kw in c.get('name', '').lower():
            if field in ('phone', 'email', 'birthday', 'relationship', 'notes'):
                update_contact(c['id'], device_id, **{field: value})
                print(f'[~] Contact {c["name"]}: {field}={value}')
            break
