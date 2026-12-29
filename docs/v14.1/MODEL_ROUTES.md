# V14.1 模型候选与已验证范围

| 候选 | 公开能力和授权来源 | 本机证据与决策 |
|---|---|---|
| Tela 0.5.21 / MiniMax H3 Ref2VA INT4 + Pika H3 Flex，6 steps | 本机正在使用的权重与实际服务配置见 local-capacity-and-v140-inventory.json。 | A/B 实际完成多次原生样片，适用于已证明有效的近景身份试验，未证明对话、复杂运动或时间精确控制。不得从处理结果推断商用许可。 |
| Wan2.1 VACE 1.3B | [官方模型卡](https://huggingface.co/Wan-AI/Wan2.1-VACE-1.3B)标 Apache-2.0，提供参考视频生成与视频编辑接口。 | 只读探测项目 Wan 后端不健康，指定工作流未配置，Comfy 模型目录无候选权重；没有在本机运行，不是生产备选。 |
| Wan2.2 TI2V-5B | [官方文档](https://github.com/Wan-Video/Wan2.2#run-text-image-to-video-generation)的示例路径需要至少 24GB 显存。 | 本机 8GB 不按该示例启动；量化/卸载路径未对照。 |
| LTX-Video 2B 0.9.8 distilled/FP8 | [官方模型卡](https://huggingface.co/Lightricks/LTX-Video#usage)列出对应权重及许可证。 | 没有本机原生结果；不能从同系列其它版本的授权、性能推断此版。 |
| Fun-CosyVoice3-0.5B-2512 | [官方模型卡](https://huggingface.co/FunAudioLLM/Fun-CosyVoice3-0.5B-2512)标 Apache-2.0。 | 未安装或试听；许可证不能替代说话人授权。没有克隆真人声音，没有调用付费服务。 |

本轮不改模型默认路线。具体建议：已测固定机位单人近景可实验性选真实首帧并先测身份；复杂身体动作和多人对话缺能满足控制的证据；有严格时间点的虚构花瓣特效应独立合成，而不是把秒数放进提示词就当模型能执行。没有可替代的已验证本地模型时保持待审，不静默改路线。旧 6/8 steps 证据仅用于提出假设，本轮未切换正式 Tela 常驻配置或量化精度。
