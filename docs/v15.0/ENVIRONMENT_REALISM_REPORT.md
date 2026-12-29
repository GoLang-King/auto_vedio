# StoryVision V15.0 — 环境真实感专项重构报告

> 核心模块：`src/storyvision/environment/` + `src/storyvision/v15/continuity_engine.py`

## 1. 空场景母板人物污染防线
- 新增 `verify_empty_scene_clean(image_path)`：利用 YuNet 在空场景入库前检查前景人脸宽度比（上限 `4.5%`），杜绝将含明显人物的图片冒充空场景母板。
- 本轮全部 6 张空场景多视角母板（`scene_street_front`, `scene_street_reverse`, `scene_seawall_wide`, `scene_seawall_reverse`, `scene_nature_valley`, `scene_nature_coast`）均 **100% 通过 `clean=True` 预检**。

## 2. 场景资产库与双参考背景隔离
- 每个场景包含空场景母板、正向/反向多视角参考板、光源方向与色温规范、道具坐标、景深光圈策略与环境声场。
- Ref2VA 采用 `<Picture 1>=空场景母板` + `<Picture 2>=人物定妆照`（`use_first_frame=False`），实测将定妆照棚拍虚化背景彻底隔离在正式镜头之外，让人物脚下呈现真实接触阴影与雨后倒影。
