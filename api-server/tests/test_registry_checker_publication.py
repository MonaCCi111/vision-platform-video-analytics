import sys
from pathlib import Path
from contextlib import contextmanager
from unittest.mock import Mock
import numpy as np
import cv2
import pytest


@pytest.fixture
def checker(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[2]/'camera-registry'))
    from app import checker
    return checker


def test_configuration_change_discards_old_frame_before_publication(checker,monkeypatch):
    old={'stream_url':'rtsp://old/live'}; current={'stream_url':'rtsp://new/live'}
    con=Mock(); con.execute.return_value.fetchone.return_value=current
    @contextmanager
    def connect(): yield con
    publish=Mock(); monkeypatch.setattr(checker.db,'connect',connect)
    monkeypatch.setattr(checker.db,'lock_camera',lambda *args: None)
    monkeypatch.setattr(checker,'save_thumb',publish)
    checker.save_result({'id':1,'_configuration':checker.configuration(old),'_frame':np.zeros((2,3,3),dtype=np.uint8)})
    publish.assert_not_called()
    assert all('UPDATE cameras' not in call.args[0] for call in con.execute.call_args_list)


def test_successful_check_defers_file_write_until_configuration_validation(checker,tmp_path,monkeypatch):
    publish=Mock(); monkeypatch.setattr(checker,'save_thumb',publish)
    frame=np.zeros((2,3,3),dtype=np.uint8)
    result=checker._ok({'id':1},{'id':1},frame,{})
    assert result['_frame'] is frame and result['resolution']=='3x2'
    publish.assert_not_called()


def test_thumbnail_publication_leaves_complete_files_and_no_staging(checker,tmp_path,monkeypatch):
    monkeypatch.setattr(checker.db,'THUMBS_DIR',tmp_path)
    monkeypatch.setattr(checker.db,'SMALL_DIR',tmp_path/'small'); (tmp_path/'small').mkdir()
    checker.save_thumb(1,np.zeros((100,160,3),dtype=np.uint8))
    assert cv2.imread(str(tmp_path/'1.jpg')).shape[:2]==(100,160)
    assert cv2.imread(str(tmp_path/'small'/'1.jpg')) is not None
    assert not list(tmp_path.rglob('*.part'))
