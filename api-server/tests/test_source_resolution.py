import os
os.environ.setdefault('DATABASE_URL','postgresql://unused:unused@localhost/unused')
from datetime import datetime, timezone, timedelta
from unittest.mock import Mock
import pytest
from src.services.media_integration.source_resolver import SourceResolver
from src.services.media_integration.reconcile import Reconciler
from src.services.media_integration.domain import IntegrationError

NOW=datetime(2026,11,15,tzinfo=timezone.utc)


def binding(**values):
    return dict(id='binding',origin_scope='REGISTRY',origin_camera_id=1,registry_current=True,
                camera_id=None,source='https://source.test/live.m3u8?token=configured',source_type='HLS',
                remote_id='remote',inference_desired=True,**values)


def test_fresh_resolved_access_is_cached_without_network(monkeypatch):
    get=Mock(side_effect=AssertionError('Network must not be used'))
    monkeypatch.setattr('requests.get',get)
    row=binding(resolved_source='https://source.test/live.m3u8?token=new',source_checked_at=NOW)
    assert SourceResolver().resolve(row,NOW+timedelta(seconds=299))==row['resolved_source']


def test_provider_refresh_uses_internal_endpoint_and_validates_revision(monkeypatch):
    row=binding(source_checked_at=NOW-timedelta(minutes=6))
    response=Mock(status_code=200)
    response.json.return_value={'configured_source':row['source'],'url':'https://source.test/live.m3u8?token=fresh'}
    get=Mock(return_value=response); monkeypatch.setattr('requests.get',get)
    assert SourceResolver().resolve(row,NOW).endswith('token=fresh')
    assert get.call_args.kwargs['allow_redirects'] is False
    response.json.return_value['configured_source']='rtsp://replacement/live'
    with pytest.raises(IntegrationError,match='SOURCE_REVISION_CHANGED'): SourceResolver().resolve(row,NOW)


def test_credentials_refresh_keeps_java_id_and_does_not_reset_plans():
    client=Mock(); checkpoints=Mock(); resolver=Mock()
    resolver.resolve.return_value='https://source.test/live.m3u8?token=fresh'
    client.bind_hls.return_value={'observed':'RUNNING','ready':True}
    row=binding(resolved_source='https://source.test/live.m3u8?token=old',source_checked_at=NOW-timedelta(minutes=6))
    assert Reconciler(client,checkpoints,lambda:NOW,resolver).binding(row)=='remote'
    client.refresh_camera_access.assert_called_once_with('remote',resolver.resolve.return_value)
    client.create_camera.assert_not_called(); client.control_plan.assert_not_called()


def test_failed_create_replay_uses_frozen_provisioning_payload():
    row=binding(resolved_source='https://source.test/live.m3u8?token=first'); row['remote_id']=None
    client=Mock(); checkpoints=Mock(); resolver=Mock()
    client.create_camera.return_value={'id':'recovered'}; client.bind_hls.return_value={'observed':'STARTING'}
    resolver.resolve.return_value='https://source.test/live.m3u8?token=rotated'
    result=Reconciler(client,checkpoints,lambda:NOW,resolver).binding(row)
    assert result=='recovered'
    assert client.create_camera.call_args.args[2]==row['resolved_source']
    client.refresh_camera_access.assert_called_once_with('recovered',resolver.resolve.return_value)


def test_cached_resolution_does_not_slide_expiration_forever():
    row=binding(resolved_source='https://source.test/live.m3u8',source_checked_at=NOW)
    client=Mock(); checkpoints=Mock(); resolver=Mock()
    resolver.resolve.return_value=row['resolved_source']; client.bind_hls.return_value={'observed':'RUNNING','ready':True}
    Reconciler(client,checkpoints,lambda:NOW+timedelta(seconds=10),resolver).binding(row)
    assert all('source_checked_at' not in call.kwargs for call in checkpoints.binding.call_args_list)


def test_zero_modules_keeps_preview_consumer_independent():
    row=binding(preview_desired=True); row['inference_desired']=False
    client=Mock(); checkpoints=Mock(); client.unbind_hls.return_value={'observed':'RUNNING','ready':True}
    assert Reconciler(client,checkpoints,lambda:NOW).binding(row)=='remote'
    client.bind_hls.assert_called_once_with('remote','registry.1.preview')
    client.unbind_hls.assert_called_once_with('remote','parktrack.binding.inference')


