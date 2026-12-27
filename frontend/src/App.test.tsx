import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import App from "./App";
import { AssetSidebar } from "./components/AssetSidebar";
import { useWorkbenchStore } from "./store/useWorkbenchStore";

const mockFetch = vi.fn();

function renderApp() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <App />
    </QueryClientProvider>,
  );
}

describe("StoryVision V11.4 专业影视三工作台", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", mockFetch);
    mockFetch.mockImplementation((url: string, init?: RequestInit) => {
      if (url.includes("/api/skills")) {
        return Promise.resolve(
          new Response(JSON.stringify({ count: 23, skills: [{ skill_id: "directing", title_zh: "导演系统", category: "direction", version: "1.0.0", stages: ["director"], model_targets: ["ref2va"], upstream_reference: "builtin", security_reviewed: true }], recent_invocations: [] })),
        );
      }
      if (url.includes("/api/v114/engine")) {
        return Promise.resolve(new Response(JSON.stringify({ active_checkpoint: "minimax-h3-ref2va-int4" })));
      }
      if (url.includes("/api/tasks")) {
        return Promise.resolve(new Response(JSON.stringify([])));
      }
      if (url.includes("/reset") && init?.method === "POST") {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              workbench: "novel",
              session: { session_id: "sess_novel_fresh999", workbench: "novel", epoch: 2, status: "active" },
              invalidated_session_ids: ["sess_novel_old001"],
              preserved_projects: [],
              history_deleted: false,
            }),
          ),
        );
      }
      if (url.includes("/api/sessions/")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              session: { session_id: "sess_novel_old001", workbench: "novel", epoch: 1, status: "active" },
              events: [],
            }),
          ),
        );
      }
      return Promise.resolve(new Response(JSON.stringify({})));
    });
  });

  it("同时展示三个平级独立创作工作台，且彻底不存在「载入试拍小说」按钮", async () => {
    renderApp();
    expect(screen.getByTestId("tab-novel")).toBeInTheDocument();
    expect(screen.getByTestId("tab-materials")).toBeInTheDocument();
    expect(screen.getByTestId("tab-production")).toBeInTheDocument();
    expect(screen.queryByText(/载入试拍小说/)).not.toBeInTheDocument();
  });

  it("可在三个独立工作台之间自由切换并保留四档质量选择", () => {
    renderApp();
    fireEvent.click(screen.getByTestId("tab-materials"));
    expect(screen.getByTestId("workbench-materials")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("tab-production"));
    expect(screen.getByTestId("workbench-production")).toBeInTheDocument();
    const sel = screen.getByTestId("quality-tier-select") as HTMLSelectElement;
    fireEvent.change(sel, { target: { value: "2160p_enhanced" } });
    expect(sel.value).toBe("2160p_enhanced");
  });

  it("点击「重新开始」会清空草稿并切换为新 session_id", async () => {
    renderApp();
    fireEvent.click(screen.getByTestId("tab-novel"));
    const titleInput = screen.getByTestId("novel-title-input") as HTMLInputElement;
    fireEvent.change(titleInput, { target: { value: "旧项目A" } });
    expect(titleInput.value).toBe("旧项目A");

    fireEvent.click(screen.getByTestId("restart-workbench-btn"));
    await waitFor(() => {
      expect((screen.getByTestId("novel-title-input") as HTMLInputElement).value).toBe("");
      expect(screen.getByTestId("status-banner").textContent).toContain("sess_novel_fresh999");
    });
  });

  it("打开没有时间轴的历史剪辑项目并保留项目身份", async () => {
    const original = mockFetch.getMockImplementation()!;
    mockFetch.mockImplementation((url: string, init?: RequestInit) => {
      if (url.includes("projects?workbench=materials")) {
        return Promise.resolve(new Response(JSON.stringify([{project_id:"materials_existing",title:"待编排素材"}])));
      }
      if (url.endsWith("/api/prompts/materials_existing")) {
        return Promise.resolve(new Response(JSON.stringify({detail:"尚无时间轴"}), {status:404}));
      }
      return original(url, init);
    });
    useWorkbenchStore.setState({activeWorkbench:"materials",activeProjectId:"",promptTimeline:null});
    render(<AssetSidebar tasks={[]} onSelectHistoryTask={()=>{}}/>);
    fireEvent.click(screen.getByRole("button",{name:"历史项目"}));
    fireEvent.click(await screen.findByRole("button",{name:"待编排素材"}));
    await waitFor(()=>{
      const state=useWorkbenchStore.getState();
      expect(state.activeProjectId).toBe("materials_existing");
      expect(state.promptTimeline).toBeNull();
      expect(state.materialTopic).toBe("待编排素材");
    });
  });
});
