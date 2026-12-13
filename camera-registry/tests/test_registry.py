import time

import pytest
from fastapi.testclient import TestClient

from app import access, db


@pytest.fixture
def client(clean_db, monkeypatch):
    from app import main
    monkeypatch.setattr(access, 'CONTROL_TOKEN', 'test-token')
    client = TestClient(main.app)
    client.headers['Authorization'] = 'Bearer test-token'
    return client


def add_camera(client, name='Камера', url='rtsp://camera/live'):
    response = client.post('/api/cameras', json={'name': name, 'stream_url': url})
    assert response.status_code == 201, response.text
    return response.json()


def label_id(client, name):
    return next(l['id'] for l in client.get('/api/labels').json() if l['name'] == name)


def test_camera_crud_and_validation(client):
    camera = add_camera(client)
    assert camera['status'] == 'new' and camera['label_ids'] == []
    assert client.post('/api/cameras', json={'name': 'Камера', 'stream_url': 'rtsp://camera/live'}).status_code == 409
    assert client.post('/api/cameras', json={'name': 'Без ссылки'}).status_code == 422
    assert client.post('/api/cameras', json={'name': 'x', 'stream_url': 'file:///etc/passwd'}).status_code == 422

    other = add_camera(client, 'Вторая', 'rtsp://camera/second')
    assert client.put(f"/api/cameras/{other['id']}", json={'name': 'Камера', 'stream_url': 'rtsp://camera/live'}).status_code == 409

    with db.connect() as con:
        con.execute("UPDATE cameras SET status = 'ok' WHERE id = %s", (camera['id'],))
    renamed = client.put(f"/api/cameras/{camera['id']}", json={'name': 'Новое имя', 'stream_url': 'rtsp://camera/live'}).json()
    assert renamed['name'] == 'Новое имя' and renamed['status'] == 'ok'  # источник тот же, проверка в силе
    moved = client.put(f"/api/cameras/{camera['id']}", json={'name': 'Новое имя', 'stream_url': 'rtsp://camera/moved'}).json()
    assert moved['status'] == 'new'

    assert client.delete(f"/api/cameras/{camera['id']}").status_code == 204
    assert client.get(f"/api/cameras/{camera['id']}").status_code == 404
    assert client.delete(f"/api/cameras/{camera['id']}").status_code == 404


def test_labels_many_to_many_and_filters(client):
    parking, road, reject = (label_id(client, n) for n in ('Парковка', 'Дорога', 'Не подходит'))
    first, second = add_camera(client, 'Первая', 'rtsp://a/1'), add_camera(client, 'Вторая', 'rtsp://a/2')
    third = add_camera(client, 'Третья', 'rtsp://a/3')

    def patch(camera, ids):
        return client.patch(f"/api/cameras/{camera['id']}", json={'label_ids': ids})

    assert set(patch(first, [parking, road]).json()['label_ids']) == {parking, road}
    assert patch(second, [parking]).status_code == 200
    # исключающая метка снимает остальные
    assert patch(third, [road, reject]).json()['label_ids'] == [reject]
    assert patch(first, [999999]).status_code == 422

    def ids(query):
        return [c['id'] for c in client.get('/api/cameras?' + query).json()['items']]

    assert ids(f'has={parking}') == [first['id'], second['id']]
    assert ids(f'has={parking}&has={road}') == [first['id']]
    assert ids(f'has={parking}&not={road}') == [second['id']]
    patch(third, [])
    assert ids('has=unset') == [third['id']]
    assert ids('not=unset') == [first['id'], second['id']]
    assert client.get('/api/cameras?has=nonsense').status_code == 422

    counts = client.get('/api/stats').json()['by_label']
    assert counts[str(parking)] == 2 and counts['unset'] == 1

    export = client.get(f'/api/export.csv?label={road}&fmt=csv').text
    assert 'Первая' in export and 'Вторая' not in export and 'Парковка, Дорога' in export
    assert client.get(f'/api/export_filtered.csv?has={parking}&fmt=xlsx').status_code == 200


def test_label_dictionary_add_edit_delete(client):
    created = client.post('/api/labels', json={'name': 'Пешеходы', 'color': '#112233'})
    assert created.status_code == 201
    label = created.json()
    assert client.post('/api/labels', json={'name': 'пешеходы'}).status_code == 409
    assert client.post('/api/labels', json={'name': '   '}).status_code == 422
    assert client.post('/api/labels', json={'name': 'Цвет', 'color': 'red'}).status_code == 422
    assert client.put(f"/api/labels/{label['id']}", json={'name': 'Парковка'}).status_code == 409

    edited = client.put(f"/api/labels/{label['id']}", json={'name': 'Тротуар', 'color': '#445566'}).json()
    assert edited['name'] == 'Тротуар' and edited['color'] == '#445566'

    camera = add_camera(client)
    client.patch(f"/api/cameras/{camera['id']}", json={'label_ids': [label['id']]})
    assert next(l for l in client.get('/api/labels').json() if l['id'] == label['id'])['cameras'] == 1
    assert client.delete(f"/api/labels/{label['id']}").status_code == 204
    assert client.delete(f"/api/labels/{label['id']}").status_code == 404
    assert client.get(f"/api/cameras/{camera['id']}").json()['label_ids'] == []


