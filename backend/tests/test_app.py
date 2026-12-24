import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone, timedelta
from fastapi.testclient import TestClient
from app.storage.service import StorageService, StorageError
from app.services.logic import countdown, urgency
from app.services.learning import available_study_days, feasibility, lesson_progress, remaining_lesson_duration, suggested_lecture_target

def test_atomic_json_persistence(tmp_path):
    s=StorageService(tmp_path); s.write('tasks',[{'id':'a'}]); assert s.read('tasks')==[{'id':'a'}]
    assert list((tmp_path/'backups').glob('tasks-*.json'))
    with ThreadPoolExecutor(max_workers=8) as pool: list(pool.map(lambda i:s.append('task_history',{'id':str(i)}),range(80)))
    assert len(s.read('task_history'))==80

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

def test_dashboard_completed_total_refreshes_for_older_scheduled_task(tmp_path,monkeypatch):
    monkeypatch.setattr('app.main.DATA_DIR',tmp_path/'data'); monkeypatch.setattr('app.main.store',StorageService(tmp_path/'data'))
    from app.main import app
    scheduled=(datetime.now(timezone.utc).date()-timedelta(days=8)).isoformat()
    with TestClient(app) as c:
        created=c.post('/api/tasks',json={'title':'Completed history','scheduled_date':scheduled}).json()
        assert c.post(f"/api/tasks/{created['id']}/complete").json()['status']=='completed'
        dashboard=c.get('/api/dashboard').json()
        assert dashboard['completed']==1
        assert dashboard['today_completed']==0

def test_goal_course_lesson_progress_and_recommendation(tmp_path,monkeypatch):
    monkeypatch.setattr('app.main.DATA_DIR',tmp_path/'data'); monkeypatch.setattr('app.main.store',StorageService(tmp_path/'data'))
    from app.main import app
    due=(datetime.now(timezone.utc).date()+timedelta(days=30)).isoformat()
    with TestClient(app) as c:
        goal=c.post('/api/goals',json={'title':'Azure certification','goal_type':'certification','importance':5,'start_date':datetime.now(timezone.utc).date().isoformat(),'target_date':due,'estimated_effort_hours':30,'daily_study_target_minutes':60}).json()
        assert goal['progress']==0
        assert StorageService(tmp_path/'data').read('goals')[0]['id']==goal['id']
        resource=c.post('/api/learning-resources',json={'goal_id':goal['id'],'title':'Azure course','resource_type':'online_course'}).json()
        bulk=c.post(f"/api/learning-resources/{resource['id']}/lessons/bulk",json={'lessons':[{'title':'Networking','estimated_minutes':40},{'title':'Identity','estimated_minutes':30}]}).json()
        assert bulk['imported']==2
        lessons=c.get(f"/api/lessons?resource_id={resource['id']}").json()
        c.post(f"/api/lessons/{lessons[0]['id']}/complete")
        refreshed=c.get(f"/api/goals/{goal['id']}").json()
        assert refreshed['progress']==50 and refreshed['remaining_lessons']==1
        plan=c.get('/api/study-planner/today').json()
        assert plan['recommendations'][0]['goal_id']==goal['id']
        accepted=c.post(f"/api/study-planner/accept/{goal['id']}",json={}).json()
        assert accepted['task']['goal_id']==goal['id']

def test_goal_feasibility_handles_unknown_effort_and_zero_days():
    today=datetime.now(timezone.utc).date()
    unknown=feasibility({'target_date':today.isoformat(),'estimated_effort_hours':None},[],{},today)
    assert unknown['status']=='insufficient_data' and unknown['required_daily_hours'] is None
    due_today=feasibility({'target_date':today.isoformat(),'estimated_effort_hours':4,'actual_effort_hours':0,'daily_study_target_minutes':60,'preferred_study_days':[0,1,2,3,4]},[],{},today)
    assert due_today['remaining_study_days']==0 and due_today['status']=='at_risk'
    weighted=lesson_progress([{'estimated_minutes':20,'completed':True},{'estimated_minutes':60,'completed':False}])
    assert weighted['count_progress']==50 and weighted['duration_progress']==25

