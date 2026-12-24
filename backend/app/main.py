from __future__ import annotations
import csv, io, json, os, shutil
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo
from fastapi import FastAPI, HTTPException, Query, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, JSONResponse
from .schemas.models import Task, TaskIn, CategoryIn, ReminderIn, GoalIn, MilestoneIn, ResourceIn, LessonIn, StudySessionIn, StudySessionUpdate, StudyPlanAcceptIn, ActivityCompletion, GoalProgressIn
from .storage.service import StorageService, StorageError
from .services.logic import urgency, countdown
from .services.learning import goal_view, resource_view, feasibility, recommendations, suggested_lecture_target, remaining_lesson_duration

DATA_DIR=Path(os.getenv('PRIORITYFLOW_DATA',Path(__file__).resolve().parents[2]/'data'))
store=StorageService(DATA_DIR)

def now(): return datetime.now(timezone.utc).isoformat()
def local_today():
    try: return datetime.now(ZoneInfo(store.read('settings').get('timezone','Asia/Kolkata'))).date()
    except Exception: return datetime.now(timezone.utc).date()
def task_or_404(tasks,tid):
    for i,t in enumerate(tasks):
        if t['id']==tid: return i,t
    raise HTTPException(404,'Task not found')
def check_dependencies(candidate, tasks, own_id=None):
    ids={t['id'] for t in tasks}
    if any(x not in ids or x==own_id for x in candidate.dependencies): raise HTTPException(422,'Dependencies must reference existing tasks and cannot reference this task')
    graph={t['id']:set(t.get('dependencies',[])) for t in tasks}
    if own_id: graph[own_id]=set(candidate.dependencies)
    def visit(n,path):
        if n in path: return True
        return any(visit(x,path|{n}) for x in graph.get(n,set()))
    if any(visit(n,set()) for n in graph): raise HTTPException(422,'Dependency cycle detected')

def notification(task_id,kind,message):
    hist=store.read('notification_history')
    key=f'{task_id}:{kind}:{local_today().isoformat()}'
    if any(x.get('dedupe_key')==key for x in hist): return
    hist.append({'id':str(uuid4()),'task_id':task_id,'kind':kind,'message':message,'created_at':now(),'read':False,'dedupe_key':key})
    store.write('notification_history',hist)

@asynccontextmanager
async def lifespan(app):
    # APScheduler runs reminders locally while backend process is active.
    try:
        from apscheduler.schedulers.background import BackgroundScheduler
        scheduler=BackgroundScheduler(timezone='UTC')
        def scan():
            ts=store.read('tasks'); current=datetime.now(timezone.utc); changed=False
            goals=store.read('goals'); goal_statuses={g['id']:g.get('status') for g in goals}; today=local_today()
            missed=[]
            for task in ts:
                if task.get('goal_activity') and task.get('status')=='pending' and task.get('goal_id') and goal_statuses.get(task['goal_id']) in ('active','not_started','in_progress') and date.fromisoformat(task['scheduled_date'])<today:
                    task['status']='missed'; task['updated_at']=now(); missed.append(task['id'])
            if missed:
                store.write('tasks',ts); hist=store.read('task_history'); hist.extend({'id':str(uuid4()),'task_id':tid,'action':'goal_activity_missed','at':now()} for tid in missed); store.write('task_history',hist)
            for goal in goals:
                if goal.get('status') in ('active','not_started','in_progress'): ensure_goal_activities(goal['id'])
            rs=store.read('reminders')
            for r in rs:
                task=next((x for x in ts if x['id']==r.get('task_id')),None)
                if not task or task.get('status') in ('completed','cancelled','missed'): continue
                if task.get('goal_id') and goal_statuses.get(task['goal_id']) in ('paused','completed','cancelled'): continue
                fire=r.get('snoozed_until') or r.get('fire_at')
                if fire:
                    try:
                        if datetime.fromisoformat(fire.replace('Z','+00:00'))<=current and not r.get('sent_at'):
                            notification(task['id'],'reminder',f"Reminder: {task['title']}"); r['sent_at']=now(); changed=True
                    except Exception: pass
            if changed: store.write('reminders',rs)
            for t in ts:
                c=countdown(t.get('due_at'))
                if c and c['overdue'] and t.get('status') not in ('completed','cancelled'): notification(t['id'],'overdue',f"Overdue: {t['title']}")
            for goal in goals:
                if goal.get('status') not in ('active','not_started','in_progress') or not goal.get('target_date'): continue
                days=(date.fromisoformat(goal['target_date'])-today).days
                if days<0: notification(goal['id'],'goal_overdue',f"Goal overdue: {goal['title']}")
                elif days<=3: notification(goal['id'],'goal_deadline',f"Goal deadline in {days} day{'s' if days!=1 else ''}: {goal['title']}")
        scheduler.add_job(scan,'interval',minutes=1,id='reminders',replace_existing=True); scheduler.start(); app.state.scheduler=scheduler
    except Exception: app.state.scheduler=None
    yield
    if app.state.scheduler: app.state.scheduler.shutdown(wait=False)

app=FastAPI(title='PriorityFlow API',version='1.0.0',lifespan=lifespan)
app.add_middleware(CORSMiddleware,allow_origins=['http://localhost:5173','http://127.0.0.1:5173'],allow_origin_regex=r'^https?://(?:localhost|127\.0\.0\.1):\d+$',allow_methods=['*'],allow_headers=['*'])

@app.exception_handler(StorageError)
async def storage_error(_,exc): return JSONResponse(status_code=500,content={'detail':str(exc)})

@app.get('/api/health')
def health(): return {'status':'ok','storage':'json','data_dir':str(DATA_DIR)}

@app.get('/api/tasks')
def list_tasks(q:str|None=None,status:str|None=None,priority:str|None=None,category_id:str|None=None,start:date|None=None,end:date|None=None,sort:str='date',limit:int=Query(500,ge=1,le=2000),offset:int=Query(0,ge=0)):
    ts=store.read('tasks'); goals={g['id']:g.get('status') for g in store.read('goals')}; categories={c['id']:c['name'] for c in store.read('categories')}
    if q:
        needle=q.casefold()
        ts=[t for t in ts if needle in ' '.join((t.get('title',''),t.get('description',''),categories.get(t.get('category_id'),''),t.get('priority',''),t.get('status',''))).casefold()]
    if status: ts=[t for t in ts if t['status']==status]
    if priority: ts=[t for t in ts if t['priority']==priority]
    if category_id: ts=[t for t in ts if t.get('category_id')==category_id]
    if start: ts=[t for t in ts if date.fromisoformat(t['scheduled_date'])>=start]
    if end: ts=[t for t in ts if date.fromisoformat(t['scheduled_date'])<=end]
    ts.sort(key=lambda t: ((t.get('due_at') or '9999') if sort=='deadline' else -urgency(t,ts) if sort=='urgency' else t['scheduled_date']))
    return {'items':[dict(t,goal_status=goals.get(t.get('goal_id')),category_name=categories.get(t.get('category_id'))) for t in ts[offset:offset+limit]],'total':len(ts)}

@app.post('/api/tasks',status_code=201)
def create_task(body:TaskIn):
    ts=store.read('tasks'); check_dependencies(body,ts)
    if body.category_id and not any(c['id']==body.category_id for c in store.read('categories')): raise HTTPException(422,'Category not found')
    if body.goal_id and not any(g['id']==body.goal_id for g in store.read('goals')): raise HTTPException(422,'Goal not found')
    t=Task(**body.model_dump(),created_at=datetime.now(timezone.utc),updated_at=datetime.now(timezone.utc)).model_dump(mode='json')
    ts.append(t)
    if t.get('goal_id'):
        goals=store.read('goals'); g=next(x for x in goals if x['id']==t['goal_id']); g.setdefault('linked_task_ids',[]).append(t['id']); g['updated_at']=now(); store.restore({'tasks':ts,'goals':goals})
    else: store.write('tasks',ts)
    store.append('task_history',{'id':str(uuid4()),'task_id':t['id'],'goal_id':t.get('goal_id'),'action':'created','at':now()})
    if t.get('due_at'):
        reminders=store.read('reminders'); defaults=store.read('settings').get('default_reminders',[10080,4320,1440,0]); due=datetime.fromisoformat(t['due_at'].replace('Z','+00:00'))
        for minutes in defaults:
            if not any(r['task_id']==t['id'] and r['minutes_before']==minutes for r in reminders):
                reminders.append({'id':str(uuid4()),'task_id':t['id'],'minutes_before':minutes,'fire_at':(due-timedelta(minutes=minutes)).isoformat(),'snoozed_until':None,'sent_at':None})
        store.write('reminders',reminders)
    return t

