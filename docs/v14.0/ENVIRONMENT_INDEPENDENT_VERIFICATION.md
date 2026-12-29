# V14.0-E 独立产物复核

原交付目录逐一读取资产与原始视频，保存 SHA-256，原生 A/E/I/H 均解析实际请求与 FFprobe。

- E 实际两参考依次为黄色店面母板、人物定妆照。已分别重新编码为 data URI，校验有序 wire SHA-256。没有 first_frame；Tela 0.5.21，6 steps，seed 140888，73 帧，864×480，无音轨。89.4 s 为原记录。H 的 1024×576 原生媒体真实存在，不说明长期稳定。
- E 保住了黄雨棚、门窗、湿路，有远处人物走动。E 人脸匹配中位约 0.045，检查不可判，不能称保持原角色。
- **母板并不空。** 原图右侧门口有穿深衣、裤腿可见且提袋的人。仅母板组也出现人物，不能把 E 的人物来源归于第二参考，也不能宣称“完全隔离”人像背景。
- 夜晚道路资产目视是日间直射光。四角度黄雨棚的局部材质相近，但反打道路、柱子及窗门重复结构改变，并未证明同一空间。
- 未将私有参考媒体发送远端。人脸用本地 YuNet/SFace；独立模型对场景语义、遮挡和物理的全流程验证仍缺。

证据：handoff-audit-media.json、handoff-native-contact.jpg、handoff-plate-subject-enlarged.png、scene-plates-independent.jpg、native-trial-independent.json。