def test_task_search_matches_partial_category_priority_status_and_filters(tmp_path,monkeypatch):
    monkeypatch.setattr('app.main.DATA_DIR',tmp_path/'data'); monkeypatch.setattr('app.main.store',StorageService(tmp_path/'data'))
    from app.main import app
    with TestClient(app) as c:
        category=c.post('/api/categories',json={'name':'Cloud Learning','color':'#123456'}).json()
        task=c.post('/api/tasks',json={'title':'Azure study','description':'Prepare exam','scheduled_date':'2026-12-25','category_id':category['id'],'priority':'high','status':'pending'}).json()
        c.post('/api/tasks',json={'title':'Unrelated','scheduled_date':'2026-12-25','priority':'low','status':'completed'})
        assert c.get('/api/tasks?q=azU').json()['items'][0]['id']==task['id']
        assert c.get('/api/tasks?q=learn').json()['items'][0]['category_name']=='Cloud Learning'
        assert c.get('/api/tasks?q=HIG').json()['items'][0]['id']==task['id']
        assert c.get('/api/tasks?q=pend').json()['items'][0]['id']==task['id']
        combined=c.get('/api/tasks?q=azure&priority=high&status=pending').json()
        assert combined['total']==1 and combined['items'][0]['id']==task['id']
        assert c.get('/api/tasks?q=').json()['total']==2

def goal_payload(today,total=20,completed=0,target_days=20):
    return {'title':'Python course','goal_type':'online_course','priority':'high','start_date':today.isoformat(),'target_date':(today+timedelta(days=target_days)).isoformat(),'total_lectures':total,'completed_lectures':completed,'daily_lecture_target':1,'daily_study_target_minutes':45,'preferred_study_days':[0,1,2,3,4,5,6]}

def test_goal_lecture_activity_progress_correction_and_reopen(tmp_path,monkeypatch):
    monkeypatch.setattr('app.main.DATA_DIR',tmp_path/'data'); monkeypatch.setattr('app.main.store',StorageService(tmp_path/'data'))
    from app.main import app
    today=datetime.now(timezone.utc).date()
    with TestClient(app) as c:
        created=c.post('/api/goals',json=goal_payload(today,20,2)); assert created.status_code==201
        goal=created.json(); assert goal['progress']==10 and goal['remaining_lectures']==18
        original=c.get('/api/tasks').json()['items']; activities=[t for t in original if t.get('goal_activity') and t.get('goal_id')==goal['id']]
        assert activities and all(t['planned_lectures'] is not None for t in activities)
        ids={t['id'] for t in activities}
        c.post(f"/api/goals/{goal['id']}/activities/generate?horizon=14")
        again=[t for t in c.get('/api/tasks').json()['items'] if t.get('goal_activity') and t.get('goal_id')==goal['id']]
        assert {t['id'] for t in again}==ids
        activity=activities[0]
        done=c.post(f"/api/tasks/{activity['id']}/complete",json={'actual_lectures':3}); assert done.status_code==200
        assert c.get(f"/api/goals/{goal['id']}").json()['completed_lectures']==5
        assert c.post(f"/api/goals/{goal['id']}/progress",json={'completed_lectures':5}).status_code==200
        changed={k:v for k,v in done.json().items() if k not in ('id','created_at','updated_at','completed_at','goal_status','category_name')}
        changed['actual_lectures']=1
        assert c.put(f"/api/tasks/{activity['id']}",json=changed).status_code==200
        assert c.get(f"/api/goals/{goal['id']}").json()['completed_lectures']==3
        assert c.post(f"/api/tasks/{activity['id']}/reopen").status_code==200
        assert c.get(f"/api/goals/{goal['id']}").json()['completed_lectures']==2
        assert c.get(f"/api/goals/{goal['id']}").json()['progress']==10