@app.get('/api/tasks/{tid}')
def get_task(tid): return task_or_404(store.read('tasks'),tid)[1]

@app.put('/api/tasks/{tid}')
def update_task(tid,body:TaskIn):
    ts=store.read('tasks'); i,old=task_or_404(ts,tid); check_dependencies(body,ts,tid)
    if body.category_id and not any(c['id']==body.category_id for c in store.read('categories')): raise HTTPException(422,'Category not found')
    if body.goal_id and not any(g['id']==body.goal_id for g in store.read('goals')): raise HTTPException(422,'Goal not found')
    if old.get('goal_activity') and old.get('planned_lectures') is not None and old['status']!='completed' and body.status=='completed': raise HTTPException(422,'Use the activity completion control to enter actual lectures completed')
    payload=body.model_dump()
    if 'actual_lectures' not in body.model_fields_set: payload['actual_lectures']=old.get('actual_lectures',0)
    t=Task(**payload,id=tid,created_at=old['created_at'],updated_at=datetime.now(timezone.utc),completed_at=old.get('completed_at')).model_dump(mode='json')
    if old.get('goal_activity') and t.get('goal_id')!=old.get('goal_id'): raise HTTPException(422,'Reopen a goal activity before changing its parent goal')
    if old.get('goal_activity') and t['scheduled_date']!=old.get('scheduled_date'):
        if any(x['id']!=tid and x.get('goal_id')==old.get('goal_id') and x.get('goal_activity') and x.get('goal_activity_date')==t['scheduled_date'] for x in ts): raise HTTPException(409,'This goal already has an activity on that date')
        t['goal_activity_date']=t['scheduled_date']
    if t['status']=='completed' and not t['completed_at']: t['completed_at']=now(); t['progress']=100
    if t['status']!='completed': t['completed_at']=None
    ts[i]=t; changes={'tasks':ts}; old_goal_id=old.get('goal_id'); new_goal_id=t.get('goal_id')
    if old_goal_id!=new_goal_id:
        goals=store.read('goals')
        for goal in goals:
            links=goal.get('linked_task_ids',[])
            if goal['id']==old_goal_id: goal['linked_task_ids']=[x for x in links if x!=tid]
            if goal['id']==new_goal_id and tid not in links: goal.setdefault('linked_task_ids',[]).append(tid)
        changes['goals']=goals
    if old.get('goal_activity') and old['status']=='completed' and t['status']=='completed' and old.get('actual_lectures',0)!=t.get('actual_lectures',0):
        goals=store.read('goals'); g=next((x for x in goals if x['id']==old_goal_id),None)
        if not g: raise HTTPException(409,'This activity no longer has a valid parent goal')
        delta=t.get('actual_lectures',0)-old.get('actual_lectures',0); revised=g.get('completed_lectures',0)+delta
        if revised<0 or (g.get('total_lectures') is not None and revised>g['total_lectures']): raise HTTPException(422,'Lecture correction exceeds the goal lecture range')
        g['completed_lectures']=revised; g['progress']=round(revised/g['total_lectures']*100) if g.get('total_lectures') else g.get('progress',0); g['updated_at']=now(); changes['goals']=goals
    if old.get('goal_activity') and old.get('scheduled_date')!=t.get('scheduled_date'):
        reminders=store.read('reminders'); settings=store.read('settings'); hour,minute=settings.get('study_reminder_time','09:00').split(':',1); fire_at=datetime.combine(date.fromisoformat(t['scheduled_date']),datetime.min.time().replace(hour=int(hour),minute=int(minute)),tzinfo=ZoneInfo(settings.get('timezone','Asia/Kolkata'))).astimezone(timezone.utc).isoformat()
        for reminder in reminders:
            if reminder.get('task_id')==tid and reminder.get('kind')=='goal_study' and not reminder.get('sent_at'): reminder.update(fire_at=fire_at,snoozed_until=None)
        changes['reminders']=reminders
    if len(changes)>1: store.restore(changes)
    else: store.write('tasks',ts)
    store.append('task_history',{'id':str(uuid4()),'task_id':tid,'action':'updated','at':now()}); return t

@app.delete('/api/tasks/{tid}',status_code=204)
def delete_task(tid):
    ts=store.read('tasks'); task_or_404(ts,tid)
    if any(tid in t.get('dependencies',[]) for t in ts): raise HTTPException(409,'Remove dependent task links first')
    changes={'tasks':[t for t in ts if t['id']!=tid],'reminders':[r for r in store.read('reminders') if r['task_id']!=tid]}
    goals=store.read('goals')
    if any(tid in g.get('linked_task_ids',[]) for g in goals): changes['goals']=[{**g,'linked_task_ids':[x for x in g.get('linked_task_ids',[]) if x!=tid]} for g in goals]
    store.restore(changes); return

@app.post('/api/tasks/{tid}/complete')
def complete(tid,body:ActivityCompletion|None=None):
    ts=store.read('tasks'); i,t=task_or_404(ts,tid)
    if t.get('goal_activity') and t.get('planned_lectures') is not None:
        if body is None: raise HTTPException(422,'Enter the number of lectures actually completed')
        actual=body.actual_lectures; goals=store.read('goals'); g=next((x for x in goals if x['id']==t.get('goal_id')),None)
        if not g: raise HTTPException(409,'This activity no longer has a valid parent goal')
        previous=int(t.get('actual_lectures',0)); proposed=int(g.get('completed_lectures',0))+actual-previous
        if proposed<0 or (g.get('total_lectures') is not None and proposed>g['total_lectures']): raise HTTPException(422,'Lecture count would put goal progress outside its valid range')
        t['actual_lectures']=actual; t.update(status='completed',progress=100,completed_at=now(),updated_at=now()); goals[goals.index(g)]['completed_lectures']=proposed; g['progress']=round(proposed/g['total_lectures']*100) if g.get('total_lectures') else g.get('progress',0); g['updated_at']=now()
        if g.get('total_lectures') and proposed==g['total_lectures']: g.update(status='completed',completed_at=now())
        history=store.read('task_history'); history.append({'id':str(uuid4()),'task_id':tid,'goal_id':g['id'],'action':'lecture_progress_corrected','previous_completed_lectures':previous,'new_completed_lectures':actual,'at':now()})
        changes={'tasks':ts,'goals':goals,'task_history':history}
        if g.get('status')=='completed':
            pending_ids={x['id'] for x in ts if x.get('goal_id')==g['id'] and x.get('status')!='completed'}
            changes['reminders']=[r for r in store.read('reminders') if r.get('task_id') not in pending_ids or r.get('sent_at')]
        store.restore(changes); ensure_goal_activities(g['id']); return t
    t.update(status='completed',progress=100,completed_at=now(),updated_at=now()); ts[i]=t; store.write('tasks',ts)
    rid=t.get('recurrence_rule_id')
    if rid:
        rules=store.read('recurrence_rules'); rule=next((r for r in rules if r['id']==rid),None)
        if rule:
            next_day=next_occurrence(date.fromisoformat(t['scheduled_date']),rule)
            if next_day and (not rule.get('until') or next_day<=date.fromisoformat(rule['until'])) and next_day.isoformat() not in rule.get('exceptions',[]):
                if not any(x.get('recurrence_rule_id')==rid and x['scheduled_date']==next_day.isoformat() for x in ts):
                    clone={**t,'id':str(uuid4()),'title':rule.get('title',t['title']),'scheduled_date':next_day.isoformat(),'status':'pending','progress':0,'completed_at':None,'created_at':now(),'updated_at':now()}
                    if t.get('due_at'):
                        old=date.fromisoformat(t['scheduled_date']); due=datetime.fromisoformat(t['due_at'].replace('Z','+00:00')); clone['due_at']=(due+timedelta(days=(next_day-old).days)).isoformat()
                    ts.append(clone); store.write('tasks',ts); rule['last_generated']=next_day.isoformat(); store.write('recurrence_rules',rules)
    return t

