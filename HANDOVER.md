# StoryVision V15.2 项目交接手册

- **项目路径**：`/home/user/projects/pyproject/auto_vedio`
- **正式工作台**：`http://127.0.0.1:8767`（`storyvision-web.service`，已部署最新构建）
- **当前交付分支**：`storyvision/v15.2-content-quality`（基于 `develop@bd23310`；全量 `530 passed` + 前端 `4 passed`；待 Codex 独立审计通过后合入 `develop`，`master` 保持不变）

## 1. 服务检查与重启
```bash
systemctl --user status storyvision-web.service tela-serve.service storyvision-llm-relay.service
systemctl --user restart storyvision-web.service
```
- **导演与语音环境**：`~/.config/storyvision/opencode.env`（`600` 权限，未入库）驱动默认 **Hybrid 导演（本地 Qwen 视觉摘要 + OpenCode DeepSeek V4.1 Flash 喜剧编剧）**；神经网络情绪配音 `ChatTTS` 安装于独立环境 `/home/user/.cache/storyvision/venv_chattts`（CPU 推理，`0 MiB` 显存争抢）。

## 2. V15.2 完成项与实际效果
1. **抖音/B 站 24 部同类高赞基准与双生产 Skill**：采集 12 部抖音 + 12 部 B 站标杆（`artifacts/v15.2/benchmarks/curated_24_benchmarks.json`，含 47.7 万赞虾仁动画与 38.2 万播放灭霸小浣熊），修复 B 站 `/api/references/from-url` `HTTP 422`，沉淀 `skills/xiaren-comedy-production/SKILL.md` 与 `skills/photorealistic-cgi-comedy-production/SKILL.md`。
2. **写实 CGI 与二维动画根因修复**：
   - **写实 CGI（`cgi_comedy_v152.py`）**：通过受控 A/B 实验确立「同室首帧空间锚定 + 哑光毛孔便装紫霸/分层毛发小浣熊 IP 资产 + Ref2VA」，彻底消除 V15.1 的 15 米巨人比例漂移、塑料亮金盔甲与双字幕重叠遮脸，底部改为单句非重叠红底药丸字幕。
   - **虾仁二维动画（`xiaren_2d_v152.py`）**：升级为手绘夜市/职场背景 + `2×` 超采样双骨关节手臂熊猫头/蘑菇头木偶 + 多景别切镜（双人/近景/过肩/手机余额 `¥3.52` 道具特写/流汗反应停顿）+ 24fps 波形口型与金字黑边非重叠字幕。
3. **真实神经网络 8 情绪配音（`emotional_voice_v152.py`）**：以 `2Noise/ChatTTS` 替代 Edge-TTS 调速调音高，锁定合成声纹种子（零真人克隆），移除强制慢歌 BGM，完成同句 8 情绪（愤怒/嘲讽/心虚/委屈/惊讶/不耐烦/激动/平静）新旧对比：
   - 旧版 Edge-TTS：`artifacts/v15.2/voice_comparison/old_edgetts_8emotions_same_line.mp3`
   - 新版 ChatTTS：`artifacts/v15.2/voice_comparison/new_chattts_8emotions_same_line.mp3`
4. **Chrome 空白项目端到端实产两部 9:16 旗舰成片**（非独立脚本注册，完整经历空白新建→搜素材→导演分镜→生成→局部重做→配音混音→导出→草稿箱→关闭重开）：
   - **旗舰 A（二维剧情动画，29.19s）**：`artifacts/web/prompt_renders/novel_4e5c0b40eec844329c056fd51a1261e9/novel_4e5c0b40eec844329c056fd51a1261e9_master.mp4`
   - **旗舰 B（写实 CGI 短剧，27.67s）**：`artifacts/web/prompt_renders/production_50fc61c91c8a449fbe8c1c58110c6de1/production_50fc61c91c8a449fbe8c1c58110c6de1_master.mp4`
   - **三方实帧对照图**：`docs/v15.2/v152_three_way_comparison.png`

## 3. 未越界项与下一步操作（自媒体真实草稿投递）
- 官方 `yikart/AiToEarn` 已克隆配置至 `/home/user/projects/AiToEarn`，工作台已生成两部旗舰片的抖音/小红书本地草稿包（`artifacts/v15.1/social_drafts/draft_douyin_605d356d09`、`draft_xiaohongshu_5e2568cdf1`、`draft_douyin_3b04cd87f9`、`draft_xiaohongshu_7249590c82`，严格 `auto_publish=False`，`platform_draft_verified=False`）。
- 因创作者后台需本人扫码登录（禁止绕过验证码/登录态），首次投递真实平台草稿箱请执行一次扫码：
  ```bash
  .venv/bin/python scripts/login_creator_drafts.py --platform douyin
  .venv/bin/python scripts/login_creator_drafts.py --platform xhs
  ```
  扫码保存会话后，在工作台点击「送入抖音/小红书草稿箱」即可自动上传视频、填写标题话题并仅点击「暂存离开」，回读草稿列表核验。