def test_goal_pause_resume_and_calendar_visibility_without_duplicates(tmp_path,monkeypatch):
    monkeypatch.setattr('app.main.DATA_DIR',tmp_path/'data'); monkeypatch.setattr('app.main.store',StorageService(tmp_path/'data'))
    from app.main import app
    today=datetime.now(timezone.utc).date(); payload=goal_payload(today,10,0,8)
    with TestClient(app) as c:
        goal=c.post('/api/goals',json=payload).json(); gid=goal['id']; activities=lambda:[t for t in c.get('/api/tasks').json()['items'] if t.get('goal_id')==gid and t.get('goal_activity')]
        count=len(activities()); assert count>0
        activity_ids={t['id'] for t in activities()}
        assert any(r.get('task_id') in activity_ids and r.get('kind')=='goal_study' for r in c.get('/api/reminders').json())
        milestone=c.post('/api/milestones',json={'goal_id':gid,'title':'Checkpoint','target_date':(today+timedelta(days=1)).isoformat()}).json()
        due=datetime.combine(today+timedelta(days=2),datetime.min.time(),tzinfo=timezone.utc).isoformat()
        c.post('/api/tasks',json={'title':'Independent task','scheduled_date':today.isoformat(),'due_at':due})
        body={k:goal[k] for k in payload}; body['status']='paused'
        assert c.put(f'/api/goals/{gid}',json=body).status_code==200
        assert not any(r.get('task_id') in activity_ids and r.get('kind')=='goal_study' and not r.get('sent_at') for r in c.get('/api/reminders').json())
        assert c.post(f'/api/goals/{gid}/activities/generate').json()['created']==0
        active_calendar=c.get(f'/api/calendar?start={today.isoformat()}&end={(today+timedelta(days=8)).isoformat()}').json()
        assert not any(x['kind'] in ('goal_activity','milestone','goal_deadline') for x in active_calendar)
        assert any(x['kind']=='task' for x in active_calendar)
        paused=c.get(f'/api/calendar?start={today.isoformat()}&end={(today+timedelta(days=8)).isoformat()}&include_paused=true').json()
        assert any(x['kind']=='goal_activity' for x in paused) and any(x['kind']=='milestone' for x in paused)
        body['status']='active'; assert c.put(f'/api/goals/{gid}',json=body).status_code==200
        assert len(activities())==count
        assert any(r.get('task_id') in activity_ids and r.get('kind')=='goal_study' and not r.get('sent_at') for r in c.get('/api/reminders').json())
        body['preferred_study_days']=[0]; assert c.put(f'/api/goals/{gid}',json=body).status_code==200
        assert all(datetime.fromisoformat(t['scheduled_date']).weekday()==0 for t in activities() if t['status']=='pending')
        body['preferred_study_days']=[0,1,2,3,4,5,6]; assert c.put(f'/api/goals/{gid}',json=body).status_code==200
        assert len(activities())==count and all(t['status']=='pending' for t in activities())
        calendar=c.get(f'/api/calendar?start={today.isoformat()}&end={(today+timedelta(days=8)).isoformat()}').json()
        assert any(x['kind']=='goal_activity' for x in calendar) and any(x['kind']=='milestone' and x['id']==milestone['id'] for x in calendar)
        assert any(x['kind']=='goal_deadline' for x in calendar)
        assert any(x['kind']=='task_deadline' and x['title']=='Deadline: Independent task' for x in calendar)
        assert c.get('/api/dashboard').json()['active_goals']==1
        body['status']='completed'; assert c.put(f'/api/goals/{gid}',json=body).status_code==200
        assert c.post(f'/api/goals/{gid}/activities/generate').json()['created']==0
        body['status']='cancelled'; assert c.put(f'/api/goals/{gid}',json=body).status_code==200
        assert c.get('/api/dashboard').json()['active_goals']==0

