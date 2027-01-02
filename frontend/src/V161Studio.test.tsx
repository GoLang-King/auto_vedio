import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { EpisodeStudio } from "./components/EpisodeStudio";
import { AssetCenterV161 } from "./components/AssetCenterV161";

const mockFetch = vi.fn();

const MOCK_CATALOG = {
  asset_types: [
    {
      id: "video",
      label_zh: "视频素材",
      description_zh: "抖音、B站、YouTube、本地视频",
      input_modes: ["search", "local_upload"],
      post_actions: ["preview", "download"],
      ui_layout: "video_grid",
      providers: [
        { provider_id: "douyin", label_zh: "抖音", asset_types: ["video"], can_search: true, can_preview: true, can_download: true, can_import_local: false, can_paste_text: false, requires_auth: false, auth_env_key: "", configured: true, status: "ready", license_note: "", restrictions: "", post_actions: [], default_selected: true },
        { provider_id: "bilibili", label_zh: "B站", asset_types: ["video"], can_search: true, can_preview: true, can_download: true, can_import_local: false, can_paste_text: false, requires_auth: false, auth_env_key: "", configured: true, status: "ready", license_note: "", restrictions: "", post_actions: [], default_selected: true },
        { provider_id: "youtube", label_zh: "YouTube", asset_types: ["video"], can_search: true, can_preview: true, can_download: true, can_import_local: false, can_paste_text: false, requires_auth: false, auth_env_key: "", configured: true, status: "ready", license_note: "", restrictions: "", post_actions: [], default_selected: true },
      ],
    },
    {
      id: "music",
      label_zh: "配乐",
      description_zh: "合法开放音乐平台与本地音频",
      input_modes: ["search", "local_upload"],
      post_actions: ["audition", "waveform", "download"],
      ui_layout: "music_list",
      providers: [
        { provider_id: "openverse_music", label_zh: "Openverse 开放音乐 (CC)", asset_types: ["music"], can_search: true, can_preview: true, can_download: true, can_import_local: false, can_paste_text: false, requires_auth: false, auth_env_key: "", configured: true, status: "ready", license_note: "CC", restrictions: "", post_actions: [], default_selected: true },
        { provider_id: "local_audio_library", label_zh: "本地音乐库 / 音频导入", asset_types: ["music"], can_search: true, can_preview: true, can_download: true, can_import_local: true, can_paste_text: false, requires_auth: false, auth_env_key: "", configured: true, status: "ready", license_note: "Local", restrictions: "", post_actions: [], default_selected: true },
      ],
    },
    {
      id: "novel",
      label_zh: "小说原文",
      description_zh: "公版小说、本地TXT/EPUB、正文粘贴",
      input_modes: ["search", "local_upload", "paste_text"],
      post_actions: ["read", "split_chapters"],
      ui_layout: "novel_reader",
      providers: [
        { provider_id: "gutenberg_public_domain", label_zh: "公版小说库 (Project Gutenberg / IA)", asset_types: ["novel"], can_search: true, can_preview: true, can_download: true, can_import_local: false, can_paste_text: false, requires_auth: false, auth_env_key: "", configured: true, status: "ready", license_note: "PD", restrictions: "", post_actions: [], default_selected: true },
        { provider_id: "novel_text_paste", label_zh: "小说正文直接粘贴", asset_types: ["novel"], can_search: false, can_preview: true, can_download: false, can_import_local: false, can_paste_text: true, requires_auth: false, auth_env_key: "", configured: true, status: "ready", license_note: "Local", restrictions: "", post_actions: [], default_selected: false },
      ],
    },
    {
      id: "movie",
      label_zh: "电影原片",
      description_zh: "本地电影与公版完整电影",
      input_modes: ["local_upload", "search"],
      post_actions: ["preview", "full_shot_index", "character_shot_search"],
      ui_layout: "movie_studio",
      providers: [
        { provider_id: "local_movie_import", label_zh: "本地合法电影原片导入", asset_types: ["movie"], can_search: true, can_preview: true, can_download: false, can_import_local: true, can_paste_text: false, requires_auth: false, auth_env_key: "", configured: true, status: "ready", license_note: "Local", restrictions: "", post_actions: [], default_selected: true },
        { provider_id: "internet_archive_public_movies", label_zh: "公版完整电影库 (Internet Archive)", asset_types: ["movie"], can_search: true, can_preview: true, can_download: true, can_import_local: false, can_paste_text: false, requires_auth: false, auth_env_key: "", configured: true, status: "ready", license_note: "PD", restrictions: "", post_actions: [], default_selected: true },
      ],
    },
    {
      id: "sfx",
      label_zh: "音效",
      description_zh: "合法开放音效与本地音效",
      input_modes: ["search", "local_upload"],
      post_actions: ["audition", "trim"],
      ui_layout: "sfx_list",
      providers: [
        { provider_id: "openverse_sfx", label_zh: "Openverse 开放音效", asset_types: ["sfx"], can_search: true, can_preview: true, can_download: true, can_import_local: false, can_paste_text: false, requires_auth: false, auth_env_key: "", configured: true, status: "ready", license_note: "CC", restrictions: "", post_actions: [], default_selected: true },
      ],
    },
    {
      id: "image",
      label_zh: "图片素材",
      description_zh: "本地参考图与抽帧",
      input_modes: ["local_upload"],
      post_actions: ["crop"],
      ui_layout: "image_grid",
      providers: [
        { provider_id: "local_image_import", label_zh: "本地图片导入", asset_types: ["image"], can_search: true, can_preview: true, can_download: true, can_import_local: true, can_paste_text: false, requires_auth: false, auth_env_key: "", configured: true, status: "ready", license_note: "Local", restrictions: "", post_actions: [], default_selected: true },
      ],
    },
    {
      id: "character_portrait",
      label_zh: "人物定妆",
      description_zh: "定妆与审批",
      input_modes: ["local_upload"],
      post_actions: ["approve_portrait"],
      ui_layout: "portrait_cards",
      providers: [
        { provider_id: "character_asset_vault", label_zh: "角色定妆资产库", asset_types: ["character_portrait"], can_search: true, can_preview: true, can_download: true, can_import_local: false, can_paste_text: false, requires_auth: false, auth_env_key: "", configured: true, status: "ready", license_note: "Local", restrictions: "", post_actions: [], default_selected: true },
      ],
    },
  ],
};

