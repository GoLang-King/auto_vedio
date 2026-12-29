# V14.0-E 历史失败镜头对照

旧三秒中年女性 L1（A）中位身份 0.9238，新工作台全景母板重拍为 0.0871。背景更具体不弥补近景、面部及表演丢失。这一步不是同参 A/B。随后仅更改母板裁剪，保留人物、seed、时长和文字，状态 rendered_needs_review。 裁剪版 SFace 中位 0.2662，联合未通过。

Antigravity 引用的 V12.1 S03 是男性陈默反应，不是此中年女性。旧帧留存 historical-S03.jpg。

《说谎你就会爆炸》选历史失败 S07：同 C1 定妆、同 SC2 商厦场景、同 107 帧与原 seed，换为双参考并保留沉默情绪事件，调整背景文字。状态 native_retake_measured_pending_joint_review。原 S07 → 重拍 SFace 中位 0.0267 → 0.021，阈值 0.363，判定 False。 首轮被实际 73/107 帧差异拦住并保留失败；使用显式 RenderRequest.duration_s 重新生成，确认真实请求 107 帧后才测量。
