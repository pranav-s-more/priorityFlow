from datetime import datetime, timezone

def urgency(task, tasks):
    importance={'critical':100,'high':75,'medium':50,'low':25}[task.get('priority','medium')]
    due=task.get('due_at'); deadline=20
    if due:
        try:
            d=datetime.fromisoformat(due.replace('Z','+00:00'))
            if d.tzinfo is None: d=d.replace(tzinfo=timezone.utc)
            hours=(d-datetime.now(timezone.utc)).total_seconds()/3600
            deadline=100 if hours<=0 else max(0,min(100,100-hours/168*100))
        except Exception: pass
    remaining=min(100, task.get('estimated_minutes',0)/8*100)
    impact=min(100,sum(1 for t in tasks if task.get('id') in t.get('dependencies',[]))*25)
    return round(importance*.4+deadline*.3+remaining*.2+impact*.1)

def countdown(due_at, now=None):
    if not due_at: return None
    now=now or datetime.now(timezone.utc)
    due=datetime.fromisoformat(due_at.replace('Z','+00:00'))
    if due.tzinfo is None: due=due.replace(tzinfo=timezone.utc)
    seconds=int((due-now).total_seconds())
    if seconds < 0: return {'overdue':True,'days':0,'hours':0,'minutes':0,'seconds':seconds}
    return {'overdue':False,'days':seconds//86400,'hours':(seconds%86400)//3600,'minutes':(seconds%3600)//60,'seconds':seconds}
