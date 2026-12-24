from __future__ import annotations
from datetime import date, timedelta
from math import ceil

def lesson_progress(lessons):
    total=len(lessons); done=sum(bool(x.get('completed')) for x in lessons)
    duration_total=sum(x.get('estimated_minutes') or 0 for x in lessons)
    duration_done=sum((x.get('estimated_minutes') or 0) for x in lessons if x.get('completed'))
    weighted=round(duration_done/duration_total*100) if duration_total else None
    return {'total_lessons':total,'completed_lessons':done,'remaining_lessons':max(total-done,0),'count_progress':round(done/total*100) if total else 0,'duration_progress':weighted,'remaining_minutes':sum(max((x.get('estimated_minutes') or 0)-x.get('watched_minutes',0),0) for x in lessons if not x.get('completed'))}

def resource_view(resource, lessons):
    own=[x for x in lessons if x.get('resource_id')==resource['id']]
    return {**resource,**lesson_progress(own)}

def goal_view(goal, resources, milestones, sessions,today=None):
    own_resources=[resource_view(r,resources['lessons']) for r in resources['resources'] if r.get('goal_id')==goal['id']]
    own_milestones=[m for m in milestones if m.get('goal_id')==goal['id']]
    own_sessions=[s for s in sessions if s.get('goal_id')==goal['id']]
    lessons=sum(r['total_lessons'] for r in own_resources); completed=sum(r['completed_lessons'] for r in own_resources)
    if goal.get('total_lectures'):
        total_lectures=goal['total_lectures']; completed_lectures=min(goal.get('completed_lectures',0),total_lectures)
        progress=round(completed_lectures/total_lectures*100); remaining_lectures=total_lectures-completed_lectures
    elif lessons: progress=round(completed/lessons*100); total_lectures=None; completed_lectures=0; remaining_lectures=0
    elif own_milestones: progress=round(sum(bool(m.get('completed')) for m in own_milestones)/len(own_milestones)*100)
    else: progress=goal.get('progress',0)
    if 'remaining_lectures' not in locals(): total_lectures=goal.get('total_lectures'); completed_lectures=goal.get('completed_lectures',0); remaining_lectures=max(total_lectures-completed_lectures,0) if total_lectures else 0
    return {**goal,'progress':progress,'total_lectures':total_lectures,'completed_lectures':completed_lectures,'remaining_lectures':remaining_lectures,'suggested_daily_lecture_target':suggested_lecture_target({**goal,'completed_lectures':completed_lectures},today), 'resources':own_resources,'milestones':own_milestones,'study_minutes':sum(s.get('actual_minutes',0) for s in own_sessions if s.get('status')=='completed'),'remaining_lessons':sum(r['remaining_lessons'] for r in own_resources),'remaining_study_minutes':sum(r['remaining_minutes'] for r in own_resources)}

def remaining_lesson_duration(goal,resources,lessons):
    total=goal.get('total_lectures'); completed=goal.get('completed_lectures',0)
    if not total: return None
    own_ids={r['id'] for r in resources if r.get('goal_id')==goal['id']}; own=[l for l in lessons if l.get('resource_id') in own_ids]
    if len(own)!=total or sum(bool(l.get('completed')) for l in own)!=completed: return None
    remaining=[l for l in own if not l.get('completed')]
    if any(l.get('estimated_minutes') is None for l in remaining): return None
    return sum(l.get('estimated_minutes',0) for l in remaining)

def available_study_days(goal,today,include_today=True,rolling_days=14):
    start=max(today,date.fromisoformat(goal['start_date'])) if goal.get('start_date') else today
    target=date.fromisoformat(goal['target_date']) if goal.get('target_date') else None
    # Keep the deadline bound while it is still ahead. Once reached, use the
    # next rolling schedule window so active overdue goals keep making progress.
    end=(target if target and target>today else today+timedelta(days=max(rolling_days-1,0))) if target else start+timedelta(days=30)
    end=max(start,end)
    days=max((end-start).days,0); weekdays=set(goal.get('preferred_study_days') or [0,1,2,3,4])
    offset=0 if include_today else 1
    return sum((start+timedelta(days=i)).weekday() in weekdays for i in range(offset,days+1))

