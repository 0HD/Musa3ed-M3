"""Tests for actions module."""

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))


class TestParseAndExecuteActions:
    def test_no_actions(self):
        from actions import parse_and_execute_actions
        result = parse_and_execute_actions("Hello! How are you?")
        assert result == "Hello! How are you?"

    def test_strips_action_lines(self):
        from actions import parse_and_execute_actions
        text = "Sure, I'll remind you.\nACTION:ADD_REMINDER:Buy milk"
        result = parse_and_execute_actions(text)
        assert result == "Sure, I'll remind you."
        assert 'ACTION' not in result

    def test_multiple_actions(self):
        from actions import parse_and_execute_actions
        text = "Done!\nACTION:ADD_REMINDER:Task 1\nACTION:ADD_ALARM:07:00"
        result = parse_and_execute_actions(text)
        assert result == "Done!"

    def test_action_with_colons_in_data(self):
        """ACTION:ADD_ALARM:07:30 should preserve '07:30' as the data."""
        from actions import parse_and_execute_actions
        from database import get_alarms
        text = "Alarm set!\nACTION:ADD_ALARM:07:30"
        parse_and_execute_actions(text)
        alarms = get_alarms()
        assert len(alarms) == 1
        assert alarms[0]['time'] == '07:30'

    def test_preserves_non_action_lines(self):
        from actions import parse_and_execute_actions
        text = "Line 1\nLine 2\nACTION:ADD_REMINDER:test\nLine 3"
        result = parse_and_execute_actions(text)
        assert 'Line 1' in result
        assert 'Line 2' in result
        assert 'Line 3' in result

    def test_incomplete_action_ignored(self):
        from actions import parse_and_execute_actions
        text = "Hello\nACTION:INVALID"
        result = parse_and_execute_actions(text)
        assert result == "Hello"


class TestExecuteAction:
    def test_add_reminder(self):
        from actions import execute_action
        from database import get_reminders
        execute_action('ADD_REMINDER', 'Buy groceries')
        items = get_reminders()
        assert len(items) == 1
        assert items[0]['text'] == 'Buy groceries'

    def test_remove_reminder(self):
        from actions import execute_action
        from database import add_reminder, get_reminders
        add_reminder('Buy groceries')
        add_reminder('Take pills')
        execute_action('REMOVE_REMINDER', 'groceries')
        items = get_reminders()
        assert len(items) == 1
        assert items[0]['text'] == 'Take pills'

    def test_add_alarm(self):
        from actions import execute_action
        from database import get_alarms
        execute_action('ADD_ALARM', '07:30')
        items = get_alarms()
        assert len(items) == 1
        assert items[0]['time'] == '07:30'

    def test_add_contact(self):
        from actions import execute_action
        from database import get_contacts
        execute_action('ADD_CONTACT', 'Doctor Ahmed')
        items = get_contacts()
        names = [c['name'] for c in items]
        assert 'Doctor Ahmed' in names

    def test_set_name(self):
        from actions import execute_action
        from memory import get_profile
        execute_action('SET_NAME', 'Ali')
        assert get_profile()['name'] == 'Ali'

    def test_profile_note(self):
        """ACTION:NOTE appends to user profile notes (observations)."""
        from actions import execute_action
        from memory import get_profile
        execute_action('NOTE', 'Likes morning walks')
        p = get_profile()
        assert 'morning walks' in p['notes']

    def test_profile_note_truncation(self):
        from actions import execute_action
        from memory import get_profile
        for i in range(20):
            execute_action('NOTE', f'Note number {i} with some extra text to fill space')
        p = get_profile()
        assert len(p['notes']) <= 500

    def test_add_note_to_notes_table(self):
        """ACTION:ADD_NOTE creates a note in the notes table."""
        from actions import execute_action
        from database import get_notes
        execute_action('ADD_NOTE', 'Buy groceries tomorrow')
        items = get_notes()
        assert len(items) == 1
        assert items[0]['content'] == 'Buy groceries tomorrow'

    def test_remove_note(self):
        from actions import execute_action
        from database import add_note, get_notes
        add_note('Remember to call mom')
        add_note('Buy milk')
        execute_action('REMOVE_NOTE', 'call mom')
        items = get_notes()
        assert len(items) == 1
        assert 'milk' in items[0]['content']

    def test_add_task(self):
        from actions import execute_action
        from database import get_tasks
        execute_action('ADD_TASK', 'Finish homework')
        items = get_tasks()
        assert len(items) == 1
        assert items[0]['title'] == 'Finish homework'

    def test_complete_task(self):
        from actions import execute_action
        from database import add_task, get_tasks
        add_task('Study math')
        execute_action('COMPLETE_TASK', 'math')
        items = get_tasks()
        assert items[0]['completed'] == 1

    def test_remove_task(self):
        from actions import execute_action
        from database import add_task, get_tasks
        add_task('Delete me')
        execute_action('REMOVE_TASK', 'delete')
        assert len(get_tasks()) == 0

    def test_remember(self):
        from actions import execute_action
        from memory import get_all_knowledge
        execute_action('REMEMBER', 'preference|coffee|Likes black coffee')
        items = get_all_knowledge('default')
        assert len(items) == 1
        assert 'coffee' in items[0]['content']
        assert items[0]['category'] == 'preference'

    def test_remember_simple(self):
        from actions import execute_action
        from memory import get_all_knowledge
        execute_action('REMEMBER', 'User likes hiking')
        items = get_all_knowledge('default')
        assert len(items) == 1
        assert 'hiking' in items[0]['content']

    def test_toggle_reminder(self):
        from actions import execute_action
        from database import add_reminder, get_reminders
        add_reminder('Test reminder')
        execute_action('TOGGLE_REMINDER', 'test')
        items = get_reminders()
        assert items[0]['completed'] == 1

    def test_update_contact(self):
        from actions import execute_action
        from database import add_contact, get_contacts
        add_contact('Ahmed')
        execute_action('UPDATE_CONTACT', 'ahmed|phone=+966555123456')
        contacts = get_contacts()
        ahmed = [c for c in contacts if c['name'] == 'Ahmed'][0]
        assert ahmed['phone'] == '+966555123456'
