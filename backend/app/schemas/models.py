from datetime import date, datetime, timezone
from typing import Literal
from uuid import uuid4
from pydantic import BaseModel, Field, ConfigDict, field_validator

Priority=Literal['critical','high','medium','low']; Status=Literal['pending','in_progress','completed','on_hold','cancelled']
class Subtask(BaseModel):
    id: str=Field(default_factory=lambda:str(uuid4())); title:str=Field(min_length=1,max_length=200); completed:bool=False
class TaskIn(BaseModel):
    title:str=Field(min_length=1,max_length=200); description:str=''; scheduled_date:date
    start_at:datetime|None=None; due_at:datetime|None=None; priority:Priority='medium'; status:Status='pending'
    progress:int=Field(default=0,ge=0,le=100); estimated_minutes:int=Field(default=60,ge=0); actual_minutes:int=Field(default=0,ge=0)
    category_id:str|None=None; recurrence_rule_id:str|None=None; subtasks:list[Subtask]=[]; dependencies:list[str]=[]; notes:str=''; attachments:list[str]=[]
class Task(TaskIn):
    id:str=Field(default_factory=lambda:str(uuid4())); created_at:datetime=Field(default_factory=lambda:datetime.now(timezone.utc)); updated_at:datetime=Field(default_factory=lambda:datetime.now(timezone.utc)); completed_at:datetime|None=None
    model_config=ConfigDict(from_attributes=True)
class CategoryIn(BaseModel): name:str=Field(min_length=1,max_length=80); color:str='#818cf8'
class ReminderIn(BaseModel): task_id:str; minutes_before:int=Field(ge=0); fire_at:datetime|None=None; snoozed_until:datetime|None=None
