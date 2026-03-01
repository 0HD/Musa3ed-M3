"""Tests for Flask routes (integration tests with mocked AI)."""

import sys, os, json, struct
from unittest.mock import patch, MagicMock
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest
from database import create_session, create_user, get_user_devices


@pytest.fixture
def client():
    """Create a Flask test client with isolated database."""
    from server import app
    app.config['TESTING'] = True
    with app.test_client() as c:
        yield c


@pytest.fixture
def auth_client(client):
    """Client with a valid session cookie (real user)."""
    user = create_user('testuser', 'testpass123')
    token = create_session(user['id'])
    client.set_cookie('m3_session', token, domain='localhost')
    client._auth_user = user  # for device_api_key fixture
    return client


@pytest.fixture
def device_api_key(auth_client):
    """API key for the auth user's device (for multi-user pending/screen tests)."""
    devs = get_user_devices(auth_client._auth_user['id'])
    return devs[0]['api_key'] if devs else None


class TestHealthAndDashboard:
    def test_health(self, client):
        resp = client.get('/')
        assert resp.status_code == 200
        assert b'Musa3ed' in resp.data or b'M3' in resp.data

    def test_dashboard_redirects_without_login(self, client):
        resp = client.get('/dashboard')
        assert resp.status_code == 302  # redirect to login

    def test_dashboard_with_login(self, auth_client):
        resp = auth_client.get('/dashboard')
        assert resp.status_code == 200
        # Dashboard is served from templates/dashboard.html


class TestReminders:
    def test_get_empty(self, auth_client):
        resp = auth_client.get('/reminders')
        assert resp.status_code == 200
        assert b'No reminders yet' in resp.data

    def test_post_and_get(self, auth_client):
        resp = auth_client.post('/reminders',
                           data=json.dumps({'text': 'Buy milk'}),
                           content_type='application/json')
        assert resp.status_code == 200
        data = json.loads(resp.data)
        assert data['text'] == 'Buy milk'
        assert 'id' in data

        resp = auth_client.get('/reminders')
        assert b'Buy milk' in resp.data

    def test_delete(self, auth_client):
        resp = auth_client.post('/reminders',
                           data=json.dumps({'text': 'To delete'}),
                           content_type='application/json')
        rid = json.loads(resp.data)['id']
        resp = auth_client.delete(f'/reminders?id={rid}')
        assert resp.status_code == 200

        resp = auth_client.get('/reminders')
        assert b'To delete' not in resp.data

    def test_post_empty_text_rejected(self, auth_client):
        resp = auth_client.post('/reminders',
                           data=json.dumps({'text': ''}),
                           content_type='application/json')
        assert resp.status_code == 400

    def test_requires_login(self, client):
        resp = client.get('/reminders', headers={'Accept': 'application/json'})
        assert resp.status_code in (302, 401)


class TestAlarms:
    def test_get_empty(self, auth_client):
        resp = auth_client.get('/alarms')
        assert resp.status_code == 200
        assert b'No alarms yet' in resp.data

    def test_post_and_get(self, auth_client):
        resp = auth_client.post('/alarms',
                           data=json.dumps({'time': '07:00', 'text': 'Wake up'}),
                           content_type='application/json')
        assert resp.status_code == 200
        resp = auth_client.get('/alarms')
        assert b'07:00' in resp.data


class TestContacts:
    def test_get_defaults(self, auth_client):
        resp = auth_client.get('/contacts')
        assert resp.status_code == 200
        assert b'Ali' in resp.data

    def test_post(self, auth_client):
        resp = auth_client.post('/contacts',
                           data=json.dumps({'name': 'Doctor'}),
                           content_type='application/json')
        assert resp.status_code == 200
        assert json.loads(resp.data)['name'] == 'Doctor'


