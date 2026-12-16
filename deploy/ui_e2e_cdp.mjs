// 真实浏览器 UI 自动化（Chrome CDP，无第三方依赖）：从工作台页面点击完成
// 直接提示词 → 创建分镜/提示词 → 关键帧 → 逐镜视频 → 导出，并保存截图与证据。
import fs from "node:fs";

const CDP = "http://127.0.0.1:9333";
const APP = "http://127.0.0.1:8767/";
const LOG = [];
const log = (m) => { const l = `[${new Date().toISOString().slice(11,19)}] ${m}`; console.log(l); LOG.push(l); };
const sleep = (ms) => new Promise(r => setTimeout(r, ms));

const targets = await (await fetch(CDP + "/json/list")).json();
const page = targets.find(t => t.type === "page");
if (!page) throw new Error("no page target");
const ws = new WebSocket(page.webSocketDebuggerUrl);
let seq = 0; const pending = new Map();
ws.addEventListener("message", ev => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) {
    const { resolve, reject } = pending.get(msg.id); pending.delete(msg.id);
    msg.error ? reject(new Error(JSON.stringify(msg.error))) : resolve(msg.result);
  }
});
await new Promise((res, rej) => { ws.addEventListener("open", res); ws.addEventListener("error", rej); });
const send = (method, params={}) => new Promise((resolve, reject) => {
  const id = ++seq; pending.set(id, {resolve, reject}); ws.send(JSON.stringify({id, method, params}));
});
async function ev(expression) {
  const r = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error("JS exception: " + JSON.stringify(r.exceptionDetails).slice(0, 500));
  return r.result?.value;
}
async function shot(name) {
  const r = await send("Page.captureScreenshot", { format: "png" });
  fs.writeFileSync(`/home/user/projects/pyproject/auto_vedio/deploy/logs/${name}`, Buffer.from(r.data, "base64"));
}
async function waitFor(jsExpr, label, timeoutMs) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    if (await ev(jsExpr)) return true;
    await sleep(1500);
  }
  throw new Error(`timeout waiting for ${label} (${timeoutMs}ms)`);
}
const prompt = "A single continuous cinematic shot: a white paper boat drifts slowly across calm dark water while soft window light sweeps over its folded paper hull; subtle camera push-in, 35mm film still, no people, no text.";

await send("Page.enable"); await send("Runtime.enable");
await send("Page.navigate", { url: APP });
await waitFor(`document.readyState === 'complete'`, "page load", 15000);
log("page loaded: " + await ev(`document.title`));
await waitFor(`document.getElementById('inf-badge')?.textContent === 'READY'`, "panel READY", 20000);
log("panel READY: " + await ev(`document.getElementById('inf-service').textContent + ' | ' + document.getElementById('inf-gpu').textContent + ' | adapter=' + document.getElementById('inf-adapter').textContent`));
await shot("ui_01_ready.png");

await ev(`document.getElementById('mode-prompt').click()`);
await ev(`(()=>{document.getElementById('title').value='UI 自动化验收：纸船与窗光';document.getElementById('prompt').value=${JSON.stringify(prompt)};return true})()`);
log("filled prompt UI");
await ev(`document.getElementById('plan').click()`);
log("clicked 创建/进入镜头预览");
await waitFor(`!document.getElementById('frames').hidden`, "frames button visible", 60000);
await shot("ui_02_prompts_ready.png");
log("status after plan: " + await ev(`document.getElementById('novel-status').textContent`));

await ev(`document.getElementById('frames').click()`);
log("clicked 生成关键帧");
const tKf = Date.now();
await waitFor(`!document.getElementById('clips').hidden`, "clips button visible (keyframes done)", 240000);
log(`keyframes done in ${((Date.now()-tKf)/1000).toFixed(1)}s`);
await waitFor(`!!document.querySelector('#director .assets img')`, "keyframe image in DOM", 10000);
await shot("ui_03_keyframes_ready.png");

await ev(`document.getElementById('clips').click()`);
log("clicked 生成逐镜视频");
const tClips = Date.now();
await waitFor(`!document.getElementById('export').hidden`, "export button visible (clips done)", 300000);
log(`clips done in ${((Date.now()-tClips)/1000).toFixed(1)}s`);
await waitFor(`!!document.querySelector('#director .assets video')`, "clip video preview in DOM", 10000);
await shot("ui_04_clips_ready.png");

await ev(`document.getElementById('export').click()`);
log("clicked 剪辑导出");
const tExp = Date.now();
await waitFor(`!!document.querySelector('#delivery video')`, "final video preview in DOM", 240000);
log(`export done in ${((Date.now()-tExp)/1000).toFixed(1)}s`);
await sleep(1500);
await shot("ui_05_final_ready.png");

const info = await ev(`(async()=>{
  const v=document.querySelector('#delivery video');
  let duration=null, readyState=null;
  if(v){ if(!v.paused) v.pause(); duration=v.duration; readyState=v.readyState; }
  const d=await (await fetch('/api/studio/'+new URLSearchParams(location.search).get('task'))).json();
  return {url: location.href, task_id: new URLSearchParams(location.search).get('task'), status: d.status,
    report_final: d.report?.final, qc: d.report?.qc, clips: d.clips, warnings: d.warnings,
    video_src: v?.currentSrc || v?.src || null, video_duration: duration, video_readyState: readyState,
    panel: {badge:document.getElementById('inf-badge').textContent,
            gpu:document.getElementById('inf-gpu').textContent,
            last:document.getElementById('inf-last').textContent,
            task:document.getElementById('inf-task').textContent}};
})()`);
log("FINAL_INFO " + JSON.stringify(info));
fs.writeFileSync("/home/user/projects/pyproject/auto_vedio/deploy/logs/ui_e2e_evidence.json",
  JSON.stringify({ ...info, log: LOG, screenshots: ["ui_01_ready.png","ui_02_prompts_ready.png","ui_03_keyframes_ready.png","ui_04_clips_ready.png","ui_05_final_ready.png"] }, null, 2), "utf8");
fs.writeFileSync("/home/user/projects/pyproject/auto_vedio/deploy/logs/ui_e2e.log", LOG.join("\n") + "\n", "utf8");
await send("Browser.close").catch(()=>{});
ws.close();
