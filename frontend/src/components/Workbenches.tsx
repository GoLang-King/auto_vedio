import React, { useState } from "react";
import { Play, Sparkles, Wand2 } from "lucide-react";
import { api } from "../api/client";
import { useWorkbenchStore } from "../store/useWorkbenchStore";

export const Workbenches: React.FC = () => {
  const {
    activeWorkbench,
    qualityTier,
    projectTitle,
    novelText,
    directorBrief,
    styleRoute,
    materialTopic,
    productionIdea,
    previewUrl,
    setField,
    setActiveProjectId,
    setPromptTimeline,
    setSelectedFrame,
    setSelectedShotId,
  } = useWorkbenchStore();

  const [compiling, setCompiling] = useState(false);

  const compilePlan = async (intent: string, label: string) => {
    if (!intent.trim()) {
      setField("statusBanner", "请先输入创作内容或题材描述");
      return;
    }
    setCompiling(true);
    try {
      const pid = `${activeWorkbench}_${Date.now().toString(36)}`;
      const tl = await api.buildPromptTimeline({
        project_id: pid,
        user_intent: intent.trim(),
        style: styleRoute,
        shots: [
          { shot_id: "S01", duration_s: 5.0, description: `${label} · 建立镜头与空间层次`, shot_size: "wide", camera: "slow dolly in" },
          { shot_id: "S02", duration_s: 5.0, description: `${label} · 主体动作与光影推进`, shot_size: "medium", camera: "calibrated tracking" },
          { shot_id: "S03", duration_s: 5.0, description: `${label} · 情绪收束与景深留白`, shot_size: "close-up", camera: "steady tripod" },
        ],
        engine: "ref2va",
        fps: 24,
      });
      setActiveProjectId(pid);
      setPromptTimeline(tl);
      setSelectedShotId("S01");
      setSelectedFrame(0);
      setField("statusBanner", `已通过 23 类影视 Skills 编译分层导演规划（${pid} · ${qualityTier}）`);
    } catch (ex) {
      setField("statusBanner", `编译失败: ${ex instanceof Error ? ex.message : "未知错误"}`);
    } finally {
      setCompiling(false);
    }
  };

  return (
    <main className="flex-1 min-w-0 flex flex-col overflow-hidden bg-studio-bg">
      {/* 大面积专业视频预览监视器 */}
      <div className="h-[44%] min-h-[200px] border-b border-studio-border p-3 flex flex-col bg-[#08090c]">
        <div className="flex items-center justify-between text-[11px] font-mono text-studio-muted mb-1.5">
          <span>PROGRAM MONITOR · BT.709 · {qualityTier.toUpperCase()}</span>
          <span>16:9 NATIVE PREVIEW</span>
        </div>
        <div className="flex-1 rounded bg-black border border-studio-border flex items-center justify-center overflow-hidden relative">
          {previewUrl ? (
            <video src={previewUrl} controls className="max-h-full max-w-full object-contain" />
          ) : (
            <div className="text-center space-y-1.5 px-6">
              <Play className="w-8 h-8 text-studio-muted/50 mx-auto" />
              <div className="text-xs text-studio-muted">
                专业成片监视器就绪 — 完成导演编译与生成后，在此逐帧检视高清/4K 成片
              </div>
            </div>
          )}
        </div>
      </div>

      {/* 三个独立平级创作工作台表单区 */}
      <div className="flex-1 overflow-y-auto p-4">
        {activeWorkbench === "novel" && (
          <div className="max-w-4xl mx-auto space-y-3" data-testid="workbench-novel">
            <div className="flex items-center justify-between">
              <h1 className="text-sm font-semibold text-studio-text">小说生成视频工作台</h1>
              <select
                value={styleRoute}
                onChange={(e) => setField("styleRoute", e.target.value)}
                className="h-8 rounded bg-studio-panel border border-studio-border px-2 text-xs text-studio-text"
              >
                <option value="realistic_cinema">现代都市真人电影</option>
                <option value="art_house_film">真人文艺电影</option>
                <option value="anime_2d">二维手绘动画</option>
                <option value="landscape_cinema">自然风景真实摄影</option>
              </select>
            </div>
            <input
              type="text"
              data-testid="novel-title-input"
              value={projectTitle}
              onChange={(e) => setField("projectTitle", e.target.value)}
              placeholder="片名（例如：晨雾海岸线）"
              className="w-full h-9 rounded bg-studio-panel border border-studio-border px-3 text-xs text-studio-text focus:outline-none focus:border-studio-accent"
            />
            <textarea
              rows={4}
              data-testid="novel-story-input"
              value={novelText}
              onChange={(e) => setField("novelText", e.target.value)}
              placeholder="输入原创小说正文或影视化脚本段落..."
              className="w-full rounded bg-studio-panel border border-studio-border p-3 text-xs text-studio-text focus:outline-none focus:border-studio-accent"
            />
            <textarea
              rows={2}
              value={directorBrief}
              onChange={(e) => setField("directorBrief", e.target.value)}
              placeholder="导演视觉规范（景别、运镜、色彩、材质、人物一致性约束）"
              className="w-full rounded bg-studio-panel border border-studio-border p-3 text-xs text-studio-text focus:outline-none focus:border-studio-accent"
            />
            <div className="flex items-center gap-2">
              <button
                type="button"
                data-testid="compile-director-btn"
                disabled={compiling}
                onClick={() => compilePlan(`${projectTitle} ${novelText} ${directorBrief}`, projectTitle || "小说短片")}
                className="h-9 px-4 rounded bg-studio-accent hover:bg-studio-accent/90 text-white text-xs font-medium flex items-center gap-1.5"
              >
                <Sparkles className="w-3.5 h-3.5" />
                {compiling ? "正在调用影视 Skills 编译..." : "编译导演分镜与提示词"}
              </button>
            </div>
          </div>
        )}

        {activeWorkbench === "materials" && (
          <div className="max-w-4xl mx-auto space-y-3" data-testid="workbench-materials">
            <h1 className="text-sm font-semibold text-studio-text">AI 自动剪辑工作台</h1>
            <input
              type="text"
              data-testid="materials-topic-input"
              value={materialTopic}
              onChange={(e) => setField("materialTopic", e.target.value)}
              placeholder="剪辑主题与叙事节奏（例如：雨后高山云海 60 秒自然风光剪辑）"
              className="w-full h-9 rounded bg-studio-panel border border-studio-border px-3 text-xs text-studio-text focus:outline-none focus:border-studio-accent"
            />
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={compiling}
                onClick={() => compilePlan(materialTopic, materialTopic || "自动剪辑成片")}
                className="h-9 px-4 rounded bg-studio-accent hover:bg-studio-accent/90 text-white text-xs font-medium flex items-center gap-1.5"
              >
                <Wand2 className="w-3.5 h-3.5" />
                生成剪辑分镜时间轴
              </button>
            </div>
          </div>
        )}

        {activeWorkbench === "production" && (
          <div className="max-w-4xl mx-auto space-y-3" data-testid="workbench-production">
            <h1 className="text-sm font-semibold text-studio-text">素材生成视频工作台</h1>
            <textarea
              rows={4}
              data-testid="production-idea-input"
              value={productionIdea}
              onChange={(e) => setField("productionIdea", e.target.value)}
              placeholder="输入创作构想，系统将结合视觉参考、人物/场景资产与反向分镜节奏生成多镜头高清成片..."
              className="w-full rounded bg-studio-panel border border-studio-border p-3 text-xs text-studio-text focus:outline-none focus:border-studio-accent"
            />
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={compiling}
                onClick={() => compilePlan(productionIdea, "素材驱动影视项目")}
                className="h-9 px-4 rounded bg-studio-accent hover:bg-studio-accent/90 text-white text-xs font-medium flex items-center gap-1.5"
              >
                <Sparkles className="w-3.5 h-3.5" />
                编译素材驱动分镜与资产绑定
              </button>
            </div>
          </div>
        )}
      </div>
    </main>
  );
};
