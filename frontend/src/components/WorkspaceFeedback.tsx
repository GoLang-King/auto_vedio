import type { ReactNode } from "react";

export function WorkspaceFeedback({ busy, message, error, retry, children }: {
  busy?: boolean; message?: string; error?: string; retry?: () => void; children?: ReactNode;
}) {
  if (error) return (
    <div role="alert" className="rounded border border-studio-danger/50 bg-studio-panel p-3">
      {error} {retry && <button type="button" className="ml-2 underline" onClick={retry}>重新读取</button>}
    </div>
  );
  if (!busy && !message) return null;
  return (
    <div role="status" aria-live="polite" className="space-y-2 rounded border border-studio-border bg-studio-panel p-3">
      {message}
      {busy && children && <div aria-hidden="true">{children}</div>}
    </div>
  );
}