describe("StoryVision V16.1 入口 A/B/C 路由、7 类素材隔离与布局切换", () => {
  beforeEach(() => {
    sessionStorage.clear();
    window.history.replaceState(null, "", "/studio");
    vi.stubGlobal("fetch", mockFetch);
    mockFetch.mockImplementation((url: string) => {
      if (url.includes("/api/v16/episodes")) {
        return Promise.resolve(
          new Response(
            JSON.stringify([
              { episode_id: "ep_001", title: "第一集·雨夜便利店", series_id: "xiaren_2d_series", pinned_series_version: 1, approved_cards: "4/4", has_master_video: true },
            ]),
          ),
        );
      }
      if (url.includes("/api/v16/series")) {
        return Promise.resolve(
          new Response(JSON.stringify([{ series_id: "xiaren_2d_series", title_zh: "虾仁沙雕系列", version: 1, preferences: [], scene_presets: {} }])),
        );
      }
      if (url.includes("/api/v16/assets/catalog")) {
        return Promise.resolve(new Response(JSON.stringify(MOCK_CATALOG)));
      }
      if (url.includes("/api/v16/assets/items")) {
        return Promise.resolve(new Response(JSON.stringify([])));
      }
      if (url.includes("/api/v16/enhancers")) {
        return Promise.resolve(new Response(JSON.stringify({ enhancers: [] })));
      }
      if (url.includes("/api/v16/system/health")) {
        return Promise.resolve(new Response(JSON.stringify({ services: {}, gpu: { gpu: { vram_used_mib: 180, vram_total_mib: 8188 } } })));
      }
      return Promise.resolve(new Response(JSON.stringify([])));
    });
  });

  it("点击入口 A 进入 /studio/create 创作工作区，点击入口 C 进入 /studio/sequel 续集工作区", async () => {
    render(<EpisodeStudio />);
    const cardA = await screen.findByTestId("home-entry-a-card");
    fireEvent.click(cardA);
    expect(await screen.findByTestId("entry-a-workspace")).toBeInTheDocument();
    expect(window.location.pathname).toBe("/studio/create");
    expect(screen.getByTestId("story-textarea")).toBeInTheDocument();

    // 返回首页再点入口 C
    fireEvent.click(screen.getByTestId("nav-home"));
    const cardC = await screen.findByTestId("home-entry-c-card");
    fireEvent.click(cardC);
    expect(await screen.findByTestId("entry-c-workspace")).toBeInTheDocument();
    expect(window.location.pathname).toBe("/studio/sequel");
    expect(screen.getByTestId("sequel-picker-panel")).toBeInTheDocument();
    expect(screen.getByTestId("sequel-card-ep_001")).toBeInTheDocument();
  });

  it("通过明确的专项入口进入剪辑，而不是切换到另一套首页", async () => {
    render(<EpisodeStudio />);
    const link = await screen.findByTestId("studio-workbench-materials");
    expect(link).toHaveAttribute("href", "/studio/workbench/materials");
    fireEvent.click(link);
    expect(window.location.pathname).toBe("/studio/workbench/materials");
  });

  it("统一素材中心切换配乐/小说/电影时动态渲染专属来源，绝不出现抖音/B站/YouTube", async () => {
    render(<AssetCenterV161 />);
    await screen.findByTestId("asset-tab-music");

    fireEvent.click(screen.getByTestId("asset-tab-music"));
    expect(await screen.findByTestId("provider-opt-openverse_music")).toBeInTheDocument();
    expect(screen.queryByTestId("provider-opt-douyin")).toBeNull();
    expect(screen.queryByTestId("provider-opt-bilibili")).toBeNull();
    expect(screen.queryByTestId("provider-opt-youtube")).toBeNull();

    fireEvent.click(screen.getByTestId("asset-tab-novel"));
    expect(await screen.findByTestId("provider-opt-gutenberg_public_domain")).toBeInTheDocument();
    expect(screen.getByTestId("novel-paste-textarea")).toBeInTheDocument();
    expect(screen.queryByTestId("provider-opt-douyin")).toBeNull();

    fireEvent.click(screen.getByTestId("asset-tab-movie"));
    expect(await screen.findByTestId("provider-opt-local_movie_import")).toBeInTheDocument();
    expect(screen.getByTestId("movie-studio-panel")).toBeInTheDocument();
    expect(screen.queryByTestId("provider-opt-douyin")).toBeNull();
  });
});