@pytest.mark.parametrize('kind,interval,duration',[('JPEG',None,0),('MP4',None,3),('JPEG',15,0),('MP4',30,5)])
def test_capture_or_plan_uses_existing_source_identity_without_resolving_job(kind,interval,duration):
    client=Mock(); checkpoints=Mock(); resolver=Mock()
    resolver.resolve.side_effect=AssertionError('A job has no provider source configuration')
    client.create_collection.return_value={'id':'collection'}
    client.capture.return_value={'id':'run'}
    client.capture_status.return_value={'id':'run','status':'SUCCEEDED'}
    client.create_plan.return_value={'id':'plan'}
    client.plan.return_value={'id':'plan','status':'ACTIVE','version':0}
    client.status_batch.return_value={'plans':[{'id':'plan','status':'ACTIVE'}],'activePlanRuns':[]}
    row={'id':'job','kind':kind,'interval_seconds':interval,'duration_seconds':duration,'starts_at':NOW,
         'desired':'ACTIVE','observed':'PENDING','submission_started':False}
    Reconciler(client,checkpoints,lambda:NOW,resolver).job(row,'canonical-camera')
    resolver.resolve.assert_not_called()
    if interval is None:
        client.capture.assert_called_once_with('canonical-camera','collection',idempotency_key='pt.capture.job',duration_seconds=duration if kind=='MP4' else None)
    else:
        assert client.create_plan.call_args.args[:2]==('canonical-camera','collection')
    assert any(call.kwargs.get('observed')==('SUCCEEDED' if interval is None else 'ACTIVE') for call in checkpoints.job.call_args_list)


def test_capture_replay_after_lost_response_keeps_submission_identity():
    from parktrack_media import TransportError
    client=Mock(); checkpoints=Mock()
    client.capture.side_effect=[TransportError('response lost'),{'id':'run'}]
    client.capture_status.return_value={'id':'run','status':'SUCCEEDED'}
    row={'id':'job','kind':'JPEG','interval_seconds':None,'duration_seconds':0,'starts_at':NOW,
         'desired':'ACTIVE','observed':'PENDING','collection_id':'collection','submission_started':False}
    reconciler=Reconciler(client,checkpoints,lambda:NOW)
    reconciler.job(row,'camera')
    reconciler.job({**row,'submission_started':True},'camera')
    assert client.capture.call_args_list[0]==client.capture.call_args_list[1]
    assert any(call.kwargs.get('submission_started') is True for call in checkpoints.job.call_args_list)
    assert checkpoints.job.call_args.kwargs['observed']=='SUCCEEDED'



def test_cancel_existing_preview_even_during_provider_failure():
    row = binding(preview_desired=False)
    client, checkpoints, resolver = Mock(), Mock(), Mock()
    resolver.resolve.side_effect = IntegrationError("SOURCE_RESOLUTION_UNAVAILABLE")
    assert Reconciler(client, checkpoints, lambda: NOW, resolver).binding(row) is None
    client.unbind_hls.assert_called_once_with("remote", "registry.1.preview")
    client.bind_hls.assert_not_called()



def test_hls_failure_forces_provider_refresh_after_one_minute(monkeypatch):
    row = binding(resolved_source="https://source.test/live.m3u8?token=old",
                  source_checked_at=NOW, observed="RETRY_WAIT", error_code="STREAM_EXITED")
    response = Mock(status_code=200)
    response.json.return_value = {"configured_source": row["source"],
                                  "url": "https://source.test/live.m3u8?token=new"}
    request = Mock(return_value=response)
    monkeypatch.setattr("requests.get", request)
    assert SourceResolver().resolve(row, NOW + timedelta(seconds=59)) == row["resolved_source"]
    request.assert_not_called()
    assert SourceResolver().resolve(row, NOW + timedelta(seconds=60)) == response.json.return_value["url"]
    assert request.call_args.kwargs["params"] == {"refresh": "true"}


def test_hls_capacity_does_not_force_provider_refresh(monkeypatch):
    row = binding(source_checked_at=NOW, resolved_source="https://source.test/live.m3u8",
                  observed="RETRY_WAIT", error_code="STREAM_CAPACITY_REACHED")
    request = Mock()
    monkeypatch.setattr("requests.get", request)
    assert SourceResolver().resolve(row, NOW + timedelta(seconds=90)) == row["resolved_source"]
    request.assert_not_called()
