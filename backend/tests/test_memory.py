"""Tests for memory module."""

import os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))


class TestHistory:
    def test_add_and_get(self):
        from memory import add_history, get_history
        add_history('user', 'hello')
        add_history('assistant', 'hi there')
        hist = get_history()
        assert len(hist) == 2
        assert hist[0]['role'] == 'user'
        assert hist[0]['text'] == 'hello'
        assert hist[1]['role'] == 'assistant'

    def test_truncation(self):
        from memory import add_history, get_history
        for i in range(60):
            add_history('user', f'message {i}')
        hist = get_history()
        assert len(hist) == 50  # MAX_HISTORY = 50

    def test_text_limit(self):
        from memory import add_history, get_history
        long_text = 'x' * 1000
        add_history('user', long_text)
        hist = get_history()
        assert len(hist[0]['text']) == 500  # text[:500]

    def test_has_timestamp(self):
        from memory import add_history, get_history
        before = time.time()
        add_history('user', 'test')
        after = time.time()
        hist = get_history()
        assert before <= hist[0]['time'] <= after


class TestProfile:
    def test_default_profile(self):
        from memory import get_profile
        p = get_profile()
        assert p['name'] == 'User'
        assert 'notes' in p
        assert 'interests' in p

    def test_update_profile(self):
        from memory import get_profile, update_profile
        update_profile({'name': 'Ali'})
        p = get_profile()
        assert p['name'] == 'Ali'
        assert p['language'] == 'English'  # unchanged

    def test_merge_update(self):
        from memory import get_profile, update_profile
        update_profile({'name': 'Test'})
        update_profile({'interests': ['reading']})
        p = get_profile()
        assert p['name'] == 'Test'
        assert p['interests'] == ['reading']


class TestBuildContext:
    def test_contains_profile(self):
        from memory import build_context, update_profile
        update_profile({'name': 'TestUser'})
        ctx = build_context()
        assert 'TestUser' in ctx
        assert 'M3' in ctx
        assert 'ACTION' in ctx

    def test_contains_history(self):
        from memory import build_context, add_history
        add_history('user', 'hello world')
        ctx = build_context()
        assert 'hello world' in ctx

    def test_contains_reminders(self):
        from memory import build_context
        from database import add_reminder
        add_reminder('take pills')
        ctx = build_context()
        assert 'take pills' in ctx

    def test_contains_tasks(self):
        from memory import build_context
        from database import add_task
        add_task('Finish report')
        ctx = build_context()
        assert 'Finish report' in ctx

    def test_knowledge_recalled_by_query(self):
        from memory import build_context, add_knowledge
        add_knowledge('default', 'Allergic to shellfish', subject='allergy', tags='food health')
        ctx = build_context('default', user_message='what food allergies do I have')
        assert 'shellfish' in ctx

    def test_has_new_actions(self):
        from memory import build_context
        ctx = build_context()
        assert 'ADD_TASK' in ctx
        assert 'REMEMBER' in ctx
        assert 'TOGGLE_REMINDER' in ctx
        assert 'COMPLETE_TASK' in ctx


class TestKnowledgeSystem:
    def test_add_and_search(self):
        from memory import add_knowledge, search_knowledge
        add_knowledge('default', 'Favorite color is blue', subject='color')
        results = search_knowledge('default', 'blue color')
        assert len(results) >= 1
        assert 'blue' in results[0]['content']

    def test_get_all(self):
        from memory import add_knowledge, get_all_knowledge
        add_knowledge('default', 'Fact 1')
        add_knowledge('default', 'Fact 2')
        items = get_all_knowledge('default')
        assert len(items) == 2

    def test_stats(self):
        from memory import add_knowledge, get_knowledge_stats
        add_knowledge('default', 'Pref 1', category='preference')
        add_knowledge('default', 'Habit 1', category='habit')
        stats = get_knowledge_stats('default')
        assert stats['total'] == 2
        assert 'preference' in stats['categories']

    def test_delete(self):
        from memory import add_knowledge, delete_knowledge, get_all_knowledge
        item = add_knowledge('default', 'To remove')
        delete_knowledge(item['id'], 'default')
        assert len(get_all_knowledge('default')) == 0
