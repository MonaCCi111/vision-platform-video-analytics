import os
os.environ.setdefault('DATABASE_URL','postgresql://unused:unused@localhost/unused')
from types import SimpleNamespace
from uuid import uuid4
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from src.dependencies import get_current_user
from src.database import get_db
from src.routers.media import router, registry_router
from src.services.training_access import TrainingAccessPolicy, TrainingAction


@pytest.mark.parametrize('role,technical,allowed', [('admin',False,True),('reviewer',False,False),('user',False,False),('admin',True,False)])
@pytest.mark.parametrize('action', list(TrainingAction))
def test_policy(role,technical,allowed,action):
    user=SimpleNamespace(global_role=role,_authenticated_via_api_token=technical)
    assert TrainingAccessPolicy.allows(user,action) is allowed


@pytest.mark.parametrize('role,technical',[('reviewer',False),('user',False),('admin',True)])
@pytest.mark.parametrize('scope',['cameras','registry-cameras'])
def test_all_training_reads_reject_before_database(role,technical,scope):
    app=FastAPI(); app.include_router(router); app.include_router(registry_router)
    app.dependency_overrides[get_current_user]=lambda: SimpleNamespace(global_role=role,_authenticated_via_api_token=technical)
    app.dependency_overrides[get_db]=lambda: None
    with TestClient(app) as client:
        for suffix in ['training-capabilities','training-jobs','1/media-state','1/training',f'1/training/{uuid4()}/archive']:
            assert client.get(f'/{scope}/{suffix}').status_code==403


@pytest.mark.parametrize('role,technical',[('reviewer',False),('user',False),('admin',True)])
def test_library_endpoints_cannot_bypass_policy(role,technical):
    from src.routers.material_library import router as library
    app=FastAPI(); app.include_router(library)
    app.dependency_overrides[get_current_user]=lambda: SimpleNamespace(global_role=role,_authenticated_via_api_token=technical)
    app.dependency_overrides[get_db]=lambda: None
    identifier=str(uuid4())
    with TestClient(app) as client:
        for path in ['', '/cameras','/exports',f'/{identifier}/content',f'/exports/{identifier}',f'/exports/{identifier}/content']:
            assert client.get('/training-materials'+path).status_code==403
        assert client.patch(f'/training-materials/{identifier}',json={'display_name':'Test','version':0}).status_code==403
        assert client.delete(f'/training-materials/{identifier}?version=0').status_code==403
        assert client.post('/training-materials/exports',json={'request_id':identifier,'artifact_ids':[identifier]}).status_code==403
        assert client.delete(f'/training-materials/exports/{identifier}').status_code==403


def test_anonymous_library_requires_authentication():
    from src.routers.material_library import router as library
    app=FastAPI(); app.include_router(library); app.dependency_overrides[get_db]=lambda: None
    with TestClient(app) as client:
        assert client.get('/training-materials').status_code==401


@pytest.mark.parametrize('technical',[False,True])
def test_session_capabilities_are_derived_from_same_policy(technical):
    from src.routers.auth import router as auth_router
    from src.db_models import GlobalRole
    user=SimpleNamespace(user_id=1,email='admin@example.test',full_name='Admin',
                         global_role=GlobalRole.admin,permissions=[],memberships=[],
                         _authenticated_via_api_token=technical)
    app=FastAPI(); app.include_router(auth_router)
    app.dependency_overrides[get_current_user]=lambda: user
    with TestClient(app) as client:
        response=client.get('/auth/me')
        assert response.status_code==200,response.text
        expected=[] if technical else [action.value for action in TrainingAction]
        assert response.json()['training_actions']==expected