def next_occurrence(previous:date,rule:dict):
    from calendar import monthrange
    freq=rule.get('frequency','weekly').lower(); interval=max(1,min(365,int(rule.get('interval',1))))
    if freq=='daily': return previous+timedelta(days=interval)
    if freq=='weekly': return previous+timedelta(days=7*interval)
    if freq=='monthly':
        month=previous.month-1+interval; year=previous.year+month//12; month=month%12+1
        return date(year,month,min(previous.day,monthrange(year,month)[1]))
    return None

@app.get('/api/recurrence')
def recurrence_rules(): return store.read('recurrence_rules')
@app.post('/api/tasks/{tid}/recurrence',status_code=201)
def set_recurrence(tid,body:dict):
    ts=store.read('tasks'); i,t=task_or_404(ts,tid); frequency=body.get('frequency','weekly')
    if frequency not in ('daily','weekly','monthly'): raise HTTPException(422,'Frequency must be daily, weekly, or monthly')
    rid=t.get('recurrence_rule_id') or str(uuid4()); rules=store.read('recurrence_rules'); rule={'id':rid,'frequency':frequency,'interval':max(1,min(365,int(body.get('interval',1)))),'until':body.get('until'),'exceptions':body.get('exceptions',[]),'title':body.get('title',t['title'])}
    if not any(r['id']==rid for r in rules): rules.append(rule)
    else: rules=[rule if r['id']==rid else r for r in rules]
    t['recurrence_rule_id']=rid; t['updated_at']=now(); ts[i]=t
    # persist rule first, then task reference: a failed task write leaves only a harmless rule.
    store.write('recurrence_rules',rules); store.write('tasks',ts); return rule
@app.delete('/api/tasks/{tid}/recurrence')
def remove_recurrence(tid):
    ts=store.read('tasks'); i,t=task_or_404(ts,tid); rid=t.get('recurrence_rule_id')
    t['recurrence_rule_id']=None; ts[i]=t; store.write('tasks',ts)
    if rid and not any(x.get('recurrence_rule_id')==rid for x in ts): store.write('recurrence_rules',[r for r in store.read('recurrence_rules') if r['id']!=rid])
    return {'removed':True}
@app.post('/api/tasks/{tid}/reopen')
def reopen(tid):
    ts=store.read('tasks'); i,t=task_or_404(ts,tid); changes={'tasks':ts}; delta=0
    if t.get('goal_activity') and t.get('actual_lectures',0):
        goals=store.read('goals'); g=next((x for x in goals if x['id']==t.get('goal_id')),None)
        if g: delta=t['actual_lectures']; g['completed_lectures']=max(0,g.get('completed_lectures',0)-delta); g['progress']=round(g['completed_lectures']/g['total_lectures']*100) if g.get('total_lectures') else g.get('progress',0); g['status']='active' if g.get('status')=='completed' else g.get('status'); g['completed_at']=None if g.get('status')=='active' else g.get('completed_at'); g['updated_at']=now(); changes['goals']=goals
        t['actual_lectures']=0
    t.update(status='pending',progress=0 if t.get('goal_activity') else min(t.get('progress',0),99),completed_at=None,updated_at=now()); ts[i]=t
    if len(changes)>1: store.restore(changes)
    else: store.write('tasks',ts)
    store.append('task_history',{'id':str(uuid4()),'task_id':tid,'action':'reopened','lectures_removed':delta,'at':now()});
    if t.get('goal_id'): ensure_goal_activities(t['goal_id'])
    return t
@app.post('/api/tasks/{tid}/duplicate',status_code=201)
def duplicate(tid):
    _,t=task_or_404(store.read('tasks'),tid); d=Task(**{k:v for k,v in t.items() if k not in ('id','created_at','updated_at','completed_at')},created_at=datetime.now(timezone.utc),updated_at=datetime.now(timezone.utc),completed_at=None,status='pending',progress=0).model_dump(mode='json'); store.append('tasks',d); return d
@app.post('/api/tasks/{tid}/reschedule')
def reschedule(tid,scheduled_date:date):
    ts=store.read('tasks'); i,t=task_or_404(ts,tid)
    if t.get('goal_activity') and any(x['id']!=tid and x.get('goal_id')==t.get('goal_id') and x.get('goal_activity') and x.get('goal_activity_date')==scheduled_date.isoformat() for x in ts): raise HTTPException(409,'This goal already has an activity on that date')
    old_day=t.get('scheduled_date'); t.update(scheduled_date=scheduled_date.isoformat(),updated_at=now())
    if t.get('goal_activity'): t['goal_activity_date']=scheduled_date.isoformat()
    ts[i]=t; reminders=store.read('reminders')
    if t.get('goal_activity'):
        settings=store.read('settings'); h,m=(settings.get('study_reminder_time','09:00').split(':',1)); local_time=datetime.combine(scheduled_date,datetime.min.time().replace(hour=int(h),minute=int(m)),tzinfo=ZoneInfo(settings.get('timezone','Asia/Kolkata'))); fire_at=local_time.astimezone(timezone.utc).isoformat()
        for reminder in reminders:
            if reminder.get('task_id')==tid and reminder.get('kind')=='goal_study' and not reminder.get('sent_at'): reminder.update(fire_at=fire_at,snoozed_until=None)
    store.restore({'tasks':ts,'reminders':reminders}); return t

@app.get('/api/calendar')
def calendar(start:date,end:date,kind:str='all',include_paused:bool=False):
    if kind not in ('all','tasks','goal_activities','milestones','completed','overdue'): raise HTTPException(422,'Unknown calendar filter')
    tasks=store.read('tasks'); goals={g['id']:g for g in store.read('goals')}; out=[]
    for t in tasks:
        day=date.fromisoformat(t['scheduled_date']); parent=goals.get(t.get('goal_id'))
        if day<start or day>end: continue
        if parent and parent.get('status') in ('paused','cancelled','completed') and t.get('status')!='completed' and not include_paused: continue
        is_overdue=bool(t.get('due_at') and countdown(t['due_at'])['overdue'] and t.get('status') not in ('completed','cancelled'))
        item={**t,'kind':'goal_activity' if t.get('goal_activity') else 'task','urgency':urgency(t,tasks),'countdown':countdown(t.get('due_at')),'overdue':is_overdue}
        if kind=='goal_activities' and not t.get('goal_activity'): continue
        if kind=='completed' and t.get('status')!='completed': continue
        if kind=='overdue' and not is_overdue: continue
        if kind=='tasks' and t.get('goal_activity'): continue
        if kind=='milestones': continue
        out.append(item)
    if kind in ('all','tasks','overdue'):
        for task in tasks:
            if not task.get('due_at') or task.get('status') in ('completed','cancelled') or (kind=='tasks' and task.get('goal_activity')): continue
            parent=goals.get(task.get('goal_id'))
            if parent and parent.get('status') in ('paused','cancelled','completed') and not include_paused: continue
            try: due_day=datetime.fromisoformat(task['due_at'].replace('Z','+00:00')).date()
            except Exception: continue
            if due_day==date.fromisoformat(task['scheduled_date']) or not start<=due_day<=end: continue
            overdue=countdown(task['due_at'])['overdue']
            if kind=='overdue' and not overdue: continue
            out.append({**task,'kind':'task_deadline','title':f"Deadline: {task['title']}",'event_date':due_day.isoformat(),'overdue':overdue})
    if kind in ('all','milestones'):
        for m in store.read('milestones'):
            parent=goals.get(m.get('goal_id')); target=m.get('target_date')
            if not target or not start<=date.fromisoformat(target)<=end or not parent: continue
            if parent.get('status') in ('paused','cancelled','completed') and not include_paused: continue
            out.append({**m,'kind':'milestone','title':m['title'],'scheduled_date':target,'goal_title':parent['title']})
    if kind=='all':
        for g in goals.values():
            target=g.get('target_date')
            if not target or not start<=date.fromisoformat(target)<=end or g.get('status') in ('paused','cancelled'): continue
            out.append({'id':f"goal-deadline-{g['id']}",'kind':'goal_deadline','goal_id':g['id'],'title':f"Goal deadline: {g['title']}",'scheduled_date':target,'priority':g.get('priority','medium'),'status':g.get('status')})
    return out

