import {req} from "./client";
import {useWorkbenchStore} from "../store/useWorkbenchStore";
export interface Asset {id:string; name:string; kind:string; file:string; url:string; license:string; source:string; duration:number; bindings:Array<{purpose:string; target:string}>}
export interface Take {take_id:string; shot_id:string; kind:string; url:string; prompt_version:number; quality:Record<string,unknown>}
export interface Job {job_id:string; project_id:string; status:string; error?:string; result?:any}
export const base=(pid:string)=>`/api/workbench/${encodeURIComponent(pid)}`;
export async function ensureProject(){
  const s=useWorkbenchStore.getState();
  const wb=s.activeWorkbench;
  const pid=s.activeProjectId || `${wb}_${crypto.randomUUID().replaceAll("-", "")}`;
  if(!s.activeProjectId)s.setActiveProjectId(pid);
  await req(`${base(pid)}/project`,{method:"PUT", body:JSON.stringify({workbench:wb,title:s.projectTitle || s.materialTopic || "未命名项目"})});
  return pid;
}
export const isCurrent=(pid:string)=>useWorkbenchStore.getState().activeProjectId===pid;
export async function waitJob(job:Job,onProgress?:(job:Job)=>void):Promise<any>{
  let current=job;
  while(["queued","waiting_resources","running"].includes(current.status)){
    onProgress?.(current);
    await new Promise(r=>setTimeout(r,1800));
    current=await req<Job>(`${base(job.project_id)}/jobs/${job.job_id}`);
  }
  if(current.status!=="completed")throw new Error(current.error || current.status);
  return current.result;
}
export async function action(pid:string,path:string,body:unknown,progress?:(job:Job)=>void){
  const job=await req<Job>(`${base(pid)}${path}`,{method:"POST",body:JSON.stringify(body)});
  return waitJob(job,progress);
}
