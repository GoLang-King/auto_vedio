import {useEffect, useState} from "react";

type Entry = {id:string; title:string};
export function useHistoryBin(scope:string){
  const [hidden, setHidden] = useState<string[]>([]);
  const [message, setMessage] = useState("");
  const url = "/api/v16/history-bin/" + encodeURIComponent(scope);
  useEffect(()=>{
    const controller=new AbortController();
    fetch(url,{signal: controller.signal}).then(r=>r.json()).then(d=>{
      if (!controller.signal.aborted && Array.isArray(d.ids)) setHidden(d.ids);
    }).catch(()=>{if(!controller.signal.aborted)setMessage("无法读取回收站");});
    return ()=>controller.abort();
  },[url]);
  async function change(ids:string[],restore:boolean){
    try{
      const r=await fetch(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({ids,restore})});
      if(!r.ok)throw Error();
      const data=await r.json();
      setHidden(data.ids);
      setMessage(restore?"已恢复":"已移入回收站，保留原文件");
      return true;
    }catch{setMessage("操作未保存，请重试");return false;}
  }
  return {hidden,message,change};
}

export function HistoryBin({bin,items,onRemoved}:{bin:ReturnType<typeof useHistoryBin>;items:Entry[];onRemoved?:(ids:string[])=>void}){
  const [restore,setRestore]=useState(false);
  const [picked,select]=useState<string[]>([]);
  const [busy,setBusy]=useState(false);
  const visible=items.filter(x=>bin.hidden.includes(x.id)===restore);
  const ids=visible.filter(x=>picked.includes(x.id)).map(x=>x.id);
  return <details className="text-xs rounded border border-slate-700 p-2">
    <summary className="cursor-pointer">选择删除 · 回收站 ({restore ? visible.length : items.length-visible.length})</summary>
    <button className="my-2 text-teal-300" disabled={busy} onClick={()=>{setRestore(!restore);select([]);}}>{restore?"返回历史":"查看回收站"}</button>
    <div className="max-h-60 overflow-y-auto">{visible.map(x=><label key={x.id} className="flex items-center gap-2 py-1">
      <input type="checkbox" checked={ids.includes(x.id)} disabled={busy} onChange={e=>select(e.target.checked?[...ids,x.id]:ids.filter(i=>i!==x.id))}/>
      <span className="truncate" title={x.id}>{x.title}</span></label>)}</div>
    <button className="my-2 rounded bg-slate-700 p-2 disabled:opacity-50" disabled={busy||!ids.length} onClick={async()=>{
      if(!restore && !window.confirm("移入回收站？可恢复，保留源文件和成片。"))return;
      setBusy(true);
      if(await bin.change(ids,restore)){if(!restore)onRemoved?.(ids);select([]);}
      setBusy(false);
    }}>{restore?"恢复所选":"删除所选"} ({ids.length})</button>
    <p role="status">{bin.message}</p>
  </details>;
}
