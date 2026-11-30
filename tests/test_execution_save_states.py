"""记录与复盘的保存状态独立于旧提交状态，测试只用临时数据库。"""
from datetime import date, timedelta

from fastapi.testclient import TestClient

from app.main import create_app
from app.services.clock import today_iso
from test_review_workspace import plan_for


def test_saved_execution_and_review_are_independent(tmp_path):
    client = TestClient(create_app(database_path=tmp_path / 'states.db', disable_ai=True))
    day = str(date.today() - timedelta(days=1))
    state = lambda: client.get(f'/api/daily-execution/{day}').json()
    assert state()['has_execution'] is False
    assert state()['has_review'] is False
    draft = client.post('/api/daily-plans/draft', json={'date':day, 'energy':'normal', 'day_type':'normal'}).json()
    client.post(f'/api/daily-plans/{day}/approve')
    assert state()['has_execution'] is False  # 计划不等于执行记录。
    task = draft['tasks'][0]
    response = client.post(f'/api/daily-execution/{day}/segments', json={
        'task_id':task['id'], 'segment_kind':'effective',
        'started_at':f'{day}T09:00:00', 'ended_at':f'{day}T09:00:20',
    })
    assert response.status_code == 200
    assert state()['has_execution'] is True  # 小于一分钟也是真实记录。
    assert state()['plan']['status'] == 'approved'
    review = client.get(f'/api/daily-review/{day}').json()
    assert review['has_execution'] is True and review['has_review'] is False
    week = client.get(f'/api/weekly-review?anchor_date={day}').json()
    assert week['actual_seconds'] == 20  # 无须提交即可计入。
    client.post('/api/daily-reviews', json={'date':day, 'effective_method':'', 'mood':'平稳', 'tomorrow_focus':'继续学习'})
    assert state()['has_execution'] is True and state()['has_review'] is True
    segment = state()['segments'][0]
    client.delete(f"/api/daily-execution/{day}/segments/{segment['id']}")
    assert state()['has_execution'] is False and state()['has_review'] is True


def test_only_review_does_not_claim_learning_records_saved(tmp_path):
    client = TestClient(create_app(database_path=tmp_path / 'review.db', disable_ai=True))
    day = str(date.today())
    assert client.post('/api/daily-reviews', json={'date':day, 'effective_method':'', 'mood':'平稳', 'tomorrow_focus':'今天休息'}).status_code == 200
    for path in [f'/api/daily-execution/{day}', f'/api/daily-review/{day}']:
        result = client.get(path).json()
        assert result['has_review'] is True and result['has_execution'] is False


def test_stop_uses_click_elapsed_and_is_scoped_to_the_original_segment(tmp_path, monkeypatch):
    client = TestClient(create_app(database_path=tmp_path / 'stop.db', disable_ai=True))
    day = today_iso()
    task = plan_for(client, day)['tasks'][0]
    path = f'/api/daily-execution/{day}'
    monkeypatch.setattr('app.api._now_iso', lambda: f'{day}T09:00:00')
    first = client.post(f'{path}/tasks/start', json={'task_id': task['id']}).json()['active_segment']
    payload = {'segment_id': first['id'], 'started_at': first['started_at'], 'elapsed_seconds': 17}

    monkeypatch.setattr('app.api._now_iso', lambda: f'{day}T09:00:25')
    stale = client.post(f'{path}/stop', json=payload | {'started_at': f'{day}T08:59:50'})
    assert stale.status_code == 409
    assert client.get(path).json()['active_segment']['id'] == first['id']
    stopped = client.post(f'{path}/stop', json=payload)
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()['segments'][0]['ended_at'] == f'{day}T09:00:17'

    second = client.post(f'{path}/tasks/start', json={'task_id': task['id']}).json()['active_segment']
    repeated = client.post(f'{path}/stop', json=payload)
    assert repeated.status_code == 200
    assert repeated.json()['active_segment']['id'] == second['id']
    assert repeated.json()['segments'][0]['seconds'] == 17

    monkeypatch.setattr('app.api._now_iso', lambda: f'{day}T09:00:30')
    too_far = client.post(f'{path}/stop', json={
        'segment_id': second['id'], 'started_at': second['started_at'], 'elapsed_seconds': 100,
    })
    assert too_far.status_code == 200
    assert too_far.json()['segments'][-1]['ended_at'] == f'{day}T09:00:30'