def suggested_lecture_target(goal,today=None):
    today=today or date.today(); total=goal.get('total_lectures')
    if not total: return None
    remaining=max(total-goal.get('completed_lectures',0),0); days=available_study_days(goal,today)
    if not remaining: return 0
    if not days: return 0 if not remaining else None
    required=ceil(remaining/days) if remaining else 0
    return max(required,goal.get('daily_lecture_target') or 1)

def projected_study_date(goal,today,remaining,daily_target,include_today=True):
    if remaining<=0: return today
    start=max(today,date.fromisoformat(goal['start_date'])) if goal.get('start_date') else today
    day=max(today if include_today else today+timedelta(days=1),start)
    weekdays=set(goal.get('preferred_study_days') or [0,1,2,3,4]); outstanding=remaining
    for _ in range(730):
        if day.weekday() in weekdays:
            outstanding-=max(float(daily_target),0.01)
            if outstanding<=0: return day
        day+=timedelta(days=1)
    return day

def feasibility(goal,tasks,settings,today=None,remaining_lesson_minutes=None):
    today=today or date.today(); due=date.fromisoformat(goal['target_date']) if goal.get('target_date') else None
    if goal.get('total_lectures'):
        remaining=max(goal['total_lectures']-goal.get('completed_lectures',0),0); days=available_study_days(goal,today)
        required=ceil(remaining/days) if days and remaining else (0 if not remaining else None)
        configured=goal.get('daily_lecture_target') or 1
        status='completed' if not remaining else 'overdue' if due and due<today else 'at_risk' if not days or required is None or required>configured else 'on_track'
        target=max(required or 0,configured) if remaining else 0
        result={'status':status,'remaining_lectures':remaining,'remaining_study_days':days,'required_daily_lectures':required,'configured_daily_lecture_target':configured,'suggested_daily_lecture_target':target,'remaining_effort_hours':None,'capacity_shortfall_hours':None,'expected_completion_date':projected_study_date(goal,today,remaining,target).isoformat()}
        if remaining_lesson_minutes is not None:
            remaining_hours=remaining_lesson_minutes/60; capacity=float(goal.get('daily_study_target_minutes',0))/60; available=min(capacity,float(settings.get('available_study_hours_per_day',capacity)))
            required_hours=remaining_hours/days if days else (float('inf') if remaining_hours else 0); shortfall=max(remaining_hours-available*days,0) if days else remaining_hours
            if remaining and due and due>=today and (not days or required_hours>available): result['status']='at_risk'
            result.update(remaining_effort_hours=round(remaining_hours,2),required_daily_hours=round(required_hours,2) if required_hours!=float('inf') else None,available_daily_hours=round(available,2),capacity_shortfall_hours=round(shortfall,2),duration_basis='complete lesson durations')
        return result
    estimate=goal.get('estimated_effort_hours')
    if estimate is None: return {'status':'overdue' if due and due<today else 'insufficient_data','remaining_effort_hours':None,'remaining_study_days':None,'required_daily_hours':None,'available_daily_hours':goal.get('daily_study_target_minutes',0)/60,'capacity_shortfall_hours':None,'expected_completion_date':None}
    remaining=max(float(estimate)-float(goal.get('actual_effort_hours',0)),0)
    end=due or today+timedelta(days=365)
    overdue=bool(due and due<today)
    if overdue:
        study_days=available_study_days(goal,today,include_today=False)
    else:
        days_left=max((end-today).days,0)
        weekdays=set(goal.get('preferred_study_days') or settings.get('working_days',[0,1,2,3,4]))
        study_days=sum((today+timedelta(days=i)).weekday() in weekdays for i in range(1,days_left+1))
    available=float(goal.get('daily_study_target_minutes',0))/60 or float(settings.get('available_study_hours_per_day',2))
    required=remaining/study_days if study_days else (float('inf') if remaining else 0)
    task_minutes=sum(t.get('estimated_minutes',0) for t in tasks if t.get('scheduled_date')==today.isoformat() and t.get('status') not in ('completed','cancelled'))
    global_capacity=float(settings.get('available_study_hours_per_day',2)); available=max(0,min(available,global_capacity-task_minutes/60))
    shortfall=max(remaining-available*study_days,0) if study_days else remaining
    status='completed' if remaining==0 else 'overdue' if overdue else 'at_risk' if not study_days or required>available else 'on_track'
    if remaining:
        expected=today+timedelta(days=1); outstanding=remaining
        daily_target=max(required if required not in (None,float('inf')) else 1,0.01)
        weekdays=set(goal.get('preferred_study_days') or settings.get('working_days',[0,1,2,3,4]))
        start_date=date.fromisoformat(goal['start_date']) if goal.get('start_date') else today
        for _ in range(730):
            if expected>=start_date and expected.weekday() in weekdays:
                outstanding-=daily_target
                if outstanding<=0: break
            expected+=timedelta(days=1)
    else: expected=today
    return {'status':status,'remaining_effort_hours':round(remaining,2),'remaining_study_days':study_days,'required_daily_hours':round(required,2) if required!=float('inf') else None,'available_daily_hours':round(available,2),'capacity_shortfall_hours':round(shortfall,2),'expected_completion_date':expected.isoformat()}

