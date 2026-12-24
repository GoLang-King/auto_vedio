# 性能与资源审计


采样时系统内存约 23GiB，Swap 8GiB 中约 7.9GiB 已用。GPU RTX 4060 Laptop 8GiB，Tela health 报告约 1.24GiB 可用；进程峰值 RSS 约 3.38GB。Tela journal 记录启动约 3.57秒、Ref2VA weight stream 11.4GiB (28/50) 与 LoRA branch attach。没有本轮新推理 latency/峰值序列，也没有三个连续任务或长期资源泄漏测试。资源稳定性不能判为已通过。