@app.get('/api/categories')
def categories(): return store.read('categories')
@app.post('/api/categories',status_code=201)
def add_category(body:CategoryIn):
    cs=store.read('categories')
    if any(c['name'].lower()==body.name.lower() for c in cs): raise HTTPException(409,'Category already exists')
    c={'id':str(uuid4()),**body.model_dump()}; cs.append(c); store.write('categories',cs); return c
@app.delete('/api/categories/{cid}')
def del_category(cid):
    ts=store.read('tasks');
    if any(t.get('category_id')==cid for t in ts): raise HTTPException(409,'Category is in use')
    cs=store.read('categories'); newer=[c for c in cs if c['id']!=cid]
    if len(newer)==len(cs): raise HTTPException(404,'Category not found')
    store.write('categories',newer); return {'deleted':True}

@app.get('/api/reminders')
def reminders(): return store.read('reminders')
@app.post('/api/reminders',status_code=201)
def add_reminder(body:ReminderIn):
    task_or_404(store.read('tasks'),body.task_id); rs=store.read('reminders')
    if body.fire_at is None:
        t=task_or_404(store.read('tasks'),body.task_id)[1]
        if not t.get('due_at'): raise HTTPException(422,'Task needs a deadline for relative reminder')
        body.fire_at=datetime.fromisoformat(t['due_at'].replace('Z','+00:00'))-timedelta(minutes=body.minutes_before)
    r={'id':str(uuid4()),**body.model_dump(mode='json'),'sent_at':None}; rs.append(r); store.write('reminders',rs); return r
@app.get('/api/notifications')
def notifications(): return store.read('notification_history')
@app.post('/api/notifications/{nid}/read')
def read_notification(nid):
    ns=store.read('notification_history'); n=next((x for x in ns if x['id']==nid),None)
    if not n: raise HTTPException(404,'Notification not found')
    n['read']=True; store.write('notification_history',ns); return n
@app.post('/api/notifications/{nid}/snooze')
def snooze(nid,minutes:int=Query(30,ge=1,le=10080)):
    ns=store.read('notification_history'); n=next((x for x in ns if x['id']==nid),None)
    if not n: raise HTTPException(404,'Notification not found')
    rs=store.read('reminders')
    for r in rs:
        if r['task_id']==n['task_id']: r['snoozed_until']=(datetime.now(timezone.utc)+timedelta(minutes=minutes)).isoformat(); r['sent_at']=None
    store.restore({'reminders':rs,'notification_history':ns}); n['read']=True; store.write('notification_history',ns); return {'snoozed':True}

@app.get('/api/dashboard')
def dashboard():
    goals=store.read('goals'); goal_status={g['id']:g.get('status') for g in goals}; all_tasks=store.read('tasks')
    ts=[t for t in all_tasks if not t.get('goal_id') or goal_status.get(t['goal_id']) not in ('paused','completed','cancelled') or t.get('status')=='completed']
    today_date=local_today(); today=today_date.isoformat(); today_ts=[t for t in ts if t['scheduled_date']==today and t['status']!='cancelled']; incomplete=[t for t in ts if t['status'] not in ('completed','cancelled')]
    overdue=[t for t in incomplete if (t.get('due_at') and countdown(t['due_at'])['overdue']) or (t.get('status')=='missed' and t.get('goal_activity_date') and t['goal_activity_date']<today)]
    week=today_date-timedelta(days=today_date.weekday()); week_tasks=[t for t in ts if week.isoformat()<=t['scheduled_date']<=today]
    done=sum(t['status']=='completed' for t in week_tasks)
    counts={p:sum(t['priority']==p for t in ts) for p in ('critical','high','medium','low')}
    daily=[]
    for n in range(7):
        d=week+timedelta(days=n); arr=[t for t in ts if t['scheduled_date']==d.isoformat()]
        daily.append({'date':d.isoformat(),'completed':sum(t['status']=='completed' for t in arr),'tasks':len(arr),'minutes':sum(t.get('estimated_minutes',0) for t in arr)})
    upcoming=sorted([t for t in incomplete if t.get('due_at') and not countdown(t['due_at'])['overdue']],key=lambda t:t['due_at'])[:8]
    completed=sum(t['status']=='completed' for t in ts)
    completed_today=sum(bool(t.get('completed_at') and t['completed_at'][:10]==today) for t in ts)
    return {'total_tasks':len(all_tasks),'today_total':len(today_ts),'today_completed':sum(t['status']=='completed' for t in today_ts),'completed_today':completed_today,'completed':completed,'pending':sum(t['status']=='pending' for t in ts),'critical':sum(t['priority']=='critical' and t['status'] not in ('completed','cancelled') for t in ts),'overdue':len(overdue),'upcoming':len(upcoming),'active_goals':sum(g.get('status') in ('active','not_started','in_progress') for g in goals),'weekly_completion':round(done/len(week_tasks)*100) if week_tasks else 0,'top_today':sorted([t for t in today_ts if t['status']!='completed'],key=lambda t:-urgency(t,ts))[:3],'upcoming_tasks':upcoming,'priority_distribution':counts,'weekly':daily}

@app.get('/api/analytics')
def analytics(start:date|None=None,end:date|None=None):
    ts=store.read('tasks'); ts=[t for t in ts if (not start or date.fromisoformat(t['scheduled_date'])>=start) and (not end or date.fromisoformat(t['scheduled_date'])<=end)]
    cats=store.read('categories'); total=len(ts); done=sum(t['status']=='completed' for t in ts)
    return {'total':total,'completed':done,'completion_rate':round(done/total*100) if total else 0,'priority_distribution':{p:sum(t['priority']==p for t in ts) for p in ('critical','high','medium','low')},'categories':[{'name':c['name'],'count':sum(t.get('category_id')==c['id'] for t in ts)} for c in cats],'estimated_minutes':sum(t.get('estimated_minutes',0) for t in ts),'actual_minutes':sum(t.get('actual_minutes',0) for t in ts),'overdue':sum(bool(t['status'] not in ('completed','cancelled') and t.get('due_at') and countdown(t['due_at'])['overdue']) for t in ts),'focus_minutes':sum(s.get('duration_minutes',0) for s in store.read('focus_sessions'))}

@app.get('/api/settings')
def settings(): return store.read('settings')
@app.put('/api/settings')
def update_settings(body:dict):
    s=store.read('settings'); s.update(body); store.write('settings',s); return s
@app.get('/api/focus')
def focus_sessions(): return store.read('focus_sessions')
@app.post('/api/focus',status_code=201)
def focus(body:dict):
    if body.get('task_id'): task_or_404(store.read('tasks'),body['task_id'])
    s={'id':str(uuid4()),'started_at':now(),'status':'running','elapsed_seconds':0,'task_id':body.get('task_id'),'pomodoro_minutes':max(1,min(240,int(body.get('pomodoro_minutes',25))))}; store.append('focus_sessions',s); return s
