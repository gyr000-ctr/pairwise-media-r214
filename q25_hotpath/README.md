# q25_hotpath

## 现象与目标

跑验收脚本时，列式变长整数块的热路径明显慢，同一块比基准慢一个量级，且每次调用都新分配缓冲。目标是：结果与基准逐项一致；同一块上比基准快 8 倍以上；单次调用堆分配次数为 0、内存峰值不超 32 KB；畸形块返回错误标志而不 panic；病态数值下误差不超 1e-12。

## 怎么跑

```bash
cd q25_hotpath && cargo test --release --offline -q
cd q25_hotpath && cargo run --release --offline --bin bench
```

- 所属领域：AI Infra 与底层算法
- 子方向：C/C++/Rust 极限性能优化
- 任务类型：功能开发
- 环境可复现等级：无外部依赖（离线）
