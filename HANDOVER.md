# StoryVision V15.1 项目交接手册

- **项目路径**：`/home/user/projects/pyproject/auto_vedio`
- **正式工作台**：`http://127.0.0.1:8767`（systemd 服务 `storyvision-web.service`）
- **开发分支**：`develop`（稳定分支 `master` 未动）

## 1. 服务启动与检查
```bash
systemctl --user status storyvision-web.service tela-serve.service storyvision-llm-relay.service
systemctl --user restart storyvision-web.service
```
- **OpenCode 导演密钥**：安全保存在 `~/.config/storyvision/opencode.env`（权限 `600`，未入库），可在工作台顶部「导演大模型」下拉框一键切换 **OpenCode DeepSeek V4.1 Flash（默认）** 与 **本地 Qwen4-35B-A3B**。

## 2. 本轮核心升级
1. **普通用户体验修复**：
   - 新增同源媒体流式代理 `/api/media/proxy`（解决 B 站缩略图 403 与抖音预览黑屏）；
   - 修复上传视频重命名为 `source.video` 导致反向分镜失败的问题（改为 `ffprobe` 真实容器识别）；
   - 修复 AI 自动剪辑全部取消勾选反而采用整段素材的逻辑缺陷；
   - 修复历史项目重新打开后导出下载链接与预览画面丢失；
   - 清理原始 JSON 报错提示、无时间轴轮询与底部时间轴过度遮挡。
2. **双路线 9:16 自媒体生产管线**：
   - **路线 A（虾仁类 2D 搞笑动画）**：`src/storyvision/v15/xiaren_2d_animator.py`，确定性 1080×1920 24fps 渲染，9 种表情 + 对白口型 + 喜剧音效，零人脸漂移；
   - **路线 B（灭霸小浣熊写实 CGI 反差喜剧）**：`src/storyvision/v15/cgi_comedy_director.py` + `skills/photorealistic-cgi-comedy-director/SKILL.md`，锁定跨集 IP 参考图 + 真实 Tela Ref2VA 逐镜渲染；
   - **声音升级**：移除默认慢歌 BGM，支持 9 种中文情绪配音与喜剧拟音。
3. **AI ToEarn 自媒体草稿箱**：`src/storyvision/v15/social_drafts.py` + `/api/v15/drafts/*`，严格**仅草稿、绝不自动发布**；本机未启动 AI ToEarn（`127.0.0.1:8080`）时自动打包本地标准草稿包，启动并登录后可一键送入草稿箱。

## 3. 真实成片与历史项目
- 6 部 9:16 自媒体成片位于 `artifacts/v15.1/social_films/`，并已全部注册至正式工作台「历史项目」，可直接在 `http://127.0.0.1:8767` 打开、编辑与重新导出。
- 9 情绪中文配音对比样本：`artifacts/v15.1/voice_demo/nine_emotions_comparison.mp3`。