@app.patch('/api/focus/{sid}')
def focus_action(sid,body:dict):
    sessions=store.read('focus_sessions'); s=next((x for x in sessions if x['id']==sid),None)
    if not s: raise HTTPException(404,'Focus session not found')
    action=body.get('action'); current=datetime.now(timezone.utc)
    if action=='pause' and s['status']=='running':
        s['elapsed_seconds']+=max(0,int((current-datetime.fromisoformat(s['started_at'])).total_seconds())); s['status']='paused'
    elif action=='resume' and s['status']=='paused': s['started_at']=current.isoformat(); s['status']='running'
    elif action=='stop' and s['status'] in ('running','paused'):
        if s['status']=='running': s['elapsed_seconds']+=max(0,int((current-datetime.fromisoformat(s['started_at'])).total_seconds()))
        s['status']='completed'; s['duration_minutes']=round(s['elapsed_seconds']/60)
        if s.get('task_id'):
            ts=store.read('tasks'); i,t=task_or_404(ts,s['task_id']); t['actual_minutes']=t.get('actual_minutes',0)+s['duration_minutes']; t['updated_at']=now(); ts[i]=t; store.write('tasks',ts)
    else: raise HTTPException(409,'Invalid focus session action for current state')
    store.write('focus_sessions',sessions); return s
@app.post('/api/tasks/{tid}/subtasks')
def add_subtask(tid,body:dict):
    ts=store.read('tasks'); i,t=task_or_404(ts,tid); st={'id':str(uuid4()),'title':body.get('title','').strip(),'completed':False}
    if not st['title']: raise HTTPException(422,'Subtask title required')
    t.setdefault('subtasks',[]).append(st); t['updated_at']=now(); ts[i]=t; store.write('tasks',ts); return st
@app.patch('/api/tasks/{tid}/subtasks/{sid}')
def update_subtask(tid,sid,body:dict):
    ts=store.read('tasks'); i,t=task_or_404(ts,tid); st=next((x for x in t.get('subtasks',[]) if x['id']==sid),None)
    if not st: raise HTTPException(404,'Subtask not found')
    st.update({k:v for k,v in body.items() if k in ('title','completed')}); subs=t.get('subtasks',[]); t['progress']=round(sum(x['completed'] for x in subs)/len(subs)*100) if subs else t.get('progress',0); t['updated_at']=now(); ts[i]=t; store.write('tasks',ts); return st
@app.delete('/api/tasks/{tid}/subtasks/{sid}')
def delete_subtask(tid,sid):
    ts=store.read('tasks'); i,t=task_or_404(ts,tid); t['subtasks']=[s for s in t.get('subtasks',[]) if s['id']!=sid]; ts[i]=t; store.write('tasks',ts); return {'deleted':True}

@app.get('/api/export/json')
def export_json(): return store.snapshot()
@app.get('/api/export/csv')
def export_csv():
    out=io.StringIO(); ts=store.read('tasks'); fields=['id','title','description','scheduled_date','due_at','priority','status','progress','estimated_minutes','actual_minutes','category_id']; w=csv.DictWriter(out,fieldnames=fields); w.writeheader(); w.writerows([{k:t.get(k) for k in fields} for t in ts]); return StreamingResponse(iter([out.getvalue()]),media_type='text/csv',headers={'Content-Disposition':'attachment; filename="priorityflow-tasks.csv"'})
@app.post('/api/import/json')
async def import_json(file:UploadFile=File(...)):
    try: data=json.loads((await file.read()).decode())
    except Exception: raise HTTPException(400,'Invalid JSON file')
    if isinstance(data,list): data={'tasks':data}
    if not isinstance(data,dict) or not isinstance(data.get('tasks',[]),list): raise HTTPException(422,'Expected an object containing a tasks array')
    existing=store.read('tasks'); ids={t['id'] for t in existing}; added=[]
    for row in data['tasks']:
        try: t=Task(**row).model_dump(mode='json')
        except Exception as e: raise HTTPException(422,f'Invalid task: {e}')
        if t['id'] not in ids: added.append(t); ids.add(t['id'])
    store.write('tasks',existing+added); return {'imported':len(added),'skipped':len(data['tasks'])-len(added)}
@app.post('/api/import/csv')
async def import_csv(file:UploadFile=File(...)):
    try: rows=list(csv.DictReader(io.StringIO((await file.read()).decode('utf-8-sig'))))
    except Exception: raise HTTPException(400,'Invalid CSV file')
    existing=store.read('tasks'); ids={t['id'] for t in existing}; added=[]
    for row in rows:
        row={k:v for k,v in row.items() if v not in (None,'')}
        try:
            for field in ('progress','estimated_minutes','actual_minutes'):
                if field in row: row[field]=int(row[field])
            t=Task(**row).model_dump(mode='json')
        except Exception as e: raise HTTPException(422,f'Invalid CSV task row: {e}')
        if t['id'] not in ids: added.append(t); ids.add(t['id'])
    store.write('tasks',existing+added); return {'imported':len(added),'skipped':len(rows)-len(added)}
@app.post('/api/backups')
def backup():
    dest=DATA_DIR/'backups'/f"full-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.json"; dest.write_text(json.dumps(store.snapshot(),indent=2),encoding='utf-8'); return {'file':dest.name}
@app.get('/api/backups')
def list_backups(): return sorted(p.name for p in (DATA_DIR/'backups').glob('full-*.json'))
@app.post('/api/backups/restore/{name}')
def restore(name:str):
    if Path(name).name!=name: raise HTTPException(400,'Invalid backup name')
    p=DATA_DIR/'backups'/name
    if not p.exists(): raise HTTPException(404,'Backup not found')
    try: data=json.loads(p.read_text(encoding='utf-8')); store.restore(data)
    except Exception as e: raise HTTPException(422,f'Invalid backup: {e}')
    return {'restored':True}

@app.post('/api/attachments',status_code=201)
async def attachment(file:UploadFile=File(...)):
    suffix=Path(file.filename or '').suffix[:12]; name=f'{uuid4()}{suffix}'; dest=DATA_DIR/'attachments'/name; dest.write_bytes(await file.read()); return {'id':name,'name':file.filename}
@app.get('/api/attachments/{name}')
def get_attachment(name):
    p=DATA_DIR/'attachments'/Path(name).name
    if not p.exists(): raise HTTPException(404,'Attachment not found')
    return StreamingResponse(p.open('rb'),media_type='application/octet-stream',headers={'Content-Disposition':f'attachment; filename="{p.name}"'})

# Goal and learning extensions use the same JSON StorageService as existing tasks.
def goal_or_404(gid):
    goals=store.read('goals')
    for i,g in enumerate(goals):
        if g['id']==gid: return goals,i,g
    raise HTTPException(404,'Goal not found')
def resource_or_404(rid):
    resources=store.read('learning_resources')
    for i,r in enumerate(resources):
        if r['id']==rid: return resources,i,r
    raise HTTPException(404,'Learning resource not found')
def learning_context(): return {'resources':store.read('learning_resources'),'lessons':store.read('lessons')}
def goal_full(g):
    view=goal_view(g,learning_context(),store.read('milestones'),store.read('study_sessions'),local_today())
    target=g.get('target_date')
    view['overdue']=bool(target and date.fromisoformat(target)<local_today() and g.get('status') in ('active','not_started','in_progress'))
    return view

