# q25_hotpath

## 现象与目标

列式变长整数块的热路径现在偏慢，30 万值一次解码要几十毫秒，且每次调用都要新分配缓冲。要求：五类输入结果与现状完全一致；同一块上比现状快 8 倍以上；单次调用堆分配次数为 0、新增峰值不超过 32 KB；解完后仍有多余字节或声明条数超限时返回确定错误标志且不 panic；近抵消与极端尺度下加权总和相对误差不超过 1e-12。

## 怎么跑

```bash
cd q25_hotpath && cargo test --release --offline -q
cd q25_hotpath && cargo run --release --offline --bin bench
```

- 所属领域：AI Infra 与底层算法
- 子方向：C/C++/Rust 极限性能优化
- 任务类型：功能开发
- 环境可复现等级：无外部依赖（离线）
