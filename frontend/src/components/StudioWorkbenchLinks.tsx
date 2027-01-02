import { navigateApp, workbenchPath } from "../studioRoutes";
import type { WorkbenchId } from "../types/studio";

const entries: { id: WorkbenchId; label: string; description: string }[] = [
  { id: "novel", label: "小说工作台", description: "管理旧小说项目，审定分镜与逐镜生成" },
  { id: "materials", label: "本地素材剪辑", description: "上传并采用本地素材，编辑时间轴和导出" },
  { id: "production", label: "参考素材生成", description: "使用自有参考资产创建原创镜头" },
];

export function StudioWorkbenchLinks() {
  return (
    <nav aria-label="专项工作台" className="space-y-1 border-t border-studio-border pt-3">
      <h2 className="px-2 text-[11px] font-semibold text-studio-muted">专项工作台</h2>
      {entries.map(({ id, label, description }) => (
        <a key={id} href={workbenchPath(id)} title={description} data-testid={`studio-workbench-${id}`}
          className="block rounded px-2 py-2 text-studio-text hover:bg-studio-elevated"
          onClick={event => {
            if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
            event.preventDefault();
            navigateApp(workbenchPath(id));
          }}>
          {label}
        </a>
      ))}
    </nav>
  );
}
