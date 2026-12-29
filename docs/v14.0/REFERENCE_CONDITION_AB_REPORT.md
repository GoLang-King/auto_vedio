# V14.0-E Ref2VA 控制变量复验

下列请求固定同一原创新提示词、6 steps、seed 140888、73 帧、864×480、禁用音频，核验实际参考顺序及显式首帧。与原交付 E 文本不同，此表不评价新旧提示词优劣。显存为后端采样 MB；单种子不能作为全局默认依据。

| 组 | 推理 s | 峰值 MB | SFace 中位 / 检出帧数 |
|---|---:|---:|---|
| portrait_background_removed | 86.42 | 6402 | 0.0839 / 25 （失败） |
| portrait_changed_dof | 96.30 | 6282 | 0.1995 / 23 （失败） |
| portrait_neutral_background | 90.97 | 6282 | 0.1270 / 18 （不可判） |
| portrait_only | 74.87 | 6472 | 0.0698 / 6 （不可判） |
| portrait_then_scene | 83.17 | 6282 | 0.2329 / 5 （不可判） |
| scene_first_frame | 91.89 | 6446 | 0.0601 / 23 （失败） |
| scene_only | 75.87 | 6567 | 0.0621 / 14 （不可判） |
| scene_then_portrait | 82.95 | 6472 | 0.0839 / 25 （失败） |

实际请求差异：
- portrait_only → scene_then_portrait: refs。
- scene_only → scene_then_portrait: refs。
- scene_then_portrait → portrait_then_scene: refs。
- scene_then_portrait → scene_first_frame: first_frame。
- scene_then_portrait → portrait_background_removed: refs。
- scene_then_portrait → portrait_neutral_background: refs。
- scene_then_portrait → portrait_changed_dof: refs。

仅人物图生成了不同红门头商店；两个双参考顺序都保留黄色门头及多扇玻璃，构图略有差异，未证明场景在前是唯一有效顺序。固定母板首帧明显保留广角；人物过小使近景表演不可验。母板含人，不能归因人物只来自第二参考。三种人像背景变体分别为近似描边透明、中性填充和额外数字模糊，均不是原生摄影视差或物理光圈实验。

原始视频、真实请求、资源在本地 trials/<组>/，对照表 native-trial-contact.jpg。