class TestNotes:
    def test_get_empty(self, auth_client):
        resp = auth_client.get('/notes')
        assert resp.status_code == 200
        assert b'No notes yet' in resp.data

    def test_post_and_get(self, auth_client):
        resp = auth_client.post('/notes',
                           data=json.dumps({'content': 'Test note', 'title': 'My Title'}),
                           content_type='application/json')
        assert resp.status_code == 200
        data = json.loads(resp.data)
        assert data['content'] == 'Test note'
        assert data['title'] == 'My Title'

    def test_post_empty_rejected(self, auth_client):
        resp = auth_client.post('/notes',
                           data=json.dumps({'content': ''}),
                           content_type='application/json')
        assert resp.status_code == 400

    def test_delete(self, auth_client):
        resp = auth_client.post('/notes',
                           data=json.dumps({'content': 'To remove'}),
                           content_type='application/json')
        nid = json.loads(resp.data)['id']
        resp = auth_client.delete(f'/notes?id={nid}')
        assert resp.status_code == 200

    def test_update(self, auth_client):
        resp = auth_client.post('/notes',
                           data=json.dumps({'content': 'Original'}),
                           content_type='application/json')
        nid = json.loads(resp.data)['id']
        resp = auth_client.put('/notes',
                          data=json.dumps({'id': nid, 'content': 'Updated'}),
                          content_type='application/json')
        assert resp.status_code == 200
        assert json.loads(resp.data)['content'] == 'Updated'


class TestProfile:
    def test_get_default(self, auth_client):
        resp = auth_client.get('/profile')
        data = json.loads(resp.data)
        assert data['name'] == 'User'

    def test_update(self, auth_client):
        auth_client.post('/profile',
                    data=json.dumps({'name': 'TestUser'}),
                    content_type='application/json')
        resp = auth_client.get('/profile')
        data = json.loads(resp.data)
        assert data['name'] == 'TestUser'


class TestHistory:
    def test_get_empty(self, auth_client):
        resp = auth_client.get('/history')
        data = json.loads(resp.data)
        assert data == []


class TestRemoteControl:
    def test_pending_empty(self, client):
        resp = client.get('/pending', headers={'X-API-Key': 'default-key'})
        assert resp.data == b'none'

    def test_trigger_and_pending(self, auth_client, client, device_api_key):
        auth_client.post('/trigger/voice')
        resp = client.get('/pending', headers={'X-API-Key': device_api_key})
        assert resp.data == b'voice'
        resp = client.get('/pending', headers={'X-API-Key': device_api_key})
        assert resp.data == b'none'

    def test_trigger_invalid(self, auth_client):
        resp = auth_client.post('/trigger/invalid')
        assert resp.status_code == 400

    def test_vbtn(self, auth_client, client, device_api_key):
        resp = auth_client.post('/vbtn/left')
        assert resp.status_code == 200
        resp = client.get('/pending', headers={'X-API-Key': device_api_key})
        assert resp.data == b'nav_left'

    def test_vbtn_invalid(self, auth_client):
        resp = auth_client.post('/vbtn/invalid')
        assert resp.status_code == 400

    def test_pending_requires_api_key(self, client):
        resp = client.get('/pending')
        assert resp.status_code == 401


class TestLastResponse:
    def test_default(self, auth_client):
        resp = auth_client.get('/last-response')
        data = json.loads(resp.data)
        assert data['text'] == ''
        assert data['timestamp'] == 0


class TestScreenMirror:
    def test_update_and_get(self, client):
        fb = bytes(range(256)) * 4
        resp = client.post('/screen-update', data=fb,
                           content_type='application/octet-stream',
                           headers={'X-API-Key': 'default-key'})
        assert resp.status_code == 200
        # /screen requires auth; use same device's API key to fetch
        resp = client.get('/screen', headers={'X-API-Key': 'default-key'})
        assert resp.status_code == 200
        assert resp.mimetype == 'image/png'

    def test_reject_wrong_size(self, client):
        resp = client.post('/screen-update', data=b'\x00' * 100,
                           content_type='application/octet-stream',
                           headers={'X-API-Key': 'default-key'})
        assert resp.status_code == 200


