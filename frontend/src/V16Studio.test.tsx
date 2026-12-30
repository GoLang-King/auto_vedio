import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { EpisodeStudio } from "./components/EpisodeStudio";
import { MediaFinder } from "./components/MediaFinder";

const mockFetch = vi.fn();

describe("StoryVision V16.0 分页面导演工作台与纯下载中心", () => {
  beforeEach(() => {
    window.history.replaceState(null, "", "/studio");
    vi.stubGlobal("fetch", mockFetch);
    mockFetch.mockImplementation((url: string, init?: RequestInit) => {
      const method = (init?.method || "GET").toUpperCase();
      if (url.includes("/api/v16/episodes") && method === "GET") {
        return Promise.resolve(new Response(JSON.stringify([])));
      }
      if (url.includes("/api/v16/series")) {
        return Promise.resolve(
          new Response(
            JSON.stringify([
              {
                series_id: "xiaren_2d_series",
                title_zh: "虾仁沙雕二维剧情系列",
                version: 1,
                style_mode: "xiaren_2d",
                cast: [{ character_id: "XIAREN", name_zh: "虾仁" }],
                preferences: [],
              },
            ]),
          ),
        );
      }
      if (url.includes("/api/v16/enhancers")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              enhancers: [
                {
                  enhancer_id: "funasr_fa_zh",
                  title_zh: "FunASR 普通话强制对齐",
                  category: "mandarin_alignment",
                  enabled: true,
                  healthy: true,
                  license: "MIT",
                  fallback: "uniform",
                },
              ],
            }),
          ),
        );
      }
      if (url.includes("/api/v16/sources")) {
        return Promise.resolve(
          new Response(
            JSON.stringify([
              { provider_id: "douyin", label_zh: "抖音", kinds: ["video"], supports_keyword_search: true, supports_url_import: true, supports_direct_download: true, supports_asset_extraction: true, license_note: "需授权", key_configured: true, status: "ready" },
              { provider_id: "bilibili", label_zh: "B站", kinds: ["video"], supports_keyword_search: true, supports_url_import: true, supports_direct_download: true, supports_asset_extraction: true, license_note: "需授权", key_configured: true, status: "ready" },
              { provider_id: "youtube", label_zh: "YouTube", kinds: ["video"], supports_keyword_search: true, supports_url_import: true, supports_direct_download: true, supports_asset_extraction: true, license_note: "需授权", key_configured: true, status: "ready" },
            ]),
          ),
        );
      }
      if (url.includes("/api/v16/stats")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              v16_episodes: 0,
              legacy_workbench_projects: 0,
              inference_requests_total: 0,
              direct_download_jobs: 1,
              dag_runs: 0,
            }),
          ),
        );
      }
      if (url.includes("/api/v16/search")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              query: "双城之战",
              count: 1,
              results: [
                {
                  id: "bili_arcane_1",
                  title: "双城之战 Arcane 金克丝高燃剪辑",
                  provider: "bilibili",
                  url: "https://www.bilibili.com/video/BV1test",
                  page_url: "https://www.bilibili.com/video/BV1test",
                  kind: "video",
                  duration: 28,
                },
              ],
              providers: [{ provider_id: "bilibili", status: "ok", returned: 1 }],
              unselected_sources_zero_request_proof: [],
            }),
          ),
        );
      }
      if (url.includes("/api/v16/downloads") && init?.method === "POST") {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              download_id: "dl_test_001",
              status: "completed",
              bytes_downloaded: 1048576,
              total_bytes: 1048576,
              download_url: "/api/v16/downloads/dl_test_001/file",
              playable_verified: true,
              media_info: { width: 1280, height: 720, duration_s: 12.4 },
            }),
          ),
        );
      }
      return Promise.resolve(new Response(JSON.stringify({})));
    });
  });

  it("首页展示「说个故事」「只找素材或下载」「续做上集」三入口与六页目录", async () => {
    render(<EpisodeStudio />);
    expect(await screen.findByText("说个故事")).toBeInTheDocument();
    expect(screen.getByTestId("home-media-only-card")).toBeInTheDocument();
    expect(screen.getByText("续做上集")).toBeInTheDocument();
    expect(screen.getByTestId("nav-home")).toBeInTheDocument();
    expect(screen.getByTestId("nav-media")).toBeInTheDocument();
    expect(screen.getByTestId("nav-review")).toBeInTheDocument();
    expect(screen.getByTestId("nav-storyboard")).toBeInTheDocument();
    expect(screen.getByTestId("nav-timeline")).toBeInTheDocument();
    expect(screen.getByTestId("nav-workflow")).toBeInTheDocument();
  });

  it("素材中心支持「生产素材 / 视觉参考」共用来源勾选，且「仅下载」全程零建项目调用", async () => {
    render(<MediaFinder />);
    expect(await screen.findByTestId("entry-materials-btn")).toBeInTheDocument();
    expect(screen.getByTestId("entry-references-btn")).toBeInTheDocument();

    const input = screen.getByTestId("v16-search-input") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "双城之战" } });
    fireEvent.click(screen.getByTestId("v16-search-btn"));

    await screen.findByTestId("hit-card-0");
    fireEvent.click(screen.getAllByRole("button", { name: "仅下载" })[0]);

    await waitFor(() => {
      const calledUrls = mockFetch.mock.calls.map((c) => String(c[0]));
      expect(calledUrls.some((u) => u.includes("/api/v16/downloads"))).toBe(true);
      expect(calledUrls.some((u) => u.includes("/api/workbench/projects"))).toBe(false);
    });
  });
});
