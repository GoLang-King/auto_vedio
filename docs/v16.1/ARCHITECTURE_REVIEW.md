# StoryVision V16.1 系统架构评审与改造方案（ARCHITECTURE_REVIEW）

> 目标：在零推倒重来、零破坏既有 19 项核心能力的前提下，完成素材中心领域重构、双布局单一工作台收敛与开机自启/GPU 保护治理。

---

## 一、单一正式工作台架构（借鉴 Blender Workspace + VS Code Layout）

```text
                http://127.0.0.1:8767 (唯一正式入口)
                                │
             ┌──────────────────┴──────────────────┐
             ▼                                     ▼
   分页工作室布局（默认）                  传统三工作台布局（应用内切换）
   /  /studio/create (入口A)               /novel      (小说生成视频)
      /studio/media  (入口B)               /materials  (AI自动剪辑)
      /studio/sequel (入口C)               /production (素材生成视频)
      /studio/episodes/:id/*
             │                                     │
             └──────────────┬──────────────────────┘
                            ▼
        共享状态与单一后端 API 层（FastAPI @ 127.0.0.1:8767）
        ├── 统一素材领域层 (src/storyvision/v16/asset_domain.py)
        ├── 剧集与四卡审批应用层 (V16StudioApplication)
        ├── 传统三工作台业务层 (workbench_runtime.py)
        ├── 历史回收站 (SQLite history_bin，支持批量删除/恢复)
        ├── 永久模型路由 (Qwen 视觉 → DeepSeek 导演，禁用静默替换)
        └── GPU 互斥锁与空闲卸载看门狗 (gpu_watchdog.py + /api/v16/gpu/*)
```

### UI 分区职责规范（借鉴 VS Code + Kdenlive）
- **左侧栏**：仅承担轻量导航目录与最近项目快捷入口，**禁止**再将素材搜索框、结果网格、下载状态、参数表单塞入左侧栏。
- **中央主区**：承担当前核心任务（创作输入 / 7 类专属素材中心 / 四卡审定 / 分镜与口型 / 电影监视器与镜头索引）。
- **右侧检查器**：按需展开，展示当前选中项目的属性、提示词追溯、角色与系统健康状态。
- **底部区域**：在剪辑与时间线场景展示时间线 Dock。

---

## 二、素材中心领域模型（Domain-Driven Asset Architecture）

模块路径：`src/storyvision/v16/asset_domain.py`

| 领域组件 | 职责 |
|---|---|
| `AssetType` | 7 类强枚举：`video`、`image`、`music`、`novel`、`movie`、`sfx`、`character_portrait` |
| `Asset` | 统一素材实体：ID、类型、来源 Provider、标题、本地路径、预览地址、授权信息、元数据、绑定的角色/项目、版本号 |
| `AssetProvider` | 来源适配器基类/规格：声明 `asset_types`、`can_search`、`can_preview`、`can_download`、`requires_auth`、`license_note`、`post_actions`、真实执行函数 |
| `ProviderRegistry` | 集中式来源注册与能力发现中心；新增来源仅需 `registry.register(provider)`，零侵入其他素材业务 |
| `SearchService` | 按 `AssetType` 严格路由，校验所选 Provider 必须属于该 `AssetType`，拒绝跨类型污染（例如禁止向 `music`/`novel`/`movie` 传递 `douyin/bilibili/youtube`） |
| `DownloadService` | 统一管理外部授权素材下载与本地落盘（复用 V16 直下引擎与音频/公版文本下载），全程零项目副作用 |
| `PreviewService` | 为不同类型提供真实浏览器可消费的预览（视频 H.264 切片、音频直链/本地流 + RMS 波形峰值数组、图片缩略图、小说章节正文、电影元信息与关键帧） |
| `ExtractionService` | 提供按类型特化的后处理：视频抽帧/分镜、图片裁剪/SAM2 主体提取、音效截取/音量调整、小说 TXT/EPUB/Markdown 章节解析与人物/剧情分析、电影原片 PySceneDetect 全片索引与 SFace 指定人物镜头检索 |
| `AssetRepository` | 基于 SQLite（`assets_v161.sqlite`）的持久化资产仓库，保留全部既有 `vault.sqlite` 与项目资产数据，提供按类型/关键词/角色检索与版本追踪 |

---

## 三、永久模型路由与 GPU 资源保护架构（借鉴 ComfyUI Model Management）

1. **永久模型路由**：
   - 视觉理解：`storyvision-llm-relay.service`（`127.0.0.1:8899` → `qwen4-35b-a3b`）
   - 导演规划：OpenCode Gateway（`deepseek-v4.1-flash` / 经 `~/.config/storyvision/opencode.env` 安全加载密钥）
   - 强制禁用静默替换：`opencode_director.py` 与 `vault.py` 统一严格报错语义，缺密钥或远端异常时明确提示用户原因，不私自切换导演模型。
2. **GPU 互斥与空闲自动卸载（`src/storyvision/core/gpu_watchdog.py`）**：
   - `tela-serve.service` 常驻 `127.0.0.1:8765`，启动带 `--vram-budget 7gb --preload-codecs off`，开机空闲显存仅约 `180–250 MiB`，绝不导致桌面卡顿。
   - 所有重型 GPU 任务经跨进程文件锁 `~/.cache/storyvision/gpu-inference.lock` 互斥排队。
   - 新增后台空闲卸载看门狗：持续监控 GPU 锁与最近一次推理时间戳；当无任务持有 GPU 锁且空闲超过阈值（默认 180 秒）且 Tela 显存高于阈值（如 600 MiB）时，自动调用 `POST http://127.0.0.1:8765/free` 释放显存；任务取消时亦主动触发显存回收。
   - 新增 `/api/v16/system/health`、`/api/v16/gpu/status`、`/api/v16/gpu/unload` 端点，供工作台实时展示与按需一键释放。

---

## 四、默认创作策略保护

- 明确关闭默认自动 BGM、默认怪声音效和默认方言配音（`STORYVISION_AUTO_EFFECTS`、`auto_bgm`、`dialect_voice` 均默认关闭），仅当用户在界面主动开启或选择配乐/音效/音色时才参与混音。
