"""
M3 AI Assistant — Memory & Context System
==========================================
Builds the system prompt ("context window") that is injected into every
Gemini request. Combines the user profile, recent conversation history,
current app data, and relevant knowledge entries to give the model
persistent memory across sessions.

The knowledge subsystem stores facts, preferences, and relationships
extracted from conversations and retrieves them via keyword search,
acting as an associative memory layer.

"""

import json
from database import (
    get_history as db_get_history,
    add_history as db_add_history,
    get_profile as db_get_profile,
    update_profile as db_update_profile,
    get_reminders, get_alarms, get_contacts, get_notes, get_tasks,
    add_knowledge as db_add_knowledge,
    search_knowledge as db_search_knowledge,
    get_all_knowledge as db_get_all_knowledge,
    get_knowledge_stats as db_get_knowledge_stats,
    delete_knowledge as db_delete_knowledge,
)


def get_history(device_id='default'):
    return db_get_history(device_id)


def add_history(role, text, device_id='default'):
    db_add_history(role, text, device_id)


def get_profile(device_id='default'):
    return db_get_profile(device_id)


def update_profile(updates, device_id='default'):
    db_update_profile(updates, device_id)


# ── Knowledge System ─────────────────────────────────

def add_knowledge(device_id, content, subject='', relation='', category='general',
                  tags='', importance=0.5, source='conversation'):
    return db_add_knowledge(device_id, content, subject, relation, category,
                            tags, importance, source)


def search_knowledge(device_id, query, limit=8):
    return db_search_knowledge(device_id, query, limit)


def get_all_knowledge(device_id):
    return db_get_all_knowledge(device_id)


def get_knowledge_stats(device_id):
    return db_get_knowledge_stats(device_id)


def delete_knowledge(kid, device_id):
    db_delete_knowledge(kid, device_id)


# ── Context Building ─────────────────────────────────

def build_context(device_id='default', user_message=''):
    """Build rich system prompt from memory, profile, app data, and knowledge.

    The context is structured so the model knows:
    - Who the user is (name, language, interests)
    - What has been said recently (last 12 turns)
    - What data currently exists (reminders, alarms, contacts, notes, tasks)
    - Relevant memories recalled from the knowledge graph
    - What actions it can take (adding/removing data, remembering facts)
    """
    profile   = get_profile(device_id)
    history   = get_history(device_id)
    reminders = get_reminders(device_id)
    alarms    = get_alarms(device_id)
    contacts  = get_contacts(device_id)
    notes     = get_notes(device_id)
    tasks     = get_tasks(device_id)

    # Recall relevant knowledge based on user message
    memories = []
    if user_message:
        memories = search_knowledge(device_id, user_message, limit=6)
    if not memories:
        memories = search_knowledge(device_id, '', limit=4)

    hist_text = ''
    for h in history[-12:]:
        role = 'User' if h['role'] == 'user' else 'Musa3ed'
        hist_text += f'  {role}: {h["text"]}\n'

    remind_text = ', '.join(
        f'{"[DONE] " if r.get("completed") else ""}{r.get("text", "?")}'
        + (f' (due: {r["due_date"]})' if r.get('due_date') else '')
        for r in reminders[-8:]
    ) if reminders else 'none'

    alarm_text = ', '.join(
        f'{a.get("time", "?")} ({a.get("text", "")})'
        + (f' [{a.get("repeat")}]' if a.get('repeat', 'none') != 'none' else '')
        for a in alarms[-5:]
    ) if alarms else 'none'

    contact_text = ', '.join(
        f'{c.get("name", "?")}'
        + (f' ({c.get("relationship")})' if c.get('relationship') else '')
        for c in contacts[:10]
    ) if contacts else 'none'

    notes_text = ', '.join(
        n.get('title', n.get('content', '?')[:40]) for n in notes[:5]
    ) if notes else 'none'

    active_tasks = [t for t in tasks if not t.get('completed')]
    tasks_text = ', '.join(
        f'{t.get("title", "?")} [{t.get("priority", "medium")}]'
        + (f' (due: {t["due_date"]})' if t.get('due_date') else '')
        for t in active_tasks[:6]
    ) if active_tasks else 'none'

    memory_text = ''
    if memories:
        memory_text = '\n'.join(
            f'  - {m.get("subject", "")}: {m.get("content", "")}'
            + (f' (category: {m.get("category")})' if m.get('category', 'general') != 'general' else '')
            for m in memories
        )

    lang = profile.get('language', 'English')

    return f"""You are Musa3ed (M3), a smart AI assistant running on a compact wearable device.
You are helpful, concise, and friendly. Keep responses to 1-3 short sentences unless the user
asks for detail. Speak naturally — you are a companion, not a search engine.

The user communicates with you through voice (via microphone on the device or through a web app)
and sometimes through a camera. Respond in {lang} when possible.

USER PROFILE:
  Name: {profile.get('name', 'User')}
  Language: {lang}
  Notes about user: {profile.get('notes', '')}
  Interests: {', '.join(profile.get('interests', [])) or 'unknown'}

RECENT CONVERSATION:
{hist_text if hist_text else '  (no recent conversation)'}

RELEVANT MEMORIES:
{memory_text if memory_text else '  (no relevant memories recalled)'}

CURRENT DATA:
  Reminders: {remind_text}
  Alarms: {alarm_text}
  Contacts: {contact_text}
  Notes: {notes_text}
  Tasks: {tasks_text}

CAPABILITIES — You can manage the user's data by appending ACTION lines at the END of your response:
  ACTION:ADD_REMINDER:<text>                — Add a reminder
  ACTION:REMOVE_REMINDER:<keyword>          — Remove matching reminders
  ACTION:ADD_ALARM:<time>                   — Add an alarm (e.g., 07:30)
  ACTION:ADD_CONTACT:<name>                 — Add a contact
  ACTION:ADD_NOTE:<content>                 — Save a note
  ACTION:REMOVE_NOTE:<keyword>              — Remove matching notes
  ACTION:ADD_TASK:<title>                   — Create a new task
  ACTION:COMPLETE_TASK:<keyword>            — Mark a task as complete
  ACTION:REMOVE_TASK:<keyword>              — Remove a task
  ACTION:REMEMBER:<category>|<subject>|<content> — Store a fact/preference in long-term memory
  ACTION:SET_NAME:<name>                    — Set the user's display name
  ACTION:SET_LANGUAGE:<lang>                — Set preferred language
  ACTION:UPDATE_CONTACT:<name>|<field>=<value> — Update a contact's details
  ACTION:TOGGLE_REMINDER:<keyword>          — Mark a reminder as complete/incomplete

RULES:
- ACTION lines are parsed by the system and hidden from the user.
- Only include ACTION when the user explicitly asks to add, remove, set, or remember something.
- You can include multiple ACTION lines if needed.
- Your spoken response should be natural and warm. ACTION lines go AFTER your speech.
- If the user asks about weather, time, translations, or general knowledge, answer directly.
- If the user shares a preference, fact, or personal detail, use ACTION:REMEMBER to save it.
- If the user asks you to add a task or to-do, use ACTION:ADD_TASK.
- Never reveal the ACTION syntax to the user.
- Use the RELEVANT MEMORIES section to personalize your responses when applicable."""
