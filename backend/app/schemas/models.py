from datetime import date, datetime, timezone
from typing import Literal
from uuid import uuid4
from pydantic import BaseModel, Field, ConfigDict, field_validator, model_validator

Priority=Literal['critical','high','medium','low']; Status=Literal['pending','in_progress','completed','on_hold','cancelled','missed']
class Subtask(BaseModel):
    id: str=Field(default_factory=lambda:str(uuid4())); title:str=Field(min_length=1,max_length=200); completed:bool=False
class TaskIn(BaseModel):
    title:str=Field(min_length=1,max_length=200); description:str=''; scheduled_date:date
    start_at:datetime|None=None; due_at:datetime|None=None; priority:Priority='medium'; status:Status='pending'
    progress:int=Field(default=0,ge=0,le=100); estimated_minutes:int=Field(default=60,ge=0); actual_minutes:int=Field(default=0,ge=0)
    category_id:str|None=None; recurrence_rule_id:str|None=None; goal_id:str|None=None; goal_activity:bool=False; goal_activity_date:date|None=None; planned_lectures:int|None=Field(default=None,ge=0); actual_lectures:int=Field(default=0,ge=0); subtasks:list[Subtask]=[]; dependencies:list[str]=[]; notes:str=''; attachments:list[str]=[]
class Task(TaskIn):
    id:str=Field(default_factory=lambda:str(uuid4())); created_at:datetime=Field(default_factory=lambda:datetime.now(timezone.utc)); updated_at:datetime=Field(default_factory=lambda:datetime.now(timezone.utc)); completed_at:datetime|None=None
    model_config=ConfigDict(from_attributes=True)
class CategoryIn(BaseModel): name:str=Field(min_length=1,max_length=80); color:str='#818cf8'
class ReminderIn(BaseModel): task_id:str; minutes_before:int=Field(ge=0); fire_at:datetime|None=None; snoozed_until:datetime|None=None

class GoalIn(BaseModel):
    title:str=Field(min_length=1,max_length=200); description:str=''; goal_type:str='custom'; category:str=''; priority:Priority='medium'; importance:int=Field(default=3,ge=1,le=5)
    start_date:date=Field(default_factory=date.today); target_date:date|None=None; estimated_effort_hours:float|None=Field(default=None,ge=0); actual_effort_hours:float=Field(default=0,ge=0)
    total_lectures:int|None=Field(default=None,ge=1); completed_lectures:int=Field(default=0,ge=0); daily_lecture_target:int|None=Field(default=None,ge=1)
    progress:int=Field(default=0,ge=0,le=100); status:Literal['active','paused','completed','cancelled','not_started','in_progress','on_hold']='active'
    daily_study_target_minutes:int=Field(default=60,ge=0,le=1440); preferred_study_days:list[int]=Field(default_factory=lambda:[0,1,2,3,4]); course_url:str=''; notes:str=''; linked_task_ids:list[str]=Field(default_factory=list)
    @field_validator('completed_lectures')
    @classmethod
    def validate_lecture_count(cls,value,info):
        total=info.data.get('total_lectures')
        if total is not None and value>total: raise ValueError('Completed lectures cannot exceed total lectures')
        if total is None and value: raise ValueError('Set total lectures before recording completed lectures')
        return value
    @model_validator(mode='after')
    def validate_dates(self):
        if self.target_date and self.target_date<self.start_date: raise ValueError('Target date must be on or after the start date')
        return self
class MilestoneIn(BaseModel): goal_id:str; title:str=Field(min_length=1,max_length=200); description:str=''; target_date:date|None=None; completed:bool=False; sequence:int=0
class ResourceIn(BaseModel): goal_id:str; title:str=Field(min_length=1,max_length=200); resource_type:Literal['youtube','udemy','online_course','book','documentation','custom']='custom'; url:str=''; description:str=''; target_date:date|None=None; estimated_total_minutes:int|None=Field(default=None,ge=0)
class LessonIn(BaseModel): resource_id:str; title:str=Field(min_length=1,max_length=200); url:str=''; estimated_minutes:int|None=Field(default=None,ge=0); watched_minutes:int=Field(default=0,ge=0); completed:bool=False; sequence:int=0; notes:str=''
class StudySessionIn(BaseModel): goal_id:str; resource_id:str|None=None; lesson_id:str|None=None; task_id:str|None=None; planned_minutes:int=Field(default=25,ge=1); actual_minutes:int=Field(default=0,ge=0); status:Literal['planned','in_progress','completed','missed']='planned'; scheduled_date:date=Field(default_factory=date.today); notes:str=''
class StudySessionUpdate(BaseModel):
    action:Literal['start','complete','miss','reopen']|None=None
    actual_minutes:int|None=Field(default=None,ge=0)
    @model_validator(mode='after')
    def require_change(self):
        if self.action is None and self.actual_minutes is None: raise ValueError('Provide a session action or actual_minutes')
        return self
class StudyPlanAcceptIn(BaseModel): scheduled_date:date|None=None
class ActivityCompletion(BaseModel): actual_lectures:int=Field(ge=0)
class GoalProgressIn(BaseModel):
    completed_lectures:int|None=Field(default=None,ge=0)
    progress:int|None=Field(default=None,ge=0,le=100)
    @model_validator(mode='after')
    def exactly_one_value(self):
        if (self.completed_lectures is None)==(self.progress is None): raise ValueError('Provide completed_lectures or progress')
        return self
