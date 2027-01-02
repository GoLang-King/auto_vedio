type Row = [label: string, value: unknown];

function formatted(value: unknown): string {
  if (typeof value === "string") return value || "—";
  if (typeof value === "number") return Number.isFinite(value) ? String(value) : "—";
  if (typeof value === "boolean") return value ? "是" : "否";
  if (Array.isArray(value)) return value.filter(item => typeof item === "string").join("、") || `${value.length} 项`;
  return "—";
}

export function DiagnosticRows({ rows }: { rows: Row[] }) {
  return (
    <dl className="grid grid-cols-[minmax(5em,auto)_minmax(0,1fr)] gap-x-3 gap-y-1 rounded border border-studio-border bg-studio-bg p-2 text-xs">
      {rows.map(([label, value]) => (
        <div className="contents" key={label}>
          <dt className="text-studio-muted">{label}</dt>
          <dd className="break-words">{formatted(value)}</dd>
        </div>
      ))}
    </dl>
  );
}

export function IncrementalSummary({ proof }: { proof: Record<string, any> }) {
  const delta = proof.delta_requests || {};
  return (
    <div data-testid="incremental-proof-box" className="space-y-2">
      <DiagnosticRows rows={[
        ["重新执行节点", proof.executed_nodes],
        ["复用缓存节点", proof.cached_nodes],
        ["新增配音请求", delta.tts_requests],
        ["新增镜头渲染", delta.shot_render_requests],
        ["新增合成请求", delta.composite_requests],
        ["变更前成片摘要", proof.before_master_sha256],
        ["变更后成片摘要", proof.after_master_sha256],
      ]} />
    </div>
  );
}
