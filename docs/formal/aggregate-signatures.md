# 聚合与可选调用的签名验收（C1）

[CallAggregateContracts](../../formal/coq/theories/CallAggregateContracts.v)提供多叶签名的可判定检查与等价定理，以及在 `leaf_accepts` / `leaf_honors` 前提下的条件资源守恒。[证明范围](coq-model.md#r06-聚合与可选摘要路由扩展c1)不含函数体多叶模拟或 C11 翻译保持性。

## 入口与独立预期

```powershell
cargo build --offline --bin cappu
build/stage0/debug/cappu emit-coq-aggregates formal/fixtures/aggregate/pair_routes.cappu
python formal/verify_aggregate.py
python tools/quick_check.py --gate coq-aggregate
```

CLI 只接收单个源码路径，在 Rust 所有权验证之前导出有函数体定义的原始签名，不接受绑定或其他选项。`extern` 声明不作为待证明的签名导出；本门槛不验证外部签发或调用实现。项目输入、引用、向量、泛型及循环聚合显式返回范围不支持。已有直接调用 CLI 的行为保持原样。

[固定清单](../../formal/aggregate-cases.json)分别记录前端裁决、是否在投影范围内、完整叶结构 / 路由 / 核销列表，以及签名布尔预期。这些预期先固定，再与导出比较，不从前端或导出结果反向推导。15 个场景包括：

| 范围 | 场景 |
| --- | --- |
| 有效签名与前端正例 | 双资源组装与部分返回、`~A +B` 默认部分核销路由、嵌套可选核销、纯标量、按不同能力唯一匹配的聚合默认路由 |
| 无效签名 | 输入重复路由、多个输入争用输出、可选输入填必选输出、能力遗失、资源类不匹配 |
| 函数体证明边界 | 声明返回原票据，函数体核销原票据再签发另一张：前端拒绝、签名有效 |
| 明确范围边界 | 引用、向量、泛型、递归聚合；分别核对前端状态与 E0002，导出 stdout 必须为空 |

[验收器](../../formal/verify_aggregate.py)先检查前端和导出协议，再对实际生成的签名证明与固定完整结构相等、裁决与独立布尔预期相等，并应用 `check_agg_signature_spec` 证明有效或无效签名的命题。结构预期可捕获“恒定输出空签名”及遗漏默认路由等问题；函数体边界避免把签名证明误称为源码执行证明。

## 证据与失败分类

`coq-aggregate` 在全量注册表中依赖本次 release 编译器，核心检查不运行 Coq。单项命令显式记录 `profile: scoped`、`complete_acceptance: false`；全量报告另记录清单、模型、输入源码和生成 `.v` / `.vo` 的 SHA-256，完整保留生成文件、逐命令 stdout / stderr 与闭合审计结果。证据位于各次隔离的 build/ 验收目录，不复用旧产物。

缺工具或超时为未完成；前端裁决偏离固定预期为 `decision_mismatch`；范围或导出协议不符为 `profile_mismatch`；结构、布尔或目标命题无法编译、闭合假设或 `coqchk` 审计失败为 `proof_failure`。前三者均不能作为“Coq 正确拒绝”的证据。

专项报告 `c1-aggregate-second` 已通过 15 个场景：11 份实际生成 Coq（6 份有效签名、5 份拒绝签名）及 4 个范围边界，`coqchk` 无公理或不安全标记。首次实际编译固定结构反例曾捕获部分核销默认路由的遗漏，修复后通过；循环、深度及展开预算另由 Rust 回归验证。全量门槛及最终提交复审结果记录在 [PR #24](https://github.com/akemimadoka/Cappu/pull/24)。