def recommendations(goals,resources,lessons,tasks,settings,today=None,sessions=None):
    today=today or date.today(); capacity=max(float(settings.get('available_study_hours_per_day',2))*60,0)
    commitments=sum(t.get('estimated_minutes',0) for t in tasks if t.get('scheduled_date')==today.isoformat() and t.get('status') not in ('completed','cancelled'))
    remaining=max(0,capacity-commitments); out=[]
    for goal in goals:
        if goal.get('status') in ('paused','completed','cancelled','on_hold'): continue
        own=[x for x in resources if x.get('goal_id')==goal['id']]
        open_lessons=[x for x in lessons if not x.get('completed') and any(r['id']==x.get('resource_id') for r in own)]
        due=date.fromisoformat(goal['target_date']) if goal.get('target_date') else None
        days=max((due-today).days,0) if due else None
        overdue_by=(today-due).days if due and due<today else 0
        duration=remaining_lesson_duration(goal,resources,lessons)
        f=feasibility(goal,tasks,settings,today,duration)
        missed=sum(1 for s in (sessions or []) if s.get('goal_id')==goal['id'] and s.get('status')=='missed' and s.get('scheduled_date','')<today.isoformat())
        score=goal.get('importance',3)*15+(max(0,30-days)*1.4 if days is not None else 0)+(25 if f['status'] in ('at_risk','overdue') else 0)+min(missed*5,20)
        lesson=open_lessons[0] if open_lessons else None
        wanted=lesson.get('estimated_minutes') if lesson and lesson.get('estimated_minutes') else goal.get('daily_study_target_minutes',30)
        minutes=min(max(int(wanted or 30),15),max(int(remaining),0))
        if minutes<=0: continue
        reason=f"Importance {goal.get('importance',3)}/5"
        if overdue_by: reason+=f"; target date passed {overdue_by} day{'s' if overdue_by!=1 else ''} ago, so the goal is overdue"
        elif days is not None: reason+=f"; target date in {days} days"
        if f['status']=='at_risk': reason+='; current pace is below the required study time'
        if missed: reason+=f"; {missed} missed study session{'s' if missed!=1 else ''} included in catch-up priority"
        out.append({'goal_id':goal['id'],'goal_title':goal['title'],'lesson_id':lesson.get('id') if lesson else None,'activity':lesson.get('title') if lesson else f"Study {goal['title']}",'suggested_minutes':minutes,'urgency':'high' if f['status']=='at_risk' or (days is not None and days<=7) else 'normal','reason':reason,'feasibility':f,'remaining_capacity_minutes':int(remaining),'score':score})
    out.sort(key=lambda x:(-x['score'],x['goal_title']))
    for r in out:
        r.pop('score',None); remaining=max(0,remaining-r['suggested_minutes']); r['remaining_capacity_minutes']=int(remaining)
    return out
