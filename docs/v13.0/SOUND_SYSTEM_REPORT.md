# 声音生产接口与实际导出验证

本轮将声音工程接入共用工作台生产流水线。Web、CLI workflow 的 sound 步骤和 API 使用相同 SoundDirector。

## 实际链路

保存 clips 采用版本和入出点后，POST /api/workbench/{project}/sound 接收 take-local 画面观察、对白角色、事件窗口及声音配方，验证同项目视频 SHA 和采用范围。四轨与 SRT、混音生成后注册项目资产。导出 sound_mix_id 必须与声音工程的全部 clips 一致，成片直接使用该完整混音。

GET sound 返回声音工程和四轨试听地址。每条分轨具有路径、字节数和 SHA，读取时核对项目范围和完整性。Web 可添加、删除和修改对白、环境音及拟音事件，调整四轨增益，上传项目配乐并采用完整混音。

中文声音描述曾直接进入 Edge voice 参数，现仅将合法格式的音色 ID 作为显式音色，其他描述用于选音。同一角色跨镜头继续使用固定音色。TTS 缓存绑定文字和全部语音参数，缺失或超时长对白使生产失败。

## Chrome 实际业务验证

诊断项目为 materials_2d1cb51944854dcd801ccaee33585361。真实 Chrome 经 Playwright 执行视频上传、source 采用、完整镜头分析、时间轴编排、程序原创配乐分轨本地上传、配乐采用、环境音及工具拟音事件编辑、声音生产、四轨试听、混音采用和成片导出。

导出为项目中的 materials_2d1cb51944854dcd801ccaee33585361_master_e87e4861672e.mp4。浏览器实际播放达到 currentTime 1.482s，864×480，readyState=4，muted=false，volume=1。WebAudio 采样 RMS=.02126，peak=.09726。该次声音流程与导出页面未记录 API 5xx 或未处理 pageerror。

FFprobe 实测 AAC 48kHz stereo，有效音频时长 6.506s，均响 -32.0dB，峰值 -16.7dB。导出音轨与所采用混音的解码单声道 PCM 相关系数 .99678045，证明该混音实际进入导出。该诊断片约6.58秒，最终45秒自动剪辑交付仍待完成。

此次画面没有角色对白，诊断片对白轨为空。多角色长片对白、情绪表达、自然声学及主观听感尚未通过最终生产验收。自动声音事件理解标为 not_run，事件来自实际视频观察。口型同步标为 not_applied。

证据为 outputs/recovery/v13/browser/auto-edit-sound.json、auto-edit-export.json 及 auto-edit-audio-export-verification.json。首次自动化读取上传响应体遭遇 Chrome inspector cache eviction，保留 attempt1 记录，后续使用响应状态及实际资产库核验。
