import {create} from 'zustand'; import type {Task} from '../types'; import {api} from '../services/api';
type State={tasks:Task[];loading:boolean;error:string;query:string;refresh:()=>Promise<void>;setQuery:(q:string)=>void};
export const usePlanner=create<State>((set)=>({tasks:[],loading:true,error:'',query:'',refresh:async()=>{set({loading:true,error:''});try{set({tasks:await api.tasks(),loading:false})}catch(e){set({loading:false,error:e instanceof Error?e.message:'Could not connect to PriorityFlow API'})}},setQuery:(query)=>set({query})}));
