"""Tests for the SQLite database layer."""

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from database import (
    register_device, get_device_by_key, list_devices,
    get_reminders, add_reminder, delete_reminder, delete_reminder_by_text,
    get_alarms, add_alarm, delete_alarm,
    get_contacts, add_contact, delete_contact,
    get_notes, add_note, update_note, delete_note, delete_note_by_text,
    get_history, add_history,
    get_profile, update_profile,
    create_session, validate_session, delete_session,
)


class TestDevices:
    def test_default_device_exists(self):
        devices = list_devices()
        assert any(d['id'] == 'default' for d in devices)

    def test_register_and_lookup(self):
        dev_id, api_key = register_device('TestDevice')
        assert dev_id
        assert api_key
        device = get_device_by_key(api_key)
        assert device['id'] == dev_id
        assert device['name'] == 'TestDevice'

    def test_invalid_key_returns_none(self):
        assert get_device_by_key('nonexistent-key') is None


class TestReminders:
    def test_empty_by_default(self):
        assert get_reminders() == []

    def test_add_and_get(self):
        item = add_reminder('Buy milk')
        assert item['text'] == 'Buy milk'
        assert item['id']
        items = get_reminders()
        assert len(items) == 1
        assert items[0]['text'] == 'Buy milk'

    def test_delete_by_id(self):
        item = add_reminder('To delete')
        delete_reminder(item['id'])
        assert len(get_reminders()) == 0

    def test_delete_by_text(self):
        add_reminder('Buy groceries')
        add_reminder('Walk the dog')
        delete_reminder_by_text('groceries')
        items = get_reminders()
        assert len(items) == 1
        assert items[0]['text'] == 'Walk the dog'

    def test_device_isolation(self):
        dev_id, _ = register_device('Other')
        add_reminder('Global reminder')
        add_reminder('Device reminder', dev_id)
        assert len(get_reminders()) == 1
        assert len(get_reminders(dev_id)) == 1

    def test_text_truncation(self):
        long_text = 'x' * 1000
        item = add_reminder(long_text)
        assert len(item['text']) == 500


class TestAlarms:
    def test_empty_by_default(self):
        assert get_alarms() == []

    def test_add_and_get(self):
        item = add_alarm('07:30', 'Morning alarm')
        assert item['time'] == '07:30'
        items = get_alarms()
        assert len(items) == 1

    def test_delete(self):
        item = add_alarm('08:00')
        delete_alarm(item['id'])
        assert len(get_alarms()) == 0


class TestContacts:
    def test_default_contacts_seeded(self):
        items = get_contacts()
        names = [c['name'] for c in items]
        assert 'Ali' in names
        assert 'Anas' in names

    def test_add_and_get(self):
        add_contact('Doctor Ahmed')
        items = get_contacts()
        names = [c['name'] for c in items]
        assert 'Doctor Ahmed' in names

    def test_delete(self):
        item = add_contact('To Remove')
        delete_contact(item['id'])
        items = get_contacts()
        assert not any(c['name'] == 'To Remove' for c in items)


class TestHistory:
    def test_empty_by_default(self):
        assert get_history() == []

    def test_add_and_get(self):
        add_history('user', 'Hello')
        add_history('assistant', 'Hi there!')
        h = get_history()
        assert len(h) == 2
        assert h[0]['role'] == 'user'
        assert h[1]['role'] == 'assistant'

    def test_truncation(self):
        for i in range(60):
            add_history('user', f'Message {i}')
        h = get_history()
        assert len(h) == 50  # MAX_HISTORY is 50

    def test_text_clipped(self):
        long = 'a' * 1000
        add_history('user', long)
        h = get_history()
        assert len(h[0]['text']) == 500  # text[:500] in add_history


class TestNotes:
    def test_empty_by_default(self):
        assert get_notes() == []

    def test_add_and_get(self):
        item = add_note('Buy groceries')
        assert item['content'] == 'Buy groceries'
        assert item['id']
        items = get_notes()
        assert len(items) == 1
        assert items[0]['content'] == 'Buy groceries'

    def test_auto_title(self):
        item = add_note('First line\nSecond line')
        assert item['title'] == 'First line'

    def test_explicit_title(self):
        item = add_note('Body text', title='My Title')
        assert item['title'] == 'My Title'

    def test_update(self):
        item = add_note('Original')
        updated = update_note(item['id'], content='Changed')
        assert updated['content'] == 'Changed'

    def test_delete_by_id(self):
        item = add_note('To delete')
        delete_note(item['id'])
        assert len(get_notes()) == 0

    def test_delete_by_text(self):
        add_note('Important note')
        add_note('Grocery list')
        delete_note_by_text('important')
        items = get_notes()
        assert len(items) == 1
        assert items[0]['content'] == 'Grocery list'

    def test_content_truncation(self):
        long = 'x' * 5000
        item = add_note(long)
        assert len(item['content']) == 2000

    def test_device_isolation(self):
        dev_id, _ = register_device('Other')
        add_note('Global note')
        add_note('Device note', device_id=dev_id)
        assert len(get_notes()) == 1
        assert len(get_notes(dev_id)) == 1


