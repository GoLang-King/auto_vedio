# 人物一致性

## 一 · 三层机制

| 层 | 实现 | 作用 |
|---|---|---|
| 定妆图 | `IdentityRegistry.cast_image(cid)` → `characters/<cid>.png` | 角色的唯一视觉真值，跨任务复用 |
| 视觉档案 | `characters/identity.json` 的 `appearance` / `costume` / `hair` / `forbidden` | 文字约束，进提示词与负向提示词 |
| 身份向量 | `tela refmod --ref <定妆图> -o sv_<cid> --concept character --retention 0.9` → `~/.tela/models/refmods/sv_<cid>.safetensors`（156 KB） | 把角色编码成可复用的修饰器，渲染时 `--refmod sv_<cid>:0.8` |

`forbidden` 字段（如「不可改变发色」「手腕旧疤必须可见」）拼进负向提示词，
是防止角色漂移的硬约束。

## 二 · 三种参考模式的实测差异

| 模式 | 命令片段 | 一致性 | 显存 | 速度 |
|---|---|---|---|---|
| 无参考 | — | 每镜独立，服装发型随机 | 基线 | 基线 |
| `:prompt` | `--ref X.png:prompt` | 服装/轮廓可保持，**人脸漂移明显** | 基线 | 基线 |
| latent | `--ref X.png` | 一致性更强 | +0.4 GiB | -12% |
| `refmod` | `--refmod sv_C1:0.8 --ref X.png:prompt` | 身份向量常驻，跨镜复用 | +0.1 GiB | -3% |

默认档 `ref_mode="refmod"`：在 8GB 卡上以最小显存代价拿到最强的跨镜身份约束。
`:latent` 作为可选档保留（`--ref-mode latent`），未设为默认 —— 它的显存增量
在 1080P 超分链路里没有对应收益（超分不改变生成尺寸）。

## 三 · 本次 E2E 的角色绑定

`identity.json` 记录的实际绑定：

| 角色 | 定妆图 | refmod | 状态 | 出场镜头 |
|---|---|---|---|---|
| C1 林岚 | `characters/C1.png` | `sv_C1` | ready | S01–S07（全部 7 镜） |
| C2 陈默 | `characters/C2.png` | `sv_C2` | ready | S02 / S04 / S06 / S07 |

绑定由 `IdentityRegistry.sync(characters, shots)` 从分镜的 `characters` 字段
自动推导，不靠人工指定。同一角色在所有镜头引用同一份 refmod 文件，
不同角色不会错误共用（`refmod_for(cid)` 按 id 查表，查不到返回空串，
渲染时该镜不带 `--refmod`）。

## 四 · 跨场景对比实验

`scripts/character_consistency.py`：同一角色（C1，出场最多）× 两个场景
（S1 老宅客厅 / S2 后院井台）× 两种模式（prompt / refmod），固定 seed 20261215、
6 步采样、480×864，共 4 张图 + 2 张并排对照图。

结果见 `artifacts/final_acceptance/consistency/`：

- `prompt/S1.png`、`prompt/S2.png`、`compare_prompt.jpg`
- `refmod/S1.png`、`refmod/S2.png`、`compare_refmod.jpg`
- `consistency_report.json`（含每图的耗时、峰值显存、完整命令）

## 五 · 实测结果

| 模式 | 场景 | 耗时 | 峰值显存 | `--refmod` | `--ref` |
|---|---|---|---|---|---|
| prompt | S1 老宅客厅 | 28.38s | 5.63 GiB | 无 | `C1.png:prompt` |
| prompt | S2 后院井台 | 26.70s | 5.62 GiB | 无 | `C1.png:prompt` |
| refmod | S1 老宅客厅 | 26.31s | 5.66 GiB | `sv_C1:0.8` | `C1.png:prompt` |
| refmod | S2 后院井台 | 28.30s | 5.66 GiB | `sv_C1:0.8` | `C1.png:prompt` |

固定 seed 20261215、6 步、480×864。refmod 的显存增量 +0.04 GiB，
耗时差异在噪声范围内（±2s），**没有为一致性付出可观测的算力代价**。

### 目视判定

`compare_refmod.jpg`（左 S1 / 右 S2）：

- **一致**：深灰色长款风衣的翻领形状与扣位、黑色高领毛衣、深蓝色牛仔裤、
  黑色短靴、黑色低马尾、偏瘦体型、面部轮廓与眉眼比例 —— 两个场景保持同一人。
- **一致**：左手腕的旧疤在两张图里都可见（`forbidden` 约束生效）。
- **差异**：S2 是逆光暗场，肤色偏冷、面部细节被压暗；这是光照差异，
  不是身份漂移。发型在 S2 略松散，属场景风动描述带来的合理变化。

`compare_prompt.jpg`（无 refmod，仅 `:prompt`）：

- 服装与发型同样保持（提示词里写了完整服装描述）。
- **面部差异更明显**：S1 脸型偏圆润、S2 脸型偏窄长，眉眼间距与鼻梁比例不一致。
  这正是 refmod 要解决的问题 —— 文字描述无法约束人脸的几何细节。

结论：refmod 在**人脸几何一致性**上优于纯 `:prompt`，代价可忽略。
两者都无法做到像素级同一（见第六节）。

## 六 · 判定方法

**不做人脸相似度打分。** 本机没有人脸识别模型，任何「相似度 0.87」这类数字
都是编造的。判定依据是三条可核查的事实：

1. **并排目视**：`compare_*.jpg` 把同角色的两个场景并排，服装、发型、
   面部轮廓、体型是否一致，人眼可直接判断。
2. **真实参数**：`consistency_report.json` 记录每图是否真的带了 `--refmod`、
   峰值显存、墙钟耗时 —— 参数在不在命令里是可核查的。
3. **身份向量复用**：两组用的是同一个 `sv_C1.safetensors` 文件（156 KB，
   构建时间戳固定），不是每次重新编码。

## 七 · 已知限制

2-step DWD 采样下，人脸的高频细节受 480×864 源分辨率限制。refmod 能稳定
服装、发型、体型、轮廓这些中低频特征，但**不能保证像素级的人脸同一性**。
这一点在 `KNOWN_ISSUES.md` 中明确记录，不以「已实现人脸一致」这类措辞掩盖。

提升路径（未实施，受硬件限制）：
- 提高生成分辨率到 720×1248（原生档已实现，显存未实测）
- 换 `:latent` 模式（已实现，显存 +0.4 GiB）
- 引入独立的人脸修复后处理（本机无相应权重）