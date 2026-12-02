# 形式化验证

本目录是 Cappu 资源模型的 Coq 形式化，以及它与 Rust stage 0 的对照脚本。模块结构、推理规则、已证命题和覆盖边界见 [Coq 模型与证明范围](../docs/formal/coq-model.md)。

| 位置 | 内容 |
| --- | --- |
| [coq/theories/](coq/theories/) | 19 个 Coq 模块，逻辑命名空间 `ResourceCore`，包含 P1 最小票据演算、Core-Cap 扩展演算（代际区域、封存印章、调用步结果、动态向量、异步 DMA）、R09 Option 表示对应与 union / 显式变体规则 |
| [verify.py](verify.py) | 在临时目录编译全部模块和正反例，用 `coqchk` 审计假设 |
| [verify_bootstrap.py](verify_bootstrap.py) | 用 Coq 独立判定 Rust 前端导出的源码投影，见 [P1 源码投影](../docs/bootstrap/coq-projection.md) 与[直接调用证明](../docs/bootstrap/call-proofs.md) |
| [bootstrap-cases.json](bootstrap-cases.json) | P1 投影对照用例 |
| [call-cases.json](call-cases.json) | 直接调用层对照用例 |

需要 Python 3，以及提供 `coqc` 和 `coqchk` 的 Coq（已在 8.20.1 上验证）。在仓库根目录运行：

```sh
python formal/verify.py
python formal/verify_bootstrap.py
```

如果想读既能计算又有机器证明的例子，可以从这三个文件开始：[P1 最小用例](coq/theories/Examples.v)、[Core-Cap 综合用例](coq/theories/CoreExamples.v)、[修复与 DMA 回归](coq/theories/CoreRegression.v)。