def ensure_goal_activities(gid,horizon=14):
    goals,i,g=goal_or_404(gid)
    if g.get('status') not in ('active','not_started','in_progress') or (g.get('total_lectures') and g.get('completed_lectures',0)>=g['total_lectures']): return []
    tasks=store.read('tasks'); reminders=store.read('reminders'); settings=store.read('settings'); reminder_changed=False; today=local_today(); start_date=date.fromisoformat(g['start_date']) if g.get('start_date') else today; preferred=set(g.get('preferred_study_days') or [0,1,2,3,4])
    target=suggested_lecture_target(g,today) if g.get('total_lectures') else None
    if g.get('total_lectures') and target is None: return []
    created=[]; changed=False
    def add_study_reminder(task,day):
        nonlocal reminder_changed
        if task.get('status')!='pending' or any(r.get('task_id')==task['id'] and r.get('kind')=='goal_study' for r in reminders): return
        try:
            hour,minute=(settings.get('study_reminder_time','09:00').split(':',1)); local_time=datetime.combine(day,datetime.min.time().replace(hour=int(hour),minute=int(minute)),tzinfo=ZoneInfo(settings.get('timezone','Asia/Kolkata'))); fire_at=local_time.astimezone(timezone.utc).isoformat()
        except Exception:
            local_time=datetime.combine(day,datetime.min.time().replace(hour=9),tzinfo=ZoneInfo('Asia/Kolkata')); fire_at=local_time.astimezone(timezone.utc).isoformat()
        reminders.append({'id':str(uuid4()),'task_id':task['id'],'minutes_before':0,'fire_at':fire_at,'snoozed_until':None,'sent_at':None,'kind':'goal_study'}); reminder_changed=True
    for offset in range(max(1,min(int(horizon),30))):
        day=today+timedelta(days=offset)
        if day<start_date or day.weekday() not in preferred: continue
        planned=max(int(target or g.get('daily_lecture_target') or 1),1) if g.get('total_lectures') else None
        title=f"Complete {planned} lectures: {g['title']}" if planned else f"Study: {g['title']}"
        existing=next((t for t in tasks if t.get('goal_id')==gid and t.get('goal_activity') and t.get('goal_activity_date')==day.isoformat()),None)
        if existing:
            if existing.get('status')=='cancelled' and existing.get('schedule_cancelled'):
                existing.update(status='pending',schedule_cancelled=False,updated_at=now()); changed=True
            if existing.get('status')=='pending' and (existing.get('planned_lectures')!=planned or existing.get('title')!=title):
                existing['planned_lectures']=planned; existing['title']=title; existing['updated_at']=now(); changed=True
            add_study_reminder(existing,day)
            continue
        t=Task(title=title,description='Goal-oriented daily study activity',scheduled_date=day,priority=g.get('priority','medium'),estimated_minutes=max(1,g.get('daily_study_target_minutes',60)),goal_id=gid,goal_activity=True,goal_activity_date=day,planned_lectures=planned,actual_lectures=0).model_dump(mode='json')
        tasks.append(t); created.append(t); g.setdefault('linked_task_ids',[]).append(t['id']); add_study_reminder(t,day)
    if created or changed or reminder_changed:
        g['updated_at']=now(); goals[i]=g
        store.restore({'tasks':tasks,'goals':goals,'reminders':reminders})
        if created:
            histories=store.read('task_history'); histories.extend({'id':str(uuid4()),'task_id':t['id'],'action':'goal_activity_created','goal_id':gid,'at':now()} for t in created); store.write('task_history',histories)
    return created

@app.get('/api/goals')
def list_goals(status:str|None=None):
    goals=store.read('goals'); return [goal_full(g) for g in goals if not status or g.get('status')==status]
@app.post('/api/goals',status_code=201)
def create_goal(body:GoalIn):
    if 'start_date' not in body.model_fields_set or 'target_date' not in body.model_fields_set or body.target_date is None: raise HTTPException(422,'Start date and target completion date are required')
    tasks=store.read('tasks'); missing=[x for x in body.linked_task_ids if not any(t['id']==x for t in tasks)]
    if missing: raise HTTPException(422,'Linked tasks must already exist')
    values=body.model_dump(mode='json')
    if values.get('total_lectures') and values.get('completed_lectures',0)>=values['total_lectures']: values.update(status='completed',progress=100)
    g={'id':str(uuid4()),**values,'created_at':now(),'updated_at':now(),'completed_at':now() if values['status']=='completed' else None}
    store.append('goals',g); ensure_goal_activities(g['id']); return goal_full(goal_or_404(g['id'])[2])
@app.get('/api/goals/{gid}')
def get_goal(gid): return goal_full(goal_or_404(gid)[2])
@app.put('/api/goals/{gid}')
def update_goal(gid,body:GoalIn):
    goals,i,old=goal_or_404(gid); tasks=store.read('tasks')
    if any(x not in {t['id'] for t in tasks} for x in body.linked_task_ids): raise HTTPException(422,'Linked tasks must already exist')
    g={'id':gid,**body.model_dump(mode='json'),'created_at':old['created_at'],'updated_at':now(),'completed_at':(old.get('completed_at') or now()) if body.status=='completed' else None}; goals[i]=g
    changes={'goals':goals}
    if body.status in ('paused','completed','cancelled'):
        ids={t['id'] for t in store.read('tasks') if t.get('goal_id')==gid and t.get('status')!='completed'}
        changes['reminders']=[r for r in store.read('reminders') if r.get('task_id') not in ids or r.get('sent_at')]
    if body.status in ('active','not_started','in_progress'):
        preferred=set(body.preferred_study_days or [0,1,2,3,4]); start_day=body.start_date; today=local_today(); removed=[]
        for task in tasks:
            if task.get('goal_id')!=gid or not task.get('goal_activity') or task.get('status')!='pending': continue
            activity_day=date.fromisoformat(task['scheduled_date'])
            if activity_day>=today and (activity_day<start_day or activity_day.weekday() not in preferred):
                task.update(status='cancelled',schedule_cancelled=True,updated_at=now()); removed.append(task['id'])
        if removed:
            changes['tasks']=tasks; changes['reminders']=[r for r in store.read('reminders') if r.get('task_id') not in set(removed) or r.get('sent_at')]
            history=store.read('task_history'); history.extend({'id':str(uuid4()),'task_id':tid,'goal_id':gid,'action':'goal_activity_schedule_changed','at':now()} for tid in removed); changes['task_history']=history
    store.restore(changes)
    if g['status'] in ('active','not_started','in_progress'): ensure_goal_activities(gid)
    return goal_full(goal_or_404(gid)[2])
@app.delete('/api/goals/{gid}',status_code=204)
def delete_goal(gid):
    goals,i,g=goal_or_404(gid); resources=[r for r in store.read('learning_resources') if r.get('goal_id')==gid]; resource_ids={r['id'] for r in resources}
    tasks=store.read('tasks')
    for task in tasks:
        if task.get('goal_id')==gid:
            task.update(goal_id=None,goal_activity=False,goal_activity_date=None,planned_lectures=None,updated_at=now())
    store.restore({'tasks':tasks,'goals':[x for x in goals if x['id']!=gid],'milestones':[m for m in store.read('milestones') if m.get('goal_id')!=gid],'learning_resources':[r for r in store.read('learning_resources') if r.get('goal_id')!=gid],'lessons':[l for l in store.read('lessons') if l.get('resource_id') not in resource_ids],'study_sessions':[s for s in store.read('study_sessions') if s.get('goal_id')!=gid]}); return
@app.get('/api/goals/{gid}/feasibility')
def goal_feasibility(gid):
    goal=goal_or_404(gid)[2]; duration=remaining_lesson_duration(goal,store.read('learning_resources'),store.read('lessons'))
    return feasibility(goal,store.read('tasks'),store.read('settings'),local_today(),duration)
