import {useEffect, useState} from "react";
import {req} from "../api/client";
import {action, Asset, base, isCurrent} from "../api/workbench";

type Track = "dialogue" | "ambience" | "foley";
interface SoundEvent {
  shot_id: string;
  take_id: string;
  start_s: number;
  end_s: number;
  observation: string;
  track: Track;
  recipe: string;
  speaker_id: string;
  text: string;
  rate_pct: number;
  pitch_hz: number;
  emotion?: string;
}
interface Clip {shot_id: string; take_id: string; in_s: number; out_s?: number}
interface Props {
  projectId: string;
  clips: Clip[];
  characters: Array<{id: string; name: string}>;
  bibleShots?: Array<Record<string, any>>;
  music: Asset[];
  initialMusicId: string;
  saveEdit: () => Promise<unknown>;
  onAdopt: (assetId: string) => void;
  onStatus: (message: string) => void;
}
const field = "bg-studio-bg border border-studio-border rounded px-2 py-1 text-xs";
const recipes = {
  ambience: ["wind", "rain", "water", "room", "ocean", "creek", "birds", "train", "engine", "crackle"],
  foley: ["comedy_pop", "comedy_boing", "comedy_whoosh", "comedy_boom", "comedy_scratch", "comedy_rimshot", "sizzle_bbq", "footsteps", "door", "gear", "paper", "bell", "glass", "breath", "heartbeat", "water", "thunder"],
};
const labels: Record<string, string> = {dialogue: "对白", ambience: "环境音", foley: "拟音", music: "配乐"};

