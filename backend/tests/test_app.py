import json
from datetime import datetime, timezone, timedelta
from fastapi.testclient import TestClient
from app.storage.service import StorageService, StorageError
from app.services.logic import countdown, urgency

def test_atomic_json_persistence(tmp_path):
    s=StorageService(tmp_path); s.write('tasks',[{'id':'a'}]); assert s.read('tasks')==[{'id':'a'}]
    assert list((tmp_path/'backups').glob('tasks-*.json'))

def test_corrupt_file_is_preserved(tmp_path):
    StorageService(tmp_path); p=tmp_path/'tasks.json'; p.write_text('{bad')
    try: StorageService(tmp_path)
    except StorageError: pass
    else: assert False
    assert p.read_text()=='{bad'

def test_countdown_and_urgency():
    due=(datetime.now(timezone.utc)+timedelta(days=2)).isoformat()
    c=countdown(due); assert not c['overdue'] and c['days'] in (1,2)
    assert countdown((datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat())['overdue']
    assert urgency({'id':'a','priority':'critical','estimated_minutes':30},[])>urgency({'id':'b','priority':'low','estimated_minutes':30},[])

def test_task_crud_and_restart(tmp_path,monkeypatch):
    monkeypatch.setattr('app.main.DATA_DIR',tmp_path/'data'); monkeypatch.setattr('app.main.store',StorageService(tmp_path/'data'))
    from app.main import app
    with TestClient(app) as c:
        payload={'title':'Persist me','scheduled_date':'2026-12-23','priority':'critical'}
        r=c.post('/api/tasks',json=payload); assert r.status_code==201; tid=r.json()['id']
        assert c.get('/api/tasks').json()['total']==1
        assert c.post(f'/api/tasks/{tid}/complete').json()['status']=='completed'
    s=StorageService(tmp_path/'data'); assert s.read('tasks')[0]['id']==tid
    with TestClient(app) as c: assert c.get(f'/api/tasks/{tid}').status_code==200

def test_dependency_cycle_rejected(tmp_path,monkeypatch):
    monkeypatch.setattr('app.main.DATA_DIR',tmp_path/'data'); monkeypatch.setattr('app.main.store',StorageService(tmp_path/'data'))
    from app.main import app
    with TestClient(app) as c:
        a=c.post('/api/tasks',json={'title':'A','scheduled_date':'2026-12-23'}).json()
        b=c.post('/api/tasks',json={'title':'B','scheduled_date':'2026-12-23','dependencies':[a['id']]}).json()
        changed={k:v for k,v in b.items() if k not in ('id','created_at','updated_at','completed_at')}; changed['dependencies']=[a['id']]
        # Making A depend on B closes a cycle.
        first={k:v for k,v in a.items() if k not in ('id','created_at','updated_at','completed_at')}; first['dependencies']=[b['id']]
        assert c.put(f"/api/tasks/{a['id']}",json=first).status_code==422
