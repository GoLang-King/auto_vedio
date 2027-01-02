import { Component, type ReactNode } from "react";

export class WorkspaceErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  componentDidCatch(error: Error) {
    console.error("StoryVision UI render error", error);
  }
  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <main role="alert" className="m-6 space-y-3 rounded border border-studio-border bg-studio-panel p-5 text-studio-text">
        <h1>工作台暂时无法显示</h1>
        <p>可以重新加载页面。已保存在服务器上的项目不会被删除。</p>
        <button type="button" className="rounded border px-3 py-1" onClick={() => window.location.reload()}>
          重新加载
        </button>
        <a className="ms-3 underline" href="/studio">返回工作室</a>
      </main>
    );
  }
}
