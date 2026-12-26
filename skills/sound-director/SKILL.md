---
name: sound-director
description: 使用 StoryVision 已有角色声线、多轨声音与混音 API 制作对白、环境音、拟音和配乐，并检查真实影片中的时间对齐。
---

# 声音工程

先保存工作台 `/api/workbench/{project}/edit` 中实际采用的 clips，再从 `/openapi.json` 读取 `/api/workbench/{project}/sound` 的实际 Schema。输入为源 take 的逐条真实观察、源时间窗口、角色 ID、对白文本、环境或拟音配方以及项目授权音乐 ID。角色 ID 用于固定声线。

produce 返回 sound_manifest，包含独立 stems、SRT、混音、对白记录和音频检测。TTS 当前使用 Edge 在线预设音色，口型同步仍未完成兼容性验证。对白合成失败、超出给定窗口或成片时间轴会真实失败，须调整对白或镜头。

音效时间应从实际生成画面观察得到，保留视频/take 哈希、事件起止点与审核依据。目前自动声音事件理解尚待验收，剧本时间只能作为待画面对齐的设计输入。

经 `GET /api/workbench/{project}/sound` 读取分轨试听地址和声音工程。逐轨试听后，用工作台 export 的 `sound_mix_id` 采用该 mix asset ID。镜头版本与入出点必须和声音工程一致。查看最终 FFprobe 音频流并实际播放，确认角色对白完整、音乐避让、环境过渡与动作同步。非静音检测只证明存在可测内容。

程序合成配乐属于项目既有创作方式。使用外部音乐时仅采用用户提供或授权本地库中的材料。文件名、音色或 Registry 名称本身不能证明权利或模型效果。

Web 时间轴的“画面事件声音工程”调用相同生产接口。导出前核对 `sound_mix_id`、采用镜头版本和入出点，最终导出必须确实消费所选混音。完整生产及主观听觉验收仍在进行。