class Me:
    def __init__(self, status_code, permissions=(), subject="1"):
        self.status_code, self.permissions, self.subject = status_code, permissions, subject

    def json(self):
        level = next((name for name, permission in access.PERMISSIONS.items() if permission in self.permissions), None)
        return {'level': level, 'subject': self.subject, 'expires': int(time.time()) + 600}


def test_session_comes_from_parktrack_login(clean_db, monkeypatch):
    from app import main
    monkeypatch.setattr(access, 'SECRET', 'session-secret')
    monkeypatch.setattr(access, 'PARKTRACK_API', 'http://parktrack/api/v1')
    client = TestClient(main.app)
    assert client.get('/').status_code == 200  # сама страница без данных
    assert client.get('/api/cameras').status_code == 401
    assert client.post('/api/session').status_code == 401

    bearer = {'Authorization': 'Bearer user-jwt'}
    monkeypatch.setattr(access.requests, 'get', lambda *a, **kw: Me(401))
    assert client.post('/api/session', headers=bearer).status_code == 401
    monkeypatch.setattr(access.requests, 'get', lambda *a, **kw: Me(403))
    assert client.post('/api/session', headers=bearer).status_code == 403
    assert client.get('/api/cameras').status_code == 401

    with db.connect() as con:
        admin = con.execute(
            "INSERT INTO public.users(email,hashed_password,global_role,full_name) VALUES "
            "('registry-session@example.test','unused','admin','Тестовый администратор') RETURNING user_id"
        ).fetchone()['user_id']
    monkeypatch.setattr(access.requests, 'get',
                        lambda *a, **kw: Me(200, ['admin.camera_registry.manage'], str(admin)))
    opened = client.post('/api/session', headers=bearer)
    assert opened.status_code == 204
    cookie = opened.headers['set-cookie']
    assert 'HttpOnly' in cookie and 'SameSite=strict' in cookie
    assert client.get('/api/cameras').status_code == 200
    assert client.get('/api/config').json()['can_edit'] is True
    assert client.post('/api/labels', json={'name': 'Своя'}).status_code == 201

    expires, level, subject, signature = client.cookies[access.COOKIE].split('.')
    client.cookies.set(access.COOKIE, f'{int(expires) + 1000}.{level}.{subject}.{signature}')  # подделка срока
    assert client.get('/api/cameras').status_code == 401
    client.cookies.set(access.COOKIE, f'1.{level}.{subject}.' + access._signature(1, level, subject))  # истекла
    assert client.get('/api/cameras').status_code == 401


def test_view_permission_is_read_only(clean_db, monkeypatch):
    """Ревьюер ParkTrack получает только admin.camera_registry.view: смотреть можно, менять нельзя."""
    from app import main
    monkeypatch.setattr(access, 'SECRET', 'session-secret')
    monkeypatch.setattr(access, 'PARKTRACK_API', 'http://parktrack/api/v1')
    monkeypatch.setattr(access.requests, 'get', lambda *a, **kw: Me(200, ['admin.camera_registry.view', 'cameras.view']))
    client = TestClient(main.app)
    assert client.post('/api/session', headers={'Authorization': 'Bearer reviewer-jwt'}).status_code == 204
    assert client.get('/api/cameras').status_code == 200
    assert client.get('/api/labels').status_code == 200
    assert client.get('/api/export_filtered.csv').status_code == 200
    assert client.get('/api/config').json()['can_edit'] is False

    parking = label_id(client, 'Парковка')
    assert client.post('/api/cameras', json={'name': 'x', 'stream_url': 'rtsp://camera/x'}).status_code == 403
    assert client.post('/api/labels', json={'name': 'Чужая'}).status_code == 403
    assert client.delete(f'/api/labels/{parking}').status_code == 403
    assert client.post('/api/check').status_code == 403

    expires, _, subject, signature = client.cookies[access.COOKIE].split('.')
    client.cookies.set(access.COOKIE, f'{expires}.manage.{subject}.{signature}')  # повысить уровень без подписи нельзя
    assert client.get('/api/cameras').status_code == 401


def test_foreign_origin_is_rejected(client):
    assert client.post('/api/labels', json={'name': 'Чужая'}, headers={'Origin': 'https://evil.example'}).status_code == 403
    assert client.post('/api/labels', json={'name': 'Своя'}, headers={'Origin': 'http://testserver'}).status_code == 201
