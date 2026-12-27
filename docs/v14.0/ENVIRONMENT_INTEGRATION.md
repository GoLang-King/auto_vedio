# V14.0-E 环境真实感：双 Agent 对接与 GPU 协调

| 职责 | 分支 / 目录 | 实验服务 |
|---|---|---|
| 环境美术、场景资产、材质、构图景深与连续性、环境 A/B | Antigravity · `feature/v14-environment-realism` · `/home/user/projects/pyproject/auto_vedio_environment` | `127.0.0.1:8768` |
| 人物、导演、主 Prompt Engine、模型、剪辑声音、全局审片、集成与发布 | Codex · `storyvision/v14-quality` · `/home/user/.codex/worktrees/storyvision-v14-quality/auto_vedio` | `127.0.0.1:8769` |
| 正式服务（两边均不用于并行试验） | 未变更；只由主线通过总验收后部署 | `127.0.0.1:8767` |

## 环境移交接口 v1

1. **输入**：主线提供稳定的 `project_id`、场景 ID（与分镜的 `scene_id` 一致）、风格与摄影意图、画幅、授权说明和必要的原始参考。项目内私有媒体不转发外部。环境模块不得替换人物身份锚点、镜头动作、台词、成片或项目配置。景深提供建议，不能假定模型支持镜头光学参数或精确时序。
2. **返回**：Antigravity 交付符合 [environment-handoff.schema.json](environment-handoff.schema.json) 的 JSON 及同目录的证据。一个选中场景版本对应一个环境条目。清单只提供相对文件路径；主线必须解析路径并验证仍在交付根下、验 SHA、解码和尺寸，再通过现有真实上传接口进入目标隔离项目。不可传绝对路径、符号链接逃逸路径、URL 或未经授权文件。报告 / 原生样片 / 实际请求均保留，不能用截图替代。
3. **正式接线**：对上传成功的主线素材 ID 调用现有 `POST /api/workbench/{pid}/assets/{aid}/bind`，载荷 `{"purpose":"scene","target":"<scene_id>"}`。主线根据镜头分镜的 `scene_id` 收集参考；不使用全局 `project` 绑定以免污染其他场景。主线核对原生视频的真实 `.prompt.json`，可读的 reference 哈希须落在该镜头的有效请求；如模型不支持、容量截断或服务未采用，则记未生效，不伪报接线成功。严禁借接口更换全局引擎。
4. **可复现验收**：同任务固定人物/道具、提示词、seed、镜头时长、权重和非实验参数；只更改约定的环境变量。给出对照/实验原生样片、实际请求、资源和逐镜头时码证据，报告空间结构、背景可信度、材质、焦深及跨镜空间连续性。单个 case 通过不等于项目验收。PR 由主线按代码、真实 A/B、集成兼容、统一回归、三工作台、真实成片顺序验证；任一未过不部署。

## 同一张 GPU 的协调协议

- 现有共享文件为 `/home/user/.cache/storyvision/gpu-inference.lock`，内核 `flock` 按文件 inode 工作，不依赖 repo、worktree 或实验端口。同用户、同宿主挂载命名空间必须使用同一 inode；不要使用相对路径、repo 私有锁、覆盖环境变量到别的文件；不要删除、替换、移动或手工截断锁文件。
- 已经走 `acquire_gpu_lock` 的工作台 render、已接入的 Comfy runner、AI 后处理调用不再套第二层。两实例各自用独立项目数据目录、前端构建目录和端口，不共享 SQLite 项目数据。
- 未接入的**独立**高显存进程、直接 `/jobs` 的客户端或本地多模态进程，必须先显式拿同一把锁，再启动模型或提交请求。锁保持至真实后端完成/失败并清理显存；不能提前用 HTTP 202、退出轮询或 job ID 当完成。未确认超时或取消已结束时不得再提交新推理；切换服务先持锁并确认队列为空。不对正式 8767 提交绕开锁的旧式 GPU 任务。无权停止其他方进程。
- 首选 Python `acquire_gpu_lock(owner="v14-e:<job>", timeout_s=900, min_free_mib=<预算>)`，显存预算来自该模型真实峰值，并核实返回的 GPU 可用和空闲显存。对没有内部锁的独立脚本也可用：
  ```sh
  flock --exclusive --timeout 900 --conflict-exit-code 75 \
    /home/user/.cache/storyvision/gpu-inference.lock \
    <前台运行且完成后才退出的独立命令>
  ```
  Shell 版本只提供互斥，不提供显存、宿主内存、Tela 在途查询；脚本必须执行这些探测，探测异常按失败停住。不要加 `&`，不要用到已锁的工作台、Comfy runner 或增强入口。锁是协作协议，不限制绕开协议的进程。
- 环境 PR 前交付自己进程的锁绝对路径、设备/inode 与持锁持续区间；主线单独验证同址互斥，再审查 GPU 调用点是否符合约定。没有 Antigravity 的真实运行证据前不把本机测试写成双 Agent 生产验收。