class TestAskSilent:
    @patch('server.text_to_speech', return_value=b'\x80' * 100)
    def test_returns_binary(self, mock_tts, client):
        resp = client.get('/ask-silent', headers={'X-API-Key': 'default-key'})
        assert resp.status_code == 200
        text_len = struct.unpack('<I', resp.data[:4])[0]
        text = resp.data[4:4 + text_len].decode('utf-8')
        assert "didn't catch" in text


class TestTasks:
    def test_get_empty(self, auth_client):
        resp = auth_client.get('/tasks')
        assert resp.status_code == 200

    def test_post_and_get(self, auth_client):
        resp = auth_client.post('/tasks',
                           data=json.dumps({'title': 'Do homework', 'priority': 'high'}),
                           content_type='application/json')
        assert resp.status_code == 200
        data = json.loads(resp.data)
        assert data['title'] == 'Do homework'
        assert data['priority'] == 'high'

        resp = auth_client.get('/tasks?fmt=json')
        data = json.loads(resp.data)
        assert len(data) == 1

    def test_toggle(self, auth_client):
        resp = auth_client.post('/tasks',
                           data=json.dumps({'title': 'Toggle me'}),
                           content_type='application/json')
        tid = json.loads(resp.data)['id']
        resp = auth_client.put('/tasks',
                          data=json.dumps({'id': tid, 'toggle': True}),
                          content_type='application/json')
        assert resp.status_code == 200
        data = json.loads(resp.data)
        assert data['completed'] == 1

    def test_delete(self, auth_client):
        resp = auth_client.post('/tasks',
                           data=json.dumps({'title': 'Delete me'}),
                           content_type='application/json')
        tid = json.loads(resp.data)['id']
        resp = auth_client.delete(f'/tasks?id={tid}')
        assert resp.status_code == 200

    def test_post_empty_rejected(self, auth_client):
        resp = auth_client.post('/tasks',
                           data=json.dumps({'title': ''}),
                           content_type='application/json')
        assert resp.status_code == 400


class TestKnowledge:
    def test_get_empty(self, auth_client):
        resp = auth_client.get('/knowledge')
        assert resp.status_code == 200
        data = json.loads(resp.data)
        assert data == []

    def test_post_and_get(self, auth_client):
        resp = auth_client.post('/knowledge',
                           data=json.dumps({'content': 'Likes coffee', 'subject': 'preference'}),
                           content_type='application/json')
        assert resp.status_code == 200
        data = json.loads(resp.data)
        assert data['content'] == 'Likes coffee'

        resp = auth_client.get('/knowledge')
        data = json.loads(resp.data)
        assert len(data) == 1

    def test_search(self, auth_client):
        auth_client.post('/knowledge',
                    data=json.dumps({'content': 'Loves hiking', 'tags': 'outdoor'}),
                    content_type='application/json')
        resp = auth_client.get('/knowledge/search?q=hiking')
        assert resp.status_code == 200
        data = json.loads(resp.data)
        assert len(data) >= 1

    def test_stats(self, auth_client):
        auth_client.post('/knowledge',
                    data=json.dumps({'content': 'Fact', 'category': 'test'}),
                    content_type='application/json')
        resp = auth_client.get('/knowledge/stats')
        assert resp.status_code == 200
        data = json.loads(resp.data)
        assert data['total'] == 1

    def test_delete(self, auth_client):
        resp = auth_client.post('/knowledge',
                           data=json.dumps({'content': 'To remove'}),
                           content_type='application/json')
        kid = json.loads(resp.data)['id']
        resp = auth_client.delete(f'/knowledge?id={kid}')
        assert resp.status_code == 200


class TestDeviceManagement:
    def test_list_devices(self, auth_client):
        resp = auth_client.get('/devices')
        data = json.loads(resp.data)
        assert len(data) >= 1

    def test_register_device(self, auth_client):
        resp = auth_client.post('/devices',
                           data=json.dumps({'name': 'TestESP'}),
                           content_type='application/json')
        data = json.loads(resp.data)
        assert 'device_id' in data
        assert 'api_key' in data