def test_overdue_goal_keeps_generating_weekday_tasks_and_stops_on_completion(tmp_path,monkeypatch):
    monkeypatch.setattr('app.main.DATA_DIR',tmp_path/'data'); monkeypatch.setattr('app.main.store',StorageService(tmp_path/'data'))
    from app.main import app
    today=date(2026,12,25); monkeypatch.setattr('app.main.local_today',lambda:today)
    study_days=[today.weekday(),(today.weekday()+2)%7]
    payload={**goal_payload(today,total=2,completed=0,target_days=-1),'start_date':(today-timedelta(days=30)).isoformat(),'target_date':(today-timedelta(days=1)).isoformat(),'preferred_study_days':study_days}
    with TestClient(app) as c:
        response=c.post('/api/goals',json=payload)
        assert response.status_code==201 and response.headers['content-type'].startswith('application/json')
        goal=response.json(); gid=goal['id']; assert goal['overdue'] is True
        activities=lambda:[t for t in c.get('/api/tasks').json()['items'] if t.get('goal_id')==gid and t.get('goal_activity')]
        scheduled=activities(); assert scheduled and all(date.fromisoformat(t['scheduled_date'])>date.fromisoformat(goal['target_date']) for t in scheduled)
        assert all(date.fromisoformat(t['scheduled_date']).weekday() in study_days for t in scheduled)
        assert all(t['planned_lectures']==1 and t['goal_id']==gid for t in scheduled)
        assert c.get('/api/dashboard').json()['today_total']==1
        calendar=c.get(f"/api/calendar?start={today.isoformat()}&end={(today+timedelta(days=14)).isoformat()}").json()
        assert any(item.get('goal_id')==gid and item['kind']=='goal_activity' for item in calendar)
        original_ids={t['id'] for t in scheduled}
        assert c.post(f'/api/goals/{gid}/activities/generate').status_code==200
        assert {t['id'] for t in activities()}==original_ids
        paused_body={k:goal[k] for k in payload}; paused_body['status']='paused'
        paused=c.put(f'/api/goals/{gid}',json=paused_body)
        assert paused.status_code==200 and paused.json()['status']=='paused'
        assert c.post(f'/api/goals/{gid}/activities/generate').json()['created']==0
        paused_body['status']='active'; resumed=c.put(f'/api/goals/{gid}',json=paused_body)
        assert resumed.status_code==200 and resumed.json()['overdue'] is True
        assert {t['id'] for t in activities()}==original_ids
        today_activity=next(t for t in activities() if t['scheduled_date']==today.isoformat())
        done=c.post(f"/api/tasks/{today_activity['id']}/complete",json={'actual_lectures':2})
        assert done.status_code==200 and done.json()['status']=='completed'
        assert c.get(f'/api/goals/{gid}').json()['status']=='completed'
        assert c.post(f'/api/goals/{gid}/activities/generate').json()['created']==0
        stored=StorageService(tmp_path/'data')
        assert next(g for g in stored.read('goals') if g['id']==gid)['status']=='completed'
        assert any(t['id']==today_activity['id'] and t['status']=='completed' for t in stored.read('tasks'))

def test_cors_allows_vite_fallback_port(tmp_path,monkeypatch):
    monkeypatch.setattr('app.main.DATA_DIR',tmp_path/'data'); monkeypatch.setattr('app.main.store',StorageService(tmp_path/'data'))
    from app.main import app
    origin='http://127.0.0.1:5174'
    with TestClient(app) as c:
        response=c.options('/api/goals',headers={'Origin':origin,'Access-Control-Request-Method':'POST','Access-Control-Request-Headers':'content-type'})
        assert response.status_code==200
        assert response.headers.get('access-control-allow-origin')==origin

def test_goal_creation_validation_manual_progress_and_delete_detaches_tasks(tmp_path,monkeypatch):
    monkeypatch.setattr('app.main.DATA_DIR',tmp_path/'data'); monkeypatch.setattr('app.main.store',StorageService(tmp_path/'data'))
    from app.main import app
    today=datetime.now(timezone.utc).date()
    with TestClient(app) as c:
        assert c.post('/api/goals',json={'title':'Missing target'}).status_code==422
        assert c.post('/api/goals',json={**goal_payload(today,total=0,target_days=5),'total_lectures':0}).status_code==422
        goal=c.post('/api/goals',json={**goal_payload(today,total=0,target_days=5),'total_lectures':None,'completed_lectures':0}).json()
        assert c.post(f"/api/goals/{goal['id']}/progress",json={'progress':42}).json()['progress']==42
        activity=next(t for t in c.get('/api/tasks').json()['items'] if t.get('goal_id')==goal['id'])
        assert c.delete(f"/api/goals/{goal['id']}").status_code==204
        kept=c.get(f"/api/tasks/{activity['id']}").json()
        assert kept['goal_id'] is None and kept['goal_activity'] is False