@app.post('/api/goals/{gid}/progress')
def update_goal_progress(gid,body:GoalProgressIn):
    goals,i,g=goal_or_404(gid); total=g.get('total_lectures')
    if total is not None:
        if body.completed_lectures is None: raise HTTPException(422,'Lecture goals require completed_lectures')
        completed=body.completed_lectures
        if completed>total: raise HTTPException(422,'Completed lectures must be between zero and total lectures')
        previous=g.get('completed_lectures',0); g['completed_lectures']=completed; g['progress']=round(completed/total*100)
        hist_entry={'action':'goal_progress_corrected','previous_completed_lectures':previous,'new_completed_lectures':completed}
        if completed==total: g.update(status='completed',completed_at=now())
        elif g.get('status')=='completed': g.update(status='active',completed_at=None)
    else:
        if body.progress is None: raise HTTPException(422,'Non-lecture goals require progress')
        previous=g.get('progress',0); g['progress']=body.progress
        hist_entry={'action':'goal_progress_corrected','previous_progress':previous,'new_progress':body.progress}
        if body.progress==100: g.update(status='completed',completed_at=now())
        elif g.get('status')=='completed': g.update(status='active',completed_at=None)
    g['updated_at']=now(); goals[i]=g; hist=store.read('task_history'); hist.append({'id':str(uuid4()),'goal_id':gid,**hist_entry,'at':now()}); changes={'goals':goals,'task_history':hist}
    if g.get('status')=='completed':
        pending_ids={t['id'] for t in store.read('tasks') if t.get('goal_id')==gid and t.get('status')!='completed'}
        changes['reminders']=[r for r in store.read('reminders') if r.get('task_id') not in pending_ids or r.get('sent_at')]
    store.restore(changes)
    if g.get('status') in ('active','not_started','in_progress'): ensure_goal_activities(gid)
    return goal_full(goal_or_404(gid)[2])
@app.post('/api/goals/{gid}/activities/generate')
def generate_goal_activities(gid,horizon:int=Query(14,ge=1,le=30)):
    return {'created':len(ensure_goal_activities(gid,horizon)),'activities':[t for t in store.read('tasks') if t.get('goal_id')==gid and t.get('goal_activity')]}

@app.get('/api/milestones')
def list_milestones(goal_id:str|None=None): return [m for m in store.read('milestones') if not goal_id or m.get('goal_id')==goal_id]
@app.get('/api/study-plans')
def list_study_plans(goal_id:str|None=None): return [p for p in store.read('study_plans') if not goal_id or p.get('goal_id')==goal_id]
@app.post('/api/milestones',status_code=201)
def create_milestone(body:MilestoneIn):
    goal_or_404(body.goal_id); m={'id':str(uuid4()),**body.model_dump(mode='json'),'created_at':now(),'updated_at':now()}; store.append('milestones',m); return m
@app.put('/api/milestones/{mid}')
def update_milestone(mid,body:MilestoneIn):
    goal_or_404(body.goal_id); ms=store.read('milestones'); i=next((i for i,m in enumerate(ms) if m['id']==mid),None)
    if i is None: raise HTTPException(404,'Milestone not found')
    ms[i]={**body.model_dump(mode='json'),'id':mid,'created_at':ms[i].get('created_at',now()),'updated_at':now()}; store.write('milestones',ms); return ms[i]
@app.post('/api/milestones/{mid}/complete')
def complete_milestone(mid):
    ms=store.read('milestones'); m=next((x for x in ms if x['id']==mid),None)
    if not m: raise HTTPException(404,'Milestone not found')
    m['completed']=True; m['updated_at']=now(); store.write('milestones',ms); return m
@app.delete('/api/milestones/{mid}')
def delete_milestone(mid):
    ms=store.read('milestones'); changed=[m for m in ms if m['id']!=mid]
    if len(changed)==len(ms): raise HTTPException(404,'Milestone not found')
    store.write('milestones',changed); return {'deleted':True}

@app.get('/api/learning-resources')
def list_resources(goal_id:str|None=None):
    lessons=store.read('lessons'); return [resource_view(r,lessons) for r in store.read('learning_resources') if not goal_id or r.get('goal_id')==goal_id]
@app.post('/api/learning-resources',status_code=201)
def create_resource(body:ResourceIn):
    goal_or_404(body.goal_id); r={'id':str(uuid4()),**body.model_dump(mode='json'),'created_at':now(),'updated_at':now()}; store.append('learning_resources',r); return resource_view(r,store.read('lessons'))
@app.put('/api/learning-resources/{rid}')
def update_resource(rid,body:ResourceIn):
    goal_or_404(body.goal_id); rs,i,old=resource_or_404(rid); r={'id':rid,**body.model_dump(mode='json'),'created_at':old.get('created_at',now()),'updated_at':now()}; rs[i]=r; store.write('learning_resources',rs); return resource_view(r,store.read('lessons'))
@app.delete('/api/learning-resources/{rid}',status_code=204)
def delete_resource(rid):
    rs,i,r=resource_or_404(rid); store.restore({'learning_resources':[x for x in rs if x['id']!=rid],'lessons':[x for x in store.read('lessons') if x.get('resource_id')!=rid],'study_sessions':[x for x in store.read('study_sessions') if x.get('resource_id')!=rid]}); return

@app.get('/api/lessons')
def list_lessons(resource_id:str|None=None): return [l for l in store.read('lessons') if not resource_id or l.get('resource_id')==resource_id]
@app.post('/api/lessons',status_code=201)
def create_lesson(body:LessonIn):
    resource_or_404(body.resource_id); l={'id':str(uuid4()),**body.model_dump(mode='json'),'created_at':now(),'updated_at':now()}; store.append('lessons',l); return l
@app.post('/api/learning-resources/{rid}/lessons/bulk',status_code=201)
def bulk_lessons(rid,body:dict):
    resource_or_404(rid); rows=body.get('lessons')
    if not isinstance(rows,list) or len(rows)>1000: raise HTTPException(422,'Expected a lessons array with at most 1000 entries')
    existing=store.read('lessons'); added=[]
    for index,row in enumerate(rows):
        try: lesson=LessonIn(resource_id=rid,sequence=index,**row)
        except Exception as e: raise HTTPException(422,f'Invalid lesson: {e}')
        added.append({'id':str(uuid4()),**lesson.model_dump(mode='json'),'created_at':now(),'updated_at':now()})
    store.write('lessons',existing+added); return {'imported':len(added)}
@app.patch('/api/lessons/{lid}')
def update_lesson(lid,body:dict):
    ls=store.read('lessons'); l=next((x for x in ls if x['id']==lid),None)
    if not l: raise HTTPException(404,'Lesson not found')
    for key in ('title','url','estimated_minutes','watched_minutes','completed','sequence','notes'):
        if key in body: l[key]=body[key]
    l['updated_at']=now(); store.write('lessons',ls); return l
@app.post('/api/lessons/{lid}/complete')
def complete_lesson(lid): return update_lesson(lid,{'completed':True})
@app.post('/api/lessons/{lid}/reopen')
def reopen_lesson(lid): return update_lesson(lid,{'completed':False})
@app.delete('/api/lessons/{lid}')
def delete_lesson(lid):
    ls=store.read('lessons'); changed=[x for x in ls if x['id']!=lid]
    if len(changed)==len(ls): raise HTTPException(404,'Lesson not found')
    store.write('lessons',changed); return {'deleted':True}

@app.get('/api/study-sessions')
def list_study_sessions(goal_id:str|None=None): return [s for s in store.read('study_sessions') if not goal_id or s.get('goal_id')==goal_id]
@app.post('/api/study-sessions',status_code=201)
def create_study_session(body:StudySessionIn):
    goal_or_404(body.goal_id)
    if body.resource_id and resource_or_404(body.resource_id)[2].get('goal_id')!=body.goal_id: raise HTTPException(422,'Resource does not belong to this goal')
    s={'id':str(uuid4()),**body.model_dump(mode='json'),'created_at':now(),'updated_at':now(),'started_at':None,'completed_at':None}; store.append('study_sessions',s); return s
