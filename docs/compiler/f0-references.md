# F0 引用实现前的调用期参考先验

状态：已冻结 Stage 0 参考行为，并接通 F0 直接引用参数的语法 / 签名元数据；完整引用类型身份、借用检查、引用执行及借用匹配尚未接通。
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

## 直接参数的语法与签名

解析器识别直接参数的 `&T` / `&mut T`，通过独立 `ReferenceType` arena 保留所指类型、`&` 与可选 `mut` 的原 token。
含此语法的序列化 AST 使用版本 7：保留版本 6 的全部 arena，再追加引用记录 `[type_token, borrow_token, mutable_token_or_null]`。
未含直接引用参数的程序继续使用原格式。引用标记与能力修饰分别按类型出现位置关联，不能因所指类型相同而合并。

`resource_types::type_reference(signatures, use_id)` 返回该类型出现位置的引用修饰；`TypeUse.kind / index` 仍只表示所指的基础类型。
名称与能力解析继续区分 struct / class / union 和 concept；引用能力是要求而非核销，所以借用参数上的 `~C` 拒绝，拥有参数的既有 `~C` 保留。
本单元不支持引用嵌套、引用字段 / 返回类型 / 局部类型注解，也没有完成引用与参数存活来源的类型身份。

`resource_bind` 只读转发修饰信息；`resource_model` 在构造完整存储类型之前以 phase 4 / code 10 指向 `&` 拒绝。
因此签名元数据成功不能形成借用已验证的 Model / Prepared / Checked，也不能把引用降为拥有值后进入清理或 C11。
后续接通完整类型及借用时才逐项解除守门。

[C4820–C4831](../../compiler/fixtures/references/signatures.json) 及
[专项](../../compiler/verify_reference_signatures.py) 分别核对语法 / 签名的模式、基础类型身份、能力 ID、原始位置与诊断，
并检查完整类型守门。查询程序由 Stage 0 编译，VM 与空 PATH 下的实际本机结果各自对照先验；不把查询程序的执行计作用户引用程序的执行。
专项接入资源签名门槛，`reference_borrowing_verified` 始终为 false。

```text
python -m compiler.verify_reference_signatures --cappu <stage0-cappu> --output build/verification/reference-signatures
```
