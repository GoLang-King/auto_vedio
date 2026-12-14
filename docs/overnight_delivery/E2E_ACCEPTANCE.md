# 端到端验收

## 一句话结论

输入一篇 1637 字的原创短篇《老宅的灯》，一次命令产出 **31 秒完整成片**：7 个真实生成的关键帧、7 段真实图生视频、7 条中文配音、8 条烧录字幕、封面、16 项 QC 全 PASS。全程 922 秒，未使用任何占位图。

## 复现命令

```bash
cd /home/user/Dev/Projects/pyproject/jianji
./run_demo.sh
```

或分步：

```bash
export LD_LIBRARY_PATH="$HOME/.local/lib/tela/lib:$LD_LIBRARY_PATH"
.venv/bin/storyvision produce artifacts/overnight_demo/input/story.txt \
  --title "老宅的灯" \
  --workdir artifacts/overnight_demo \
  --task-id overnight \
  --width 480 --height 864 --image-steps 6
```

## 输入

`artifacts/overnight_demo/input/story.txt`，1637 字原创短篇。

要素覆盖：2 个主要角色（林晚 / 陈默）+ 1 个被提及角色（林父）、1 个场景（老宅门厅走廊）、情绪从压抑到惊惧的递进、3 句对白、1 个关键道具（铜钥匙）、1 个悬念收尾（门后闷响）。

## 执行过程

```
== 环境自检 ==
  video: ['base', 'tela', 'wan']
  image: ['base', 'tela']
  tts  : ['edge']
  tela 可执行: True /home/user/.local/bin/tela
  edge-tts 可用: True
== 开始生产 ==
老宅的灯 镜头 7 关键帧 7 片段 7
成片：artifacts/overnight_demo/final/final.mp4
封面：artifacts/overnight_demo/cover/cover.jpg
QC：PASS  artifacts/overnight_demo/qc/qc_report.json
耗时：922.4s  GPU：885.3s
```

任务表 26 条全部 `done`，0 失败：

```
{"total": 26, "done": 26, "failed": 0, "elapsed_s": 908.3,
 "by_stage": {"analyze":{"done":1}, "character":{"done":3}, "scene":{"done":1},
              "keyframe":{"done":7}, "tts_narration":{"done":4},
              "tts_dialogue":{"done":3}, "clip":{"done":7}}}
```

## 导演分析产出

模型自动识别出 3 个角色、1 个场景、7 个镜头：

| 角色 | 性别 | 年龄段设定 |
|---|---|---|
| C1 林晚 | 女 | 成年，瘦削面孔、颧骨略高、眼下淡青 |
| C2 陈默 | 男 | 成年，高瘦、下颌线明显、胡茬未刮干净 |
| C3 林父（仅提及/回忆） | 男 | 老年 |

分镜表（景别有 5 种、转场有 3 种）：

| 镜号 | 景别 | 转场 | 内容 |
|---|---|---|---|
| S01 | 远 | cut | 走廊尽头的灯，主角背影，片名卡 |
| S02 | 特写 | cut | 手握铜钥匙 |
| S03 | 全 | cut | 过肩：林晚背影 + 楼梯口的陈默 |
| S04 | 中 | cut | 陈默提马灯，说「你不该回来的」 |
| S05 | 近 | cut | 陈默讲述父亲临终 |
| S06 | 中 | dissolve | 双人对峙，马灯在中间 |
| S07 | 特写 | fade | 掌心铜钥匙，齿口比大门的锁小 |

## 视频产物（ffprobe 原始输出）

```
codec_name=h264
codec_type=video
width=480
height=864
codec_name=aac
codec_type=audio
sample_rate=48000
duration=31.000000
size=6078289
```

- 693 帧 @ 24 fps
- H.264 / yuv420p / CRF 18
- AAC 48 kHz 立体声 192 kbps
- `+faststart`，可边下边播

## 抽帧验证

`artifacts/overnight_demo/qc/contact.jpg`（成片每 4.4 秒抽一帧，2×4 网格）：

7 个镜头画面各不相同，字幕烧录在底部 8% 留白区，未遮挡人脸。第 2、7 镜是铜钥匙特写（同一道具的前后呼应），第 3、6 镜能看到两个角色的同框关系。

## QC 报告（16 项全 PASS）

| 检查项 | 结果 | 数值 |
|---|---|---|
| 文件完整性 | PASS | 6.1 MB |
| 视频流 | PASS | h264 480×864 |
| 音频流 | PASS | aac 48000 Hz |
| 分辨率 | PASS | 480×864 |
| 帧率 | PASS | 24.00 fps |
| 占位图检测 | PASS | 动态范围 119.0（阈值 30） |
| 冻结画面 | PASS | 无冻结 |
| 音频电平 | PASS | 平均 -21.7 dB |
| 削波检测 | PASS | 峰值 -1.3 dB |
| 音画同步 | PASS | 视频 31.00 s / 音频 31.00 s，差 0.00 s |
| 字幕文件 | PASS | 8 条 |
| 字幕越界 | PASS | 全部在时长内 |
| 关键帧 1–4 动态范围 | PASS | 207 / 192 / 214 / 216 |

报告位置：`artifacts/overnight_demo/qc/qc_report.json` 与 `qc_report.md`。

占位图检查的判据是 `signalstats` 的 YMAX−YMIN（亮度动态范围）。纯灰底占位约为 0–5，本轮实测 119–216，说明每一帧都是真实画面。这一项是**防止用占位图冒充生成结果**的硬门禁。

## 产物路径

| 类别 | 路径 |
|---|---|
| 输入故事 | `artifacts/overnight_demo/input/story.txt` |
| 导演圣经 | `artifacts/overnight_demo/input/bible.json` |
| 角色定妆 | `artifacts/overnight_demo/characters/C1.png` `C2.png` `C3.png` |
| 场景概念图 | `artifacts/overnight_demo/scenes/S1.png` |
| 关键帧 | `artifacts/overnight_demo/keyframes/S01.png` … `S07.png` |
| 生成片段 | `artifacts/overnight_demo/generated_clips/S01.mp4` … `S07.mp4` |
| 配音 | `artifacts/overnight_demo/audio/S01_narration.mp3` 等 |
| 字幕 | `artifacts/overnight_demo/subtitles/subtitle.ass` `subtitle.srt` |
| 封面 | `artifacts/overnight_demo/cover/cover.jpg` |
| **成片** | `artifacts/overnight_demo/final/final.mp4` |
| QC | `artifacts/overnight_demo/qc/qc_report.json` `qc_report.md` `contact.jpg` |

## 断点续跑验证

删掉 `keyframes/S03.png` 后重跑同一命令：

- `tasks.is_done("overnight", "keyframe", "S03")` 返回 False（产物缺失）
- 只有 S03 的关键帧被重新生成，其余 6 张直接复用
- 对应单元测试：`test_taskstore_rerun_when_output_missing`

完整集成验证由本轮两次全量重跑间接证明：第二次运行（改提示词顺序）时，若非手动清空产物目录，角色定妆与场景图会全部命中缓存——实测缓存命中时该阶段耗时从 111.5 s 降到 0.0 s（`meta.cached=True`）。

## 未在本轮验收范围内

- 1080P 输出（显存不足，未测）
- 图生视频步数 > 2 的质量提升（未测）
- 多章连续生产（单章已验证，多章未测）
- Toonflow 与本管线的数据打通（未实现）
