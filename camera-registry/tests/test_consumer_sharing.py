from contextlib import contextmanager
from app import integration


def test_stopping_preview_removes_only_its_consumer(monkeypatch):
    class Cursor:
        def fetchone(self):
            return {'name': 'camera_media_bindings'}
    class Connection:
        def execute(self, *args):
            return Cursor()
    @contextmanager
    def connect():
        yield Connection()
    class Reply:
        def json(self):
            return {'observed': 'RUNNING', 'ready': True}
    calls = []
    def call(method, path, **kwargs):
        calls.append((method, path))
        return Reply()
    monkeypatch.setattr(integration.db, 'connect', connect)
    monkeypatch.setattr(integration, 'call', call)
    result = integration.shared_state({'kind': 'cameras', 'camera_id': 17, 'source_id': 'shared-camera'}, 'stop')
    assert calls == [
        ('DELETE', '/api/hls/CAMERA/shared-camera/consumers/registry.17.preview'),
        ('GET', '/api/hls/CAMERA/shared-camera'),
    ]
    assert result['running'] is True