export function SoundTimeline({projectId, clips, characters, bibleShots, music, initialMusicId, saveEdit, onAdopt, onStatus}: Props) {
  const [events, setEvents] = useState<SoundEvent[]>([]);
  const [mood, setMood] = useState("none");
  const [sourceMusicId, setSourceMusicId] = useState(initialMusicId);
  const [style, setStyle] = useState("realistic_cinema");
  const [gains, setGains] = useState({dialogue_db: 0, ambience_db: -16, foley_db: -12, music_db: -14});
  const [production, setProduction] = useState<any>(null);
  const [tracks, setTracks] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [voices, setVoices] = useState<Record<string, string>>({});
  const [voiceChoices, setVoiceChoices] = useState<string[]>([]);

  async function refresh() {
    const data = await req<any>(`${base(projectId)}/sound`);
    if (!isCurrent(projectId)) return;
    setProduction(data.production);
    setVoiceChoices(data.voice_choices || []);
    setVoices(data.production?.sound_manifest.voice_map || {});
    setTracks(data.tracks || {});
    if (data.production) {
      const manifest = data.production.sound_manifest;
      const settings = data.production.production_settings || {
        style: manifest.style, mood: manifest.music.mood, ...manifest.gains,
        music_id: data.source_music_id || "",
      };
      setMood(settings.mood);
      setStyle(settings.style);
      setSourceMusicId(settings.music_id || "");
      setGains({dialogue_db: settings.dialogue_db, ambience_db: settings.ambience_db,
        foley_db: settings.foley_db, music_db: settings.music_db});
      setEvents(data.production.observed_plan.events.map((event: SoundEvent) => ({
        shot_id: event.shot_id, take_id: event.take_id, start_s: event.start_s, end_s: event.end_s,
        observation: event.observation, track: event.track, recipe: event.recipe,
        speaker_id: event.speaker_id, text: event.text,
        rate_pct: event.rate_pct || 0, pitch_hz: event.pitch_hz || 0, emotion: event.emotion || "calm",
      })));
    }
  }
  useEffect(() => {
    setEvents([]);
    setProduction(null);
    setTracks({});
    setBusy(false);
    if (projectId) refresh().catch(error => {
      if (isCurrent(projectId)) onStatus(String(error));
    });
  }, [projectId]);

  useEffect(() => {
    if (!production) setSourceMusicId(initialMusicId);
  }, [initialMusicId, production]);

  function autofillFromDirector() {
    const validClips = clips.filter(c => c.take_id);
    if (!validClips.length) {
      onStatus("请先完成各镜头视频生成并采用，再一键导入导演分镜对白与动作拟音。");
      return;
    }
    const built: SoundEvent[] = [];
    for (const clip of validClips) {
      const bShot = (bibleShots || []).find(s => s.shot_id === clip.shot_id) || {};
      const meta = bShot.v152_meta || {};
      const dur = (clip.out_s ?? bShot.duration ?? 3.5) - clip.in_s;
      const dlg = String(meta.dialogue || "").trim();
      const spk = String(meta.speaker_id || characters[0]?.id || "NARRATOR");
      if (dlg && spk !== "NONE") {
        built.push({
          shot_id: clip.shot_id,
          take_id: clip.take_id,
          start_s: clip.in_s + 0.08,
          end_s: Math.max(clip.in_s + 0.6, clip.in_s + dur - 0.08),
          observation: `${meta.action_process || bShot.visual || "角色开口说话"}`,
          track: "dialogue",
          recipe: "",
          speaker_id: characters.some(c => c.id === spk) ? spk : (characters[0]?.id || "NARRATOR"),
          text: dlg,
          rate_pct: 0,
          pitch_hz: 0,
          emotion: meta.emotion_to || "calm",
        });
      }
      const sfx = String(meta.sfx_cue || "").trim();
      if (sfx && recipes.foley.includes(sfx)) {
        built.push({
          shot_id: clip.shot_id,
          take_id: clip.take_id,
          start_s: clip.in_s,
          end_s: Math.min(clip.in_s + dur, clip.in_s + 0.6),
          observation: `${meta.sfx_trigger_action || "喜剧动作卡点音效"}`,
          track: "foley",
          recipe: sfx,
          speaker_id: "",
          text: "",
          rate_pct: 0,
          pitch_hz: 0,
        });
      }
    }
    if (!built.length) {
      onStatus("当前分镜中未提取到对白，请手动点击『添加对白事件』填写。");
      return;
    }
    setEvents(built);
    onStatus(`已从导演分镜导入 ${built.length} 条对白与动作拟音事件（将调用 ChatTTS 神经网络情绪配音）。`);
  }
  function addEvent(track: Track) {
    const clip = clips.find(item => item.take_id);
    if (!clip) {
      onStatus("先采用真实视频，并设置镜头入出点，再观察画面添加声音事件。");
      return;
    }
    setEvents([...events, {
      shot_id: clip.shot_id, take_id: clip.take_id, start_s: clip.in_s,
      end_s: clip.out_s ?? clip.in_s + 1, observation: "", track,
      recipe: track === "ambience" ? "room" : track === "foley" ? "paper" : "",
      speaker_id: track === "dialogue" ? characters[0]?.id || "NARRATOR" : "", text: "",
      rate_pct: 0, pitch_hz: 0,
    }]);
  }
  function update(index: number, changes: Partial<SoundEvent>) {
    setEvents(events.map((event, position) => position === index ? {...event, ...changes} : event));
  }
  async function produce() {
    setBusy(true);
    try {
      await saveEdit();
      const result = await action(projectId, "/sound", {events, mood, style, music_id: sourceMusicId, voices: Object.fromEntries(Object.entries(voices).filter(([, voice]) => voice)), ...gains}, job => {
        if (isCurrent(projectId)) onStatus(`声音工程 ${job.status}，正在处理实际采用时间轴`);
      });
      if (isCurrent(projectId)) {
        await refresh();
        onAdopt(result.mix_asset.id);
        onStatus("声音工程已绑定采用镜头，可逐轨试听并导出。请复核音画时序、对白与听感。");
      }
    } catch (error) {
      if (isCurrent(projectId)) onStatus(`声音制作失败 · ${String(error)}`);
    } finally {
      if (isCurrent(projectId)) setBusy(false);
    }
  }
  return <section aria-label="画面事件声音工程" className="border border-studio-border rounded p-2 space-y-2 text-xs">
    <b>画面事件声音工程</b>
    <p>观察采用镜头后填写事件。起止秒为源镜头时间，混音按剪辑入出点对齐。当前口型同步未应用。</p>
    <div className="flex flex-wrap gap-2">
      <button className="rounded bg-studio-emerald/20 border border-studio-emerald/40 text-studio-emerald px-2 py-1 text-xs" data-testid="autofill-chattts-events" onClick={autofillFromDirector}>一键导入导演台词与动作拟音（ChatTTS）</button>
      {(["dialogue", "ambience", "foley"] as Track[]).map(track => <button key={track} className={field} onClick={() => addEvent(track)}>添加{labels[track]}事件</button>)}
      <label>画面类型 <select aria-label="声音画面类型" className={field} value={style} onChange={event => setStyle(event.target.value)}>
        <option value="realistic_cinema">真人电影 / 写实CGI</option><option value="handdrawn_anime">二维动画</option><option value="natural_landscape">自然风景</option>
      </select></label>
      <label>声音工程配乐 <select aria-label="声音工程配乐" className={field} value={sourceMusicId} onChange={event => setSourceMusicId(event.target.value)}>
        <option value="">不选外部配乐</option>{music.map(asset => <option key={asset.id} value={asset.id}>{asset.name}</option>)}
      </select></label>
      <label>配乐模式 <select aria-label="配乐情绪" className={field} value={mood} onChange={event => setMood(event.target.value)}>
        <option value="none">不添加慢歌 BGM（短视频喜剧推荐）</option><option value="warm">温暖明朗</option><option value="nostalgia">怀旧抒情</option><option value="lonely">克制孤独</option><option value="hope">希望开阔</option><option value="tense">悬疑紧张</option>
      </select></label>
    </div>
    <div className="flex flex-wrap gap-2">
      {[{id: "NARRATOR", name: "旁白"}, ...characters].map(character => <label key={character.id}>{character.name}声线 <select aria-label={`${character.name}声线`} className={field} value={voices[character.id] || ""} onChange={event => setVoices({...voices, [character.id]: event.target.value})}>
        <option value="">按角色描述自动分配</option>{voiceChoices.map(voice => <option key={voice} value={voice}>{voice}</option>)}
      </select></label>)}
    </div>
    {events.map((event, index) => <div key={index} className="border border-studio-border rounded p-2 space-y-1" aria-label={`声音事件${index + 1}`}>
      <div className="flex flex-wrap gap-2 items-center">
        <b>{labels[event.track]}</b>
        <select aria-label={`事件${index + 1}镜头版本`} className={field} value={event.take_id} onChange={change => {
          const clip = clips.find(item => item.take_id === change.target.value);
          if (clip) update(index, {shot_id: clip.shot_id, take_id: clip.take_id, start_s: clip.in_s, end_s: clip.out_s});
        }}><option value="">选择采用镜头</option>{clips.filter(clip => clip.take_id).map(clip => <option key={clip.shot_id} value={clip.take_id}>{clip.shot_id} · {clip.take_id.slice(0, 8)}</option>)}</select>
        <label>起点秒 <input aria-label={`事件${index + 1}起点秒`} className={field + " w-20"} type="number" min={0} step={0.1} value={event.start_s} onChange={change => update(index, {start_s: Number(change.target.value)})}/></label>
        <label>终点秒 <input aria-label={`事件${index + 1}终点秒`} className={field + " w-20"} type="number" min={0} step={0.1} value={event.end_s} onChange={change => update(index, {end_s: Number(change.target.value)})}/></label>
        {event.track === "dialogue" ? <select aria-label={`事件${index + 1}角色`} className={field} value={event.speaker_id} onChange={change => update(index, {speaker_id: change.target.value})}>
          <option value="NARRATOR">旁白</option>{characters.map(character => <option key={character.id} value={character.id}>{character.name}</option>)}
        </select> : <select aria-label={`事件${index + 1}声音配方`} className={field} value={event.recipe} onChange={change => update(index, {recipe: change.target.value})}>
          {recipes[event.track].map(recipe => <option key={recipe} value={recipe}>{recipe}</option>)}
        </select>}
        <button className={field} onClick={() => setEvents(events.filter((_, position) => position !== index))}>删除事件</button>
      </div>
      <input aria-label={`事件${index + 1}画面观察`} className={field + " w-full"} placeholder="描述实际可见的动作、场景或发声依据" value={event.observation} onChange={change => update(index, {observation: change.target.value})}/>
      {event.track === "dialogue" && <div className="flex flex-wrap gap-2 items-center">
        <label>情绪演绎 <select aria-label={`事件${index + 1}情绪`} className={field} value={event.emotion || "calm"} onChange={change => update(index, {emotion: change.target.value})}>
          <option value="calm">平静</option><option value="angry">愤怒</option><option value="sarcastic">嘲讽</option><option value="guilty">心虚</option><option value="aggrieved">委屈</option><option value="surprised">惊讶</option><option value="impatient">不耐烦</option><option value="excited">激动</option>
        </select></label>
        <label>语速微调 % <input aria-label={`事件${index + 1}语速变化`} type="number" min={-50} max={100} className={field + " w-20"} value={event.rate_pct} onChange={change => update(index, {rate_pct: Number(change.target.value)})}/></label>
        <label>音高微调 Hz <input aria-label={`事件${index + 1}音高变化`} type="number" min={-50} max={50} className={field + " w-20"} value={event.pitch_hz} onChange={change => update(index, {pitch_hz: Number(change.target.value)})}/></label>
      </div>}
      {event.track === "dialogue" && <input aria-label={`事件${index + 1}对白文本`} className={field + " w-full"} placeholder="实际对白或旁白文本" value={event.text} onChange={change => update(index, {text: change.target.value})}/>}
    </div>)}
    <div className="flex flex-wrap gap-2">
      {Object.entries(gains).map(([key, value]) => <label key={key}>{labels[key.replace("_db", "")]} dB <input aria-label={`${labels[key.replace("_db", "")]}增益dB`} className={field + " w-20"} type="number" min={-60} max={12} value={value} onChange={event => setGains({...gains, [key]: Number(event.target.value)})}/></label>)}
      <button className={field} data-testid="produce-project-sound" disabled={busy || !events.length} onClick={produce}>{busy ? "声音工程处理中…" : "生成、试听并采用混音"}</button>
    </div>
    {production && <div className="space-y-1">
      {Object.entries(tracks).filter(([track]) => track !== "subtitles").map(([track, url]) => <label key={track} className="block">{labels[track]}分轨<audio aria-label={`${labels[track]}分轨试听`} controls src={url} className="h-8 w-full"/></label>)}
      <label className="block">完整混音<audio aria-label="完整混音试听" controls src={production.mix_asset.url} className="h-8 w-full"/></label>
      <button className={field} onClick={() => onAdopt(production.mix_asset.id)}>采用此混音进入成片</button>
      {tracks.subtitles && <a className={field} href={tracks.subtitles} download>下载对白字幕</a>}
    </div>}
  </section>;
}
