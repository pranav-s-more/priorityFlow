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
from .schemas.models import Task, TaskIn, CategoryIn, ReminderIn
from .storage.service import StorageService, StorageError
from .services.logic import urgency, countdown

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
            ts=store.read('tasks'); rs=store.read('reminders'); current=datetime.now(timezone.utc); changed=False
            for r in rs:
                task=next((x for x in ts if x['id']==r.get('task_id')),None)
                if not task or task.get('status')=='completed': continue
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
        scheduler.add_job(scan,'interval',minutes=1,id='reminders',replace_existing=True); scheduler.start(); app.state.scheduler=scheduler
    except Exception: app.state.scheduler=None
    yield
    if app.state.scheduler: app.state.scheduler.shutdown(wait=False)

app=FastAPI(title='PriorityFlow API',version='1.0.0',lifespan=lifespan)
app.add_middleware(CORSMiddleware,allow_origins=['http://localhost:5173','http://127.0.0.1:5173'],allow_methods=['*'],allow_headers=['*'])

@app.exception_handler(StorageError)
async def storage_error(_,exc): return JSONResponse(status_code=500,content={'detail':str(exc)})

@app.get('/api/health')
def health(): return {'status':'ok','storage':'json','data_dir':str(DATA_DIR)}

@app.get('/api/tasks')
def list_tasks(q:str|None=None,status:str|None=None,priority:str|None=None,category_id:str|None=None,start:date|None=None,end:date|None=None,sort:str='date',limit:int=Query(500,ge=1,le=2000),offset:int=Query(0,ge=0)):
    ts=store.read('tasks')
    if q: ts=[t for t in ts if q.lower() in (t['title']+' '+t.get('description','')).lower()]
    if status: ts=[t for t in ts if t['status']==status]
    if priority: ts=[t for t in ts if t['priority']==priority]
    if category_id: ts=[t for t in ts if t.get('category_id')==category_id]
    if start: ts=[t for t in ts if date.fromisoformat(t['scheduled_date'])>=start]
    if end: ts=[t for t in ts if date.fromisoformat(t['scheduled_date'])<=end]
    ts.sort(key=lambda t: ((t.get('due_at') or '9999') if sort=='deadline' else -urgency(t,ts) if sort=='urgency' else t['scheduled_date']))
    return {'items':ts[offset:offset+limit],'total':len(ts)}

@app.post('/api/tasks',status_code=201)
def create_task(body:TaskIn):
    ts=store.read('tasks'); check_dependencies(body,ts)
    if body.category_id and not any(c['id']==body.category_id for c in store.read('categories')): raise HTTPException(422,'Category not found')
    t=Task(**body.model_dump(),created_at=datetime.now(timezone.utc),updated_at=datetime.now(timezone.utc)).model_dump(mode='json')
    ts.append(t); store.write('tasks',ts); store.append('task_history',{'id':str(uuid4()),'task_id':t['id'],'action':'created','at':now()})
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
    t=Task(**body.model_dump(),id=tid,created_at=old['created_at'],updated_at=datetime.now(timezone.utc),completed_at=old.get('completed_at')).model_dump(mode='json')
    if t['status']=='completed' and not t['completed_at']: t['completed_at']=now(); t['progress']=100
    if t['status']!='completed': t['completed_at']=None
    ts[i]=t; store.write('tasks',ts); store.append('task_history',{'id':str(uuid4()),'task_id':tid,'action':'updated','at':now()}); return t

@app.delete('/api/tasks/{tid}',status_code=204)
def delete_task(tid):
    ts=store.read('tasks'); task_or_404(ts,tid)
    if any(tid in t.get('dependencies',[]) for t in ts): raise HTTPException(409,'Remove dependent task links first')
    store.restore({'tasks':[t for t in ts if t['id']!=tid],'reminders':[r for r in store.read('reminders') if r['task_id']!=tid]}); return

@app.post('/api/tasks/{tid}/complete')
def complete(tid):
    ts=store.read('tasks'); i,t=task_or_404(ts,tid); t.update(status='completed',progress=100,completed_at=now(),updated_at=now()); ts[i]=t; store.write('tasks',ts)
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
    ts=store.read('tasks'); i,t=task_or_404(ts,tid); t.update(status='pending',progress=min(t.get('progress',0),99),completed_at=None,updated_at=now()); ts[i]=t; store.write('tasks',ts); return t
@app.post('/api/tasks/{tid}/duplicate',status_code=201)
def duplicate(tid):
    _,t=task_or_404(store.read('tasks'),tid); d=Task(**{k:v for k,v in t.items() if k not in ('id','created_at','updated_at','completed_at')},created_at=datetime.now(timezone.utc),updated_at=datetime.now(timezone.utc),completed_at=None,status='pending',progress=0).model_dump(mode='json'); store.append('tasks',d); return d
@app.post('/api/tasks/{tid}/reschedule')
def reschedule(tid,scheduled_date:date):
    ts=store.read('tasks'); i,t=task_or_404(ts,tid); t.update(scheduled_date=scheduled_date.isoformat(),updated_at=now()); ts[i]=t; store.write('tasks',ts); return t

@app.get('/api/calendar')
def calendar(start:date,end:date):
    ts=store.read('tasks'); return [dict(**t,urgency=urgency(t,ts),countdown=countdown(t.get('due_at'))) for t in ts if start<=date.fromisoformat(t['scheduled_date'])<=end]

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
    ts=store.read('tasks'); today_date=local_today(); today=today_date.isoformat(); today_ts=[t for t in ts if t['scheduled_date']==today]; incomplete=[t for t in ts if t['status'] not in ('completed','cancelled')]
    overdue=[t for t in incomplete if t.get('due_at') and countdown(t['due_at'])['overdue']]
    week=today_date-timedelta(days=today_date.weekday()); week_tasks=[t for t in ts if week.isoformat()<=t['scheduled_date']<=today]
    done=sum(t['status']=='completed' for t in week_tasks)
    counts={p:sum(t['priority']==p for t in ts) for p in ('critical','high','medium','low')}
    daily=[]
    for n in range(7):
        d=week+timedelta(days=n); arr=[t for t in ts if t['scheduled_date']==d.isoformat()]
        daily.append({'date':d.isoformat(),'completed':sum(t['status']=='completed' for t in arr),'tasks':len(arr),'minutes':sum(t.get('estimated_minutes',0) for t in arr)})
    upcoming=sorted([t for t in incomplete if t.get('due_at') and not countdown(t['due_at'])['overdue']],key=lambda t:t['due_at'])[:8]
    return {'today_total':len(today_ts),'today_completed':sum(t['status']=='completed' for t in today_ts),'pending':sum(t['status']=='pending' for t in ts),'critical':sum(t['priority']=='critical' and t['status']!='completed' for t in ts),'overdue':len(overdue),'upcoming':len(upcoming),'weekly_completion':round(done/len(week_tasks)*100) if week_tasks else 0,'top_today':sorted([t for t in today_ts if t['status']!='completed'],key=lambda t:-urgency(t,ts))[:3],'upcoming_tasks':upcoming,'priority_distribution':counts,'weekly':daily}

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
