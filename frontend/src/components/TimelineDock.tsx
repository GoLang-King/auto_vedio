import React from "react";
import { RefreshCw } from "lucide-react";
import { useWorkbenchStore } from "../store/useWorkbenchStore";

export const TimelineDock: React.FC = () => {
  const {
    promptTimeline,
    selectedFrame,
    selectedShotId,
    setSelectedFrame,
    setSelectedShotId,
    setField,
  } = useWorkbenchStore();

  const shots = promptTimeline?.state.shots || [];
  const totalFrames = shots.reduce((acc, s) => acc + s.frame_count, 0);
  const fps = promptTimeline?.fps || 24;

  return (
    <section
      aria-label="专业提示词多轨时间轴"
      className="h-44 border-t border-studio-border bg-studio-panel flex flex-col shrink-0"
    >
      <div className="h-8 px-3 border-b border-studio-border flex items-center justify-between text-[11px] font-mono">
        <div className="flex items-center gap-3">
          <span className="text-studio-text font-semibold">TIMELINE</span>
          <span className="text-studio-accent">
            FRAME {selectedFrame} / {Math.max(0, totalFrames - 1)}
          </span>
          <span className="text-studio-muted">
            {(selectedFrame / fps).toFixed(2)}s @ {fps}fps
          </span>
        </div>
        <div className="flex items-center gap-2">
          <input
            type="range"
            aria-label="逐帧时间轴定位"
            min={0}
            max={Math.max(0, totalFrames - 1)}
            value={Math.min(selectedFrame, Math.max(0, totalFrames - 1))}
            onChange={(e) => {
              const f = Number(e.target.value);
              setSelectedFrame(f);
              const hit = shots.find((s) => f >= s.start_frame && f <= s.end_frame);
              if (hit) setSelectedShotId(hit.shot_id);
            }}
            className="w-48 accent-studio-accent"
          />
        </div>
      </div>

      <div className="flex-1 overflow-x-auto overflow-y-hidden p-2.5 flex items-stretch gap-2">
        {shots.length === 0 ? (
          <div className="w-full h-full rounded border border-dashed border-studio-border flex items-center justify-center text-xs text-studio-muted">
            时间轴空闲 — 编译分镜或导入反向分镜后，将在此显示镜头轨、时间区间轨与关键帧锚点
          </div>
        ) : (
          shots.map((shot) => {
            const active = shot.shot_id === selectedShotId;
            return (
              <div
                key={shot.shot_id}
                onClick={() => {
                  setSelectedShotId(shot.shot_id);
                  setSelectedFrame(shot.start_frame);
                }}
                className={`min-w-[220px] flex-1 rounded border p-2 cursor-pointer flex flex-col justify-between transition-colors ${
                  active
                    ? "bg-studio-accent/15 border-studio-accent"
                    : "bg-studio-bg border-studio-border hover:border-studio-muted"
                }`}
              >
                <div className="flex items-center justify-between text-[11px] font-mono">
                  <span className="text-studio-text font-semibold">
                    {shot.shot_id} · {shot.shot_size}
                  </span>
                  <span className="text-studio-muted">
                    F{shot.start_frame}-{shot.end_frame} ({shot.duration_s}s)
                  </span>
                </div>
                <div className="text-[11px] text-studio-muted truncate my-1">
                  {shot.director_note}
                </div>
                <div className="flex items-center justify-between gap-1">
                  <div className="flex items-center gap-1">
                    {shot.intervals.map((iv) => (
                      <span
                        key={iv.interval_id}
                        className="px-1.5 py-0.5 rounded bg-studio-elevated text-[10px] font-mono text-studio-text/80"
                        title={iv.prompt}
                      >
                        {iv.start_s}-{iv.end_s}s
                      </span>
                    ))}
                  </div>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      setField("statusBanner", `已排队独立重生成镜头 ${shot.shot_id}（其余镜头不受影响）`);
                    }}
                    className="p-1 rounded bg-studio-elevated hover:bg-studio-accent text-studio-text"
                    title="独立重新生成此镜头"
                  >
                    <RefreshCw className="w-3 h-3" />
                  </button>
                </div>
              </div>
            );
          })
        )}
      </div>
    </section>
  );
};