class TestProfile:
    def test_default_profile(self):
        p = get_profile()
        assert p['name'] == 'User'
        assert p['language'] == 'English'

    def test_update(self):
        update_profile({'name': 'Ali', 'language': 'Arabic'})
        p = get_profile()
        assert p['name'] == 'Ali'
        assert p['language'] == 'Arabic'

    def test_interests_roundtrip(self):
        update_profile({'interests': ['chess', 'reading']})
        p = get_profile()
        assert 'chess' in p['interests']
        assert 'reading' in p['interests']


class TestSessions:
    def test_create_and_validate(self):
        from database import create_user
        user = create_user('sessuser', 'pass123')
        token = create_session(user['id'])
        assert validate_session(token) == user['id']

    def test_invalid_token(self):
        assert validate_session('invalid-token') is None

    def test_delete(self):
        from database import create_user
        user = create_user('sessuser2', 'pass123')
        token = create_session(user['id'])
        delete_session(token)
        assert validate_session(token) is None


class TestTasks:
    def test_empty_by_default(self):
        from database import get_tasks
        assert get_tasks() == []

    def test_add_and_get(self):
        from database import add_task, get_tasks
        item = add_task('Buy groceries')
        assert item['title'] == 'Buy groceries'
        assert item['completed'] == 0
        items = get_tasks()
        assert len(items) == 1

    def test_toggle(self):
        from database import add_task, toggle_task, get_tasks
        item = add_task('Test task')
        result = toggle_task(item['id'])
        assert result == 1
        items = get_tasks()
        assert items[0]['completed'] == 1
        result = toggle_task(item['id'])
        assert result == 0

    def test_update(self):
        from database import add_task, update_task
        item = add_task('Original')
        updated = update_task(item['id'], title='Changed', priority='high')
        assert updated['title'] == 'Changed'
        assert updated['priority'] == 'high'

    def test_delete(self):
        from database import add_task, delete_task, get_tasks
        item = add_task('To delete')
        delete_task(item['id'])
        assert len(get_tasks()) == 0

    def test_device_isolation(self):
        from database import add_task, get_tasks
        dev_id, _ = register_device('Other')
        add_task('Global task')
        add_task('Device task', dev_id)
        assert len(get_tasks()) == 1
        assert len(get_tasks(dev_id)) == 1


class TestKnowledge:
    def test_add_and_get(self):
        from database import add_knowledge, get_all_knowledge
        item = add_knowledge('default', 'Likes coffee', subject='preference')
        assert item['content'] == 'Likes coffee'
        items = get_all_knowledge('default')
        assert len(items) == 1

    def test_search(self):
        from database import add_knowledge, search_knowledge
        add_knowledge('default', 'Prefers morning walks', subject='exercise', tags='health morning')
        add_knowledge('default', 'Allergic to peanuts', subject='allergy', tags='health food')
        results = search_knowledge('default', 'morning exercise')
        assert len(results) >= 1
        assert any('morning' in r['content'] for r in results)

    def test_search_empty_query(self):
        from database import add_knowledge, search_knowledge
        add_knowledge('default', 'Test fact')
        results = search_knowledge('default', '')
        assert len(results) >= 1

    def test_stats(self):
        from database import add_knowledge, get_knowledge_stats
        add_knowledge('default', 'Fact 1', category='preference')
        add_knowledge('default', 'Fact 2', category='preference')
        add_knowledge('default', 'Fact 3', category='health')
        stats = get_knowledge_stats('default')
        assert stats['total'] == 3
        assert stats['categories']['preference'] == 2
        assert stats['categories']['health'] == 1

    def test_delete(self):
        from database import add_knowledge, delete_knowledge, get_all_knowledge
        item = add_knowledge('default', 'To remove')
        delete_knowledge(item['id'], 'default')
        assert len(get_all_knowledge('default')) == 0

    def test_device_isolation(self):
        from database import add_knowledge, get_all_knowledge
        dev_id, _ = register_device('Other')
        add_knowledge('default', 'Global fact')
        add_knowledge(dev_id, 'Device fact')
        assert len(get_all_knowledge('default')) == 1
        assert len(get_all_knowledge(dev_id)) == 1


class TestUpgradedReminders:
    def test_add_with_due_date_and_priority(self):
        item = add_reminder('Test', due_date='2026-03-15', priority='high')
        assert item['due_date'] == '2026-03-15'
        assert item['priority'] == 'high'
        items = get_reminders()
        assert items[0]['priority'] == 'high'

    def test_toggle(self):
        from database import toggle_reminder
        item = add_reminder('Toggle test')
        result = toggle_reminder(item['id'])
        assert result == 1


class TestUpgradedAlarms:
    def test_add_with_repeat(self):
        from database import add_alarm, get_alarms
        item = add_alarm('08:00', 'Morning', repeat='daily')
        assert item['repeat'] == 'daily'
        items = get_alarms()
        assert items[0]['repeat'] == 'daily'

    def test_toggle(self):
        from database import add_alarm, toggle_alarm
        item = add_alarm('09:00')
        result = toggle_alarm(item['id'])
        assert result == 0


class TestUpgradedContacts:
    def test_add_with_extra_fields(self):
        item = add_contact('Test', phone='123', email='t@t.com',
                           birthday='2000-01-01', relationship='friend')
        assert item['email'] == 't@t.com'
        contacts = get_contacts()
        found = [c for c in contacts if c['name'] == 'Test']
        assert len(found) == 1