@app.patch('/api/study-sessions/{sid}')
def update_study_session(sid,body:StudySessionUpdate):
    ss=store.read('study_sessions'); s=next((x for x in ss if x['id']==sid),None)
    if not s: raise HTTPException(404,'Study session not found')
    old_status=s['status']; old_actual=int(s.get('actual_minutes',0)); action=body.action
    if action=='start' and old_status!='completed': s.update(status='in_progress',started_at=now())
    elif action=='start': raise HTTPException(409,'Reopen a completed session before starting it again')
    elif action=='complete':
        s.update(status='completed',actual_minutes=body.actual_minutes if body.actual_minutes is not None else s.get('planned_minutes',0),completed_at=now())
    elif action=='miss': s.update(status='missed',completed_at=None)
    elif action=='reopen': s.update(status='planned',actual_minutes=0,completed_at=None,started_at=None)
    elif body.actual_minutes is not None: s['actual_minutes']=body.actual_minutes
    elif action is None: raise HTTPException(422,'Use action=start, complete, miss, or reopen')
    s['updated_at']=now(); changes={'study_sessions':ss}; goals=store.read('goals'); g=next((x for x in goals if x['id']==s['goal_id']),None)
    if not g: raise HTTPException(409,'Study session has no valid parent goal')
    old_contribution=old_actual if old_status=='completed' else 0; new_contribution=s.get('actual_minutes',0) if s['status']=='completed' else 0; delta=new_contribution-old_contribution
    if delta:
        g['actual_effort_hours']=round(max(0,g.get('actual_effort_hours',0)+delta/60),2); g['updated_at']=now(); changes['goals']=goals
    if s.get('lesson_id') and s['status']=='completed':
        lessons=store.read('lessons'); lesson=next((x for x in lessons if x['id']==s['lesson_id']),None)
        if lesson: lesson['completed']=True; lesson['watched_minutes']=max(lesson.get('watched_minutes',0),s['actual_minutes']); lesson['updated_at']=now(); changes['lessons']=lessons
    history=store.read('task_history'); history.append({'id':str(uuid4()),'goal_id':s['goal_id'],'study_session_id':sid,'action':'study_session_updated','previous_actual_minutes':old_actual,'new_actual_minutes':s.get('actual_minutes',0),'at':now()}); changes['task_history']=history
    store.restore(changes); return s
@app.post('/api/goals/{gid}/recommendations')
def daily_recommendations(gid):
    goal_or_404(gid); all_recs=today_recommendations()
    return {'date':local_today().isoformat(),'available_minutes':max(0,int(store.read('settings').get('available_study_hours_per_day',2)*60-sum(t.get('estimated_minutes',0) for t in store.read('tasks') if t.get('scheduled_date')==local_today().isoformat() and t.get('status') not in ('completed','cancelled')))),'recommendations':[r for r in all_recs if r['goal_id']==gid]}
def today_recommendations():
    today=local_today(); gs=store.read('goals'); rejected={x.get('goal_id') for x in store.read('study_plans') if x.get('decision')=='rejected' and x.get('date')==today.isoformat()}
    return [r for r in recommendations(gs,store.read('learning_resources'),store.read('lessons'),store.read('tasks'),store.read('settings'),today,store.read('study_sessions')) if r['goal_id'] not in rejected]
@app.get('/api/study-planner/today')
def today_plan():
    today=local_today().isoformat(); capacity=max(0,int(store.read('settings').get('available_study_hours_per_day',2)*60-sum(t.get('estimated_minutes',0) for t in store.read('tasks') if t.get('scheduled_date')==today and t.get('status') not in ('completed','cancelled'))))
    return {'date':today,'available_minutes':capacity,'recommendations':today_recommendations()}
@app.post('/api/study-planner/accept/{gid}')
def accept_recommendation(gid,body:StudyPlanAcceptIn):
    _,_,goal=goal_or_404(gid)
    if goal.get('status') not in ('active','not_started','in_progress'): raise HTTPException(409,'Only active goals can schedule a study activity')
    rec=next((r for r in recommendations(store.read('goals'),store.read('learning_resources'),store.read('lessons'),store.read('tasks'),store.read('settings'),local_today(),store.read('study_sessions')) if r['goal_id']==gid),None)
    if not rec: raise HTTPException(409,'No recommendation is currently available')
    day=body.scheduled_date or local_today(); priority=goal.get('priority','medium')
    accepted=next((p for p in store.read('study_plans') if p.get('goal_id')==gid and p.get('decision')=='accepted' and p.get('date')==day.isoformat()),None)
    if accepted:
        task=next((t for t in store.read('tasks') if t.get('id')==accepted.get('task_id')),None)
        if task: return {'task':task,'recommendation':rec}
    ensure_goal_activities(gid)
    task=next((t for t in store.read('tasks') if t.get('goal_id')==gid and t.get('goal_activity') and t.get('goal_activity_date')==day.isoformat()),None)
    if not task:
        planned=max(1,int(suggested_lecture_target(goal,local_today()) or goal.get('daily_lecture_target') or 1)) if goal.get('total_lectures') else None
        task=create_task(TaskIn(title=rec['activity'],description=rec['reason'],scheduled_date=day,priority=priority,estimated_minutes=rec['suggested_minutes'],goal_id=gid,goal_activity=True,goal_activity_date=day,planned_lectures=planned))
        ensure_goal_activities(gid)
    store.append('study_plans',{'id':str(uuid4()),'goal_id':gid,'decision':'accepted','task_id':task['id'],'date':day.isoformat(),'created_at':now()}); return {'task':task,'recommendation':rec}
@app.post('/api/study-planner/reject/{gid}')
def reject_recommendation(gid,body:dict):
    goal_or_404(gid); plans=store.read('study_plans'); existing=next((x for x in plans if x.get('goal_id')==gid and x.get('decision')=='rejected' and x.get('date')==local_today().isoformat()),None)
    if existing: return existing
    item={'id':str(uuid4()),'goal_id':gid,'decision':'rejected','reason':body.get('reason',''),'date':local_today().isoformat(),'created_at':now()}; store.append('study_plans',item); return item
@app.get('/api/learning/analytics')
def learning_analytics():
    gs=[goal_full(g) for g in store.read('goals')]; ss=store.read('study_sessions'); completed=[s for s in ss if s.get('status')=='completed']; today=local_today(); week_start=today-timedelta(days=today.weekday()); planned=[s for s in ss if s.get('scheduled_date') and week_start.isoformat()<=s['scheduled_date']<=today.isoformat()]
    return {'active_goals':sum(g['status'] in ('active','not_started','in_progress') for g in gs),'completed_goals':sum(g['status']=='completed' for g in gs),'at_risk_goals':sum(feasibility(g,store.read('tasks'),store.read('settings'),today,remaining_lesson_duration(g,store.read('learning_resources'),store.read('lessons')))['status']=='at_risk' for g in gs if g['status'] not in ('paused','completed','cancelled')),'study_minutes':sum(s.get('actual_minutes',0) for s in completed),'study_hours':round(sum(s.get('actual_minutes',0) for s in completed)/60,2),'weekly_consistency':round(sum(s.get('status')=='completed' for s in planned)/len(planned)*100) if planned else 0,'remaining_lessons':sum(g.get('remaining_lessons',0) for g in gs),'goals':gs}
@app.get('/api/criticality-matrix')
def criticality_matrix():
    today=local_today(); result={f'q{i}':[] for i in range(1,5)}
    for t in store.read('tasks'):
        if t.get('status') in ('completed','cancelled'): continue
        due=t.get('due_at'); urgent=bool(due and countdown(due)['overdue']) or bool(due and (datetime.fromisoformat(due.replace('Z','+00:00')).date()-today).days<=3)
        important=t.get('priority') in ('critical','high')
        result[f'q{1 if urgent and important else 2 if important else 3 if urgent else 4}'].append({'type':'task','id':t['id'],'title':t['title'],'priority':t['priority']})
    for g in store.read('goals'):
        if g.get('status') in ('completed','cancelled'): continue
        due=date.fromisoformat(g['target_date']) if g.get('target_date') else None; urgent=bool(due and (due-today).days<=3); important=g.get('importance',3)>=4
        result[f'q{1 if urgent and important else 2 if important else 3 if urgent else 4}'].append({'type':'goal','id':g['id'],'title':g['title'],'importance':g.get('importance',3)})
    return result
