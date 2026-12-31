export const platforms = [["douyin","抖音"],["bilibili","B站"],["youtube","YouTube"]];
export const providerIds = platforms.map(([id]) => id);
export function readSelection(key:string): string[] {
  try {
    const raw = JSON.parse(localStorage.getItem(key) ?? "null");
    if (Array.isArray(raw)) {
      const kept = providerIds.filter(id => raw.includes(id));
      if (!raw.length || kept.length) return kept;
    }
  } catch { /* recover from stale browser data */ }
  return [...providerIds];
}
export function queryText(input: string) {
  return input.match(/https?:\/\/[^\s，。！、]+/i)?.[0] || input.trim();
}
export function previewFailure(video: HTMLVideoElement, notify:(s:string)=>void) {
  notify("视频加载失败，请检查平台登录状态或网络。可先点「仅下载」，下载完成后播放本地副本。错误码 " + (video.error?.code ?? "未知"));
}
