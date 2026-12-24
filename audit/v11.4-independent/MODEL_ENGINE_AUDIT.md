# 视频引擎审计


运行态证据强于配置状态：`tela-serve.service` 的 ExecStart 固定 Ref2VA INT4、Pika `:1.0:branch`、dit/text W4A8、video VAE INT8、6 steps；journal 同时记录 Qwen3-VL INT4、音频/视频 VAE、LoRA branch attached 208 factor pairs，以及 ready。二进制实际为 0.5.21 (ABI v5)，与首选 0.5.4 不同。目标权重在独立 Codex weights 目录且 Tela 已 mmap 主模型，另两项完整文件 SHA 见 `evidence/logs/model_paths_and_units.txt`。

StoryVision `/api/inference/status` 报告的 config 仍是 Pi-H3 1.5、旧权重和 2 steps，与已运行 Tela 实例矛盾。该 endpoint 不能作为可信生产引擎证据。本轮未创建新的 Ref2VA 业务任务，也未做 3 次重复推理，故真实接入闭环、参考图实际入线、生成延迟及三次稳定性仍未独立验收。不得把目标模型加载等同于本轮业务端到端通过。


独立代码路径探针进一步发现：在 `STORYVISION_TELA_ENGINE=ref2va`、输入 `extra.steps=6` 并给出两张 `ref_paths` 时，`TelaBackend.build_http_payload()` 实际仍产生 `steps=2`、`sampler=piflow`，且 payload 没有参考图字段。代码位置为 `src/storyvision/plugins/video_tela.py:320-344`。该探针仅构造请求、未向 Tela 发请求或执行推理。它直接证明 HTTP 适配器没有按 Ref2VA 模式编译指定的采样与多参考条件，属于核心业务集成缺陷。原始探针输出：`evidence/model_requests/http_payload_probe.json`。
