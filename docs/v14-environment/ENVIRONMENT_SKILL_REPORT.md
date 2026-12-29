# StoryVision V14.0-E — 专业环境美术 Skill (`environment-art-direction`) 报告

## 1. Skill 资产位置与元数据

- Skill 定义文档：`skills/environment-art-direction/SKILL.md`
- 执行引擎实现：`src/storyvision/environment/art_direction.py`
- 强类型数据模型：`src/storyvision/environment/models.py`
- 许可证：Apache-2.0（原创设计，融合影视美术指导、建筑透视规范与真实摄影光学知识，无未授权第三方代码或资产）。

## 2. 五大结构化设计能力

1. **空间结构设计（Spatial Structure）**：
   - 强制输出 `architecture_layout`（建筑立面/楼层/门窗/柱网）、`ground_geometry`（人行道/盲道/路缘石/地砖/车行道）、`foreground / midground / background` 三层纵深、`character_zone`、`camera_position` 与 `perspective_type`。
2. **环境材质设计（Materials & Imperfections）**：
   - 每类场景至少定义 3–4 种核心材质（混凝土、沥青、墙漆、瓷砖、木材、金属、玻璃、植物），显式指定老化磨损（`wear_and_imperfection`）与物理反射属性（`reflectance`），拒绝“崭新光滑 CG 盒子”。
3. **生活化环境设计（Lived-In Reality）**：
   - 依据中国当代现实语境配置合理日常痕迹（如共享单车、空调外机与冷凝水管、卷帘门轨道、信报箱、单元防盗门、茶几水杯与插座、雨后积水与落叶），并明确 `placement` 与 `narrative_purpose`，严禁无逻辑堆砌杂物。
4. **环境物理设计（Lighting & Physics）**：
   - 分层定义主自然光、实用人工光源、色温配比（如 5400K 天光 + 3800K 店内暖光）、`contact_shadow_rule`（鞋底/物体接触阴影，防悬浮）、环境反射与天气动态物理。
5. **环境叙事设计（Environmental Storytelling）**：
   - 将时间、天气、社会语境与情绪基调绑定为可执行的视觉参数，禁用 `cinematic / 8K / ultra detailed / masterpiece` 等空洞泛化词。

## 3. 内置 6 类原创现实场景支持

| `scene_type` | 中文场景名 | 核心空间与生活化特征 |
|---|---|---|
| `chinese_commercial_street` | 普通中国城市商业街 | 5层瓷砖商住楼、玻璃门头与卷帘门盒、灰色水磨石人行道+黄色盲道、共享单车、空调外机、行道树 |
| `old_residential_compound` | 老旧居民小区 | 90年代6层水泥抹灰单元楼、深绿防盗门与信报箱、开裂水泥院落、红砖花坛、阳台晾衣架与防盗网 |
| `ordinary_home_interior` | 普通家庭室内 | 4.5m×6m 客厅、橡木地板与踢脚线、阳台推拉玻璃门与白纱帘、壁挂空调与墙面开关插座、茶几日常物件 |
| `night_public_road` | 夜晚公共道路 | 城市主干道、玻璃不锈钢公交候车亭与灯箱路线图、交通护栏、盲道与非机动车道标线、远处车灯与楼宇灯火 |
| `after_rain_city_street` | 雨后城市街道 | 蓝调时刻雨后湿润花岗岩人行道、路缘雨水篦子与浅水洼真实倒影、地铁出口玻璃雨棚与24小时便利店橱窗 |
| `natural_landscape` | 自然风景 | 川西/高山溪谷、青苔湿润花岗岩巨石、奔涌清澈溪流与白色水花、暗绿云杉林与晨雾远山空气透视 |

## 4. 可扩展性

- `design_scene_environment(..., use_llm=True, custom_brief=...)` 支持调用本地 `qwen4-35b-a3b` 对剧本专属道具、材质磨损和光照细节进行结构化增量扩展，同时在 LLM 不可用时无缝回退至确定性高质量影视美术规范。
