# F0 引用实现前的调用期参考先验

状态：仅冻结 Stage 0 参考行为；F0 引用类型、借用检查、引用执行及借用匹配尚未接通。
本单元沿用 [D018 / D019](../design-discussions.md#d018) 和
[Stage 0 引用子集](../bootstrap/references.md)，不新增语言裁决。

[C4800–C4814](../../compiler/fixtures/references/call-period.json) 在运行前写定结果和账本：

- 共享参数转发及调用结束后写入，精确同形同序引用、真实嵌入子对象。
- 独占字段更新、不同真实字段拆借用、隐式 / 显式重借用及共享弱化。
- 非 Copy 宿主的 Copy 字段更新保留原身份与线性义务；共享能力最低要求不核销宿主能力。
- 实参左到右求值：先读取 Copy 值再独占借用可行，先独占借用再读取重叠位置拒绝。
- 重叠共享 / 独占参数、经共享引用写入、字段重排及遗漏线性义务拒绝。

[参考专项](../../compiler/verify_reference_values.py) 分别将 Stage 0 解释执行与实际编译的 C11 本机程序
对照固定先验；本机副本在空 PATH 下运行。拒绝用例检查 `check` / `build` 的诊断代码、无运行事件和无 C / 二进制产物，
本单元不固定静态诊断位置。正常结果核对数值、事件顺序、原身份与逐项能力账本，不能只比较两端是否一致。
专项接入资源流验收，但结果始终保持 `mode=reference-only`、`f0_references_verified=false`。

独立运行（64 位宿主，需要 Stage 0 编译器与 C 编译器）：

```text
python -m compiler.verify_reference_values --cappu <stage0-cappu> --output build/verification/reference-values
```

后续先接通 F0 引用类型及稳定存储路径，再实现调用期共享 / 独占借用检查和消费者接口。
局部引用存活、返回来源、非 Copy 写入、切片、借用匹配及两阶段借用均不能由这些调用期先验推导为已实现；
[D061](../design-discussions.md#d061) 仍为建议，不能用它放宽当前实参冲突规则。
