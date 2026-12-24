// @vitest-environment jsdom
import {afterEach,beforeEach,describe,expect,it,vi} from 'vitest';
import {cleanup,fireEvent,render,screen,waitFor,within} from '@testing-library/react';

const {goalsApi}=vi.hoisted(()=>({goalsApi:{analytics:vi.fn(),list:vi.fn(),create:vi.fn(),todayPlan:vi.fn(),feasibility:vi.fn(),resources:vi.fn(),lessons:vi.fn(),progress:vi.fn(),manualProgress:vi.fn(),update:vi.fn()}}));
vi.mock('../services/goals',()=>({goalsApi}));
import GoalsPage,{GoalSummary} from './GoalsPage';

const goal=(id:string,title:string)=>({id,title,description:'Study plan',goal_type:'online_course',category:'',priority:'high',importance:3,start_date:'2026-12-01',target_date:'2027-01-20',estimated_effort_hours:null,actual_effort_hours:0,progress:25,status:'active',total_lectures:20,completed_lectures:5,remaining_lectures:15,suggested_daily_lecture_target:1,daily_lecture_target:1,daily_study_target_minutes:60,preferred_study_days:[0,1,2,3,4],course_url:'',notes:'',linked_task_ids:[],resources:[],milestones:[],study_minutes:0,remaining_lessons:0,remaining_study_minutes:0});

beforeEach(()=>{vi.clearAllMocks()});
afterEach(()=>cleanup());

describe('goal navigation and compact cards',()=>{
 it('opens the specific goal from a dashboard goal card without a progress button',async()=>{
  goalsApi.analytics.mockResolvedValue({goals:[goal('goal-a','Azure course')]});
  const open=vi.fn();render(<GoalSummary open={open} create={vi.fn()}/>);
  const card=await screen.findByRole('button',{name:/Azure course/});
  expect(within(card).queryByRole('button',{name:'Update'})).toBeNull();
  fireEvent.click(card);expect(open).toHaveBeenCalledWith('goal-a');
 });

 it('keeps the goal list clean and opens the selected goal details',async()=>{
  const first=goal('goal-a','Azure course');const second=goal('goal-b','Python course');
  goalsApi.list.mockResolvedValue([first,second]);goalsApi.todayPlan.mockResolvedValue({recommendations:[]});goalsApi.feasibility.mockResolvedValue({status:'on_track'});goalsApi.resources.mockResolvedValue([]);goalsApi.lessons.mockResolvedValue([]);
  render(<GoalsPage/>);
  const secondCard=await screen.findByRole('button',{name:/Python course/});
  expect(within(secondCard).queryByRole('button',{name:'Update'})).toBeNull();
  expect(within(secondCard).queryByRole('button',{name:'Pause'})).toBeNull();
  fireEvent.click(secondCard);
  await waitFor(()=>expect(screen.getByRole('heading',{name:'Python course',level:2})).toBeTruthy());
  expect(screen.getByRole('button',{name:'Update'})).toBeTruthy();
 });

 it('confirms a saved lecture update by reading the goal without retrying the mutation',async()=>{
  let stored=goal('goal-a','Azure course');
  goalsApi.list.mockImplementation(async()=>[stored]);goalsApi.todayPlan.mockResolvedValue({recommendations:[]});goalsApi.feasibility.mockResolvedValue({status:'on_track'});goalsApi.resources.mockResolvedValue([]);goalsApi.lessons.mockResolvedValue([]);
  goalsApi.progress.mockImplementation(async(_id:string,value:number)=>{stored={...stored,completed_lectures:value,progress:value/20*100};throw new TypeError('Failed to fetch')});
  const alert=vi.spyOn(window,'alert').mockImplementation(()=>{});
  render(<GoalsPage/>);
  const input=await screen.findByRole('spinbutton',{name:'Completed lectures for Azure course'});
  fireEvent.change(input,{target:{value:'6'}});fireEvent.click(screen.getByRole('button',{name:'Update'}));
  await waitFor(()=>expect(screen.getByText('30%')).toBeTruthy());
  expect(goalsApi.progress).toHaveBeenCalledTimes(1);expect(alert).not.toHaveBeenCalled();
  alert.mockRestore();
 });

 it('reconciles a saved pause after a lost mutation response',async()=>{
  let stored=goal('goal-a','Azure course');
  goalsApi.list.mockImplementation(async()=>[stored]);goalsApi.todayPlan.mockResolvedValue({recommendations:[]});goalsApi.feasibility.mockResolvedValue({status:'on_track'});goalsApi.resources.mockResolvedValue([]);goalsApi.lessons.mockResolvedValue([]);
  goalsApi.update.mockImplementation(async(_id:string,body:any)=>{stored={...stored,...body};throw new TypeError('Failed to fetch')});
  render(<GoalsPage/>);
  fireEvent.click(await screen.findByRole('button',{name:'Pause goal'}));
  await waitFor(()=>expect(screen.getByRole('button',{name:'Resume goal'})).toBeTruthy());
  expect(goalsApi.update).toHaveBeenCalledTimes(1);
 });

 it('creates a goal with numeric importance and the selected weekdays',async()=>{
  const created=goal('goal-new','New course');goalsApi.list.mockResolvedValueOnce([]).mockResolvedValue([created]);goalsApi.todayPlan.mockResolvedValue({recommendations:[]});goalsApi.feasibility.mockResolvedValue({status:'on_track'});goalsApi.resources.mockResolvedValue([]);goalsApi.lessons.mockResolvedValue([]);goalsApi.create.mockResolvedValue(created);
  render(<GoalsPage/>);
  fireEvent.click(await screen.findByRole('button',{name:'New goal'}));
  fireEvent.change(screen.getByRole('textbox',{name:'Goal name'}),{target:{value:'New course'}});
  fireEvent.change(screen.getByLabelText('Target completion'),{target:{value:'2027-02-01'}});
  fireEvent.click(screen.getByRole('button',{name:'Save'}));
  await waitFor(()=>expect(goalsApi.create).toHaveBeenCalledTimes(1));
  const payload=goalsApi.create.mock.calls[0][0];
  expect(payload.importance).toBe(3);expect(payload.target_date).toBe('2027-02-01');expect(payload.preferred_study_days).toEqual([0,1,2,3,4]);
 });
});