def test_recommendation_rejection_and_study_session_effort_corrections(tmp_path,monkeypatch):
    monkeypatch.setattr('app.main.DATA_DIR',tmp_path/'data'); monkeypatch.setattr('app.main.store',StorageService(tmp_path/'data'))
    from app.main import app
    today=datetime.now(timezone.utc).date()
    with TestClient(app) as c:
        goal=c.post('/api/goals',json={**goal_payload(today,total=10,target_days=30),'total_lectures':None,'completed_lectures':0,'estimated_effort_hours':5}).json()
        recs=c.get('/api/study-planner/today').json()['recommendations']; assert any(x['goal_id']==goal['id'] for x in recs)
        first=c.post(f"/api/study-planner/accept/{goal['id']}",json={}).json()
        second=c.post(f"/api/study-planner/accept/{goal['id']}",json={}).json()
        assert first['task']['id']==second['task']['id']
        accepted=[p for p in c.get(f"/api/study-plans?goal_id={goal['id']}").json() if p['decision']=='accepted']
        assert len(accepted)==1
        c.post(f"/api/study-planner/reject/{goal['id']}",json={'reason':'Rest day'})
        assert all(x['goal_id']!=goal['id'] for x in c.get('/api/study-planner/today').json()['recommendations'])
        session=c.post('/api/study-sessions',json={'goal_id':goal['id'],'planned_minutes':60}).json()
        assert c.patch(f"/api/study-sessions/{session['id']}",json={'action':'complete','actual_minutes':45}).json()['status']=='completed'
        assert c.get(f"/api/goals/{goal['id']}").json()['actual_effort_hours']==0.75
        c.patch(f"/api/study-sessions/{session['id']}",json={'actual_minutes':30})
        assert c.get(f"/api/goals/{goal['id']}").json()['actual_effort_hours']==0.5
        c.patch(f"/api/study-sessions/{session['id']}",json={'action':'reopen'})
        assert c.get(f"/api/goals/{goal['id']}").json()['actual_effort_hours']==0

def test_feasibility_uses_complete_known_lecture_durations(tmp_path,monkeypatch):
    monkeypatch.setattr('app.main.DATA_DIR',tmp_path/'data'); monkeypatch.setattr('app.main.store',StorageService(tmp_path/'data'))
    from app.main import app
    today=datetime.now(timezone.utc).date()
    with TestClient(app) as c:
        goal=c.post('/api/goals',json=goal_payload(today,total=2,target_days=5)).json()
        resource=c.post('/api/learning-resources',json={'goal_id':goal['id'],'title':'Full course','resource_type':'online_course'}).json()
        c.post(f"/api/learning-resources/{resource['id']}/lessons/bulk",json={'lessons':[{'title':'Lecture 1','estimated_minutes':240},{'title':'Lecture 2','estimated_minutes':240}]})
        feasible=c.get(f"/api/goals/{goal['id']}/feasibility").json()
        assert feasible['duration_basis']=='complete lesson durations'
        assert feasible['remaining_effort_hours']==8
        assert feasible['status']=='at_risk'

def test_overdue_lecture_target_uses_next_selected_weekdays():
    today=date(2026,12,28)
    goal={'id':'overdue-goal','start_date':'2026-12-01','target_date':'2026-12-20','total_lectures':11,'completed_lectures':1,'daily_lecture_target':1,'preferred_study_days':[0,2,4],'daily_study_target_minutes':60}
    days=available_study_days(goal,today)
    assert days==6
    assert suggested_lecture_target(goal,today)==2
    result=feasibility(goal,[],{},today)
    assert result['status']=='overdue'
    assert result['remaining_study_days']==6
    assert result['suggested_daily_lecture_target']==2
