import React, { useState } from "react";
import { req } from "../api/client";
import { Asset, Take, base, isCurrent } from "../api/workbench";

const sceneTypes = {
  chinese_commercial_street: "白天商业街",
  old_residential_compound: "老旧居民区",
  ordinary_home_interior: "生活化室内",
  night_public_road: "夜晚街道",
  after_rain_city_street: "雨后街道",
  natural_landscape: "自然风景",
};
const input = "rounded bg-studio-bg border border-studio-border px-2 py-1 text-xs";

export function EnvironmentTypeSelect({value, change, optional = false}: {
  value: string; change: (type: string) => void; optional?: boolean;
}) {
  return <select aria-label={optional ? "导演环境美术类型" : "资产场景类型"} className={input} value={value} onChange={e=>change(e.target.value)}>
    <option value="">{optional ? "沿用普通导演流程" : "选择场景类型"}</option>
    {Object.entries(sceneTypes).map(([key,label])=><option value={key} key={key}>{label}</option>)}
  </select>;
}

type DirectorItem = {id: string; name: string};
type SceneRecord = {
  environment: {scene_type: string};
  continuity_anchor: string;
  plate: {id: string};
  portraits: Record<string,{id: string}>;
  props: Record<string,{id: string}>;
};
export function EnvironmentScene({pid, scene, cast, props, preferredType, takes, onStatus}: {
  pid: string; scene: DirectorItem; cast: DirectorItem[]; props: DirectorItem[];
  preferredType: string; takes: Take[]; onStatus: (text:string)=>void;
}) {
  const [type,setType]=useState(preferredType);
  const [plate,setPlate]=useState("");
  const [anchor,setAnchor]=useState("");
  const [portraits,setPortraits]=useState<Record<string,string>>({});
  const [propIds,setPropIds]=useState<Record<string,string>>({});
  const [images,setImages]=useState<Asset[]>([]);
  const [busy,setBusy]=useState(false);
  async function load() {
    try {
      const [assets,scenes]=await Promise.all([req<Asset[]>(base(pid)+"/assets"),
        req<Record<string,SceneRecord>>(base(pid)+"/environment-scenes")]);
      if(!isCurrent(pid))return;
      setImages(assets.filter(a=>a.kind==="image" && a.license));
      const saved=scenes[scene.id];
      if(!saved)return;
      setType(saved.environment.scene_type);setAnchor(saved.continuity_anchor);setPlate(saved.plate.id);
      setPortraits(Object.fromEntries(Object.entries(saved.portraits).map(([id,row])=>[id,row.id])));
      setPropIds(Object.fromEntries(Object.entries(saved.props).map(([id,row])=>[id,row.id])));
    } catch(e) { if(isCurrent(pid))onStatus(String(e)); }
  }
  async function save() {
    setBusy(true);
    try {
      const selected=(ids:Record<string,string>,group:DirectorItem[])=>Object.fromEntries(
        group.filter(item=>ids[item.id]).map(item=>[item.id,ids[item.id]]));
      await req(base(pid)+"/environment-scenes/"+encodeURIComponent(scene.id),{
        method:"PUT",body:JSON.stringify({scene_type:type,plate_id:plate,continuity_anchor:anchor,
          portrait_ids:selected(portraits,cast),prop_ids:selected(propIds,props)}),
      });
      if(isCurrent(pid))onStatus(`${scene.name} 环境母板已采用。请生成新镜头并完成联合审片。`);
    } catch(e) { if(isCurrent(pid))onStatus(`场景绑定失败 · ${String(e)}`); }
    finally {setBusy(false);}
  }
  const selectImage=(label:string,target:string,value:string,change:(id:string)=>void)=><label className="flex gap-2 items-center text-xs">
    {label}<select className={input} aria-label={label} value={value} onChange={e=>change(e.target.value)}>
      <option value="">未绑定</option>
      {takes.filter(t=>t.kind==="keyframe"&&t.shot_id===target).map(t=><option value={t.take_id} key={t.take_id}>生成图 · {t.take_id.slice(0,8)}</option>)}
      {images.map(a=><option value={a.id} key={a.id}>{a.name}</option>)}
    </select>
  </label>;
  return <details onToggle={e=>{if(e.currentTarget.open)void load();}} className="rounded border border-studio-border p-2 space-y-2">
    <summary className="text-xs cursor-pointer">场景母板与连续性 · {scene.name}</summary>
    <EnvironmentTypeSelect value={type} change={setType}/>
    {selectImage(`${scene.id} 空场景母板`,scene.id,plate,setPlate)}
    {cast.map(item=><React.Fragment key={item.id}>{selectImage(`${item.name} 身份图`,item.id,portraits[item.id]||"",
      id=>setPortraits(old=>({...old,[item.id]:id})))}</React.Fragment>)}
    {props.map(item=><React.Fragment key={item.id}>{selectImage(`${item.name} 道具图（可选）`,item.id,propIds[item.id]||"",
      id=>setPropIds(old=>({...old,[item.id]:id})))}</React.Fragment>)}
    <input className={input+" w-full"} aria-label="场景连续性锚点" placeholder="说明门窗、道路、光源和固定物体的相对位置（至少 12 字）"
      value={anchor} onChange={e=>setAnchor(e.target.value)} maxLength={1600}/>
    <button className={input} disabled={busy||!type||!plate||anchor.trim().length<12||cast.some(item=>!portraits[item.id])}
      onClick={()=>void save()}>确认母板与参考图</button>
    <p className="text-[10px] text-studio-muted">采用后走 Ref2VA 多参考条件，不强制首帧。景深是提示词意图；旧镜头不能代替重拍和审片。</p>
  </details>;
}
