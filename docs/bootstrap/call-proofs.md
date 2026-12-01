# R06：直接拥有调用的源码模型

2026-11-30，R06 的直接拥有子集。函数层位于 [CallContracts.v](../../formal/coq/theories/CallContracts.v)，到 P1 的逐能力模拟位于 [CallSimulation.v](../../formal/coq/theories/CallSimulation.v)，实际 Cappu 导出器位于 [coq_calls.rs](../../bootstrap/src/coq_calls.rs)。调用者只按公开摘要检查；Coq 内已证明这个函数层到 P1 执行的投影与类型保持。Rust 解析 / 导出器、实际解释器与 C11 后端仍未验证；聚合、可选和借用等更广范围不由此推定完成。

## 范围与示例

```rust
linear concept A {}
linear concept B {}
class Ticket {}
extern fn strip(t: Ticket ~A +B) -> Ticket +B;
extern fn release(t: Ticket ~B);
fn relay(t: Ticket ~A +B) -> Ticket +B { return strip(t); }
fn cleanup(t: Ticket ~A ~B) { return release(relay(t)); }
```

每个函数恰有一个直接资源拥有参数；结果是 void 或同一名义资源类型。能力按名称映射为独立的自然数，不折叠成一张票或固定机器字。支持多能力、部分核销、原参数转发、尾调用、嵌套一元调用、无能力空壳，以及 void 的单位返回 / 隐式出口。例子中，relay 的调用者仅得到它声明的“核销 A、原对象携 B 返回”，cleanup 逐项履行 A、B。

源码体层使用 Forward、ReturnUnit、TailCall 与 CallThen。当前导出器只接受单条 return 或隐式 void 出口，CallThen 由嵌套调用产生。显式 let、多个输入、聚合 / Option、分支、循环、签发新身份、标量、借用及不可达后缀均报 E0002；语法与名称错误仍在解析阶段报告；所选范围内的能力分割和直接路由签名错误也可独立导出给 Coq。原型最多导出 256 个函数，解析 / 调用深度限额继续适用。

extern 必须显式绑定 consume，并声明非空的直接输入及核销项；Coq 另查其分割签名。issue / unit、未知绑定仍在此子集外，声明凭空增加能力不能通过检查。顶层 ~C 与等价的显式 ownership 子句均可声明核销，此处无聚合路径。未被其他函数调用的源码定义同样须检查。

## 检查与语义

签名记录名义资源类、入口 / 剩余 / 核销能力及是否返回对象。check_signature 独立检查入口无重复、入口与“剩余 + 核销”的多重集相等，以及 void 不能遗失剩余项。 显式 ownership 摘要另导出直接返回路由的原始数量，None 区分采用隐式约定。check_direct_routes / check_source_routes 检查仍有能力时恰有一条原值路由，全部核销后没有路由，并核对元数据与函数表长度一致。重复核销项保留为多重集，重复路由保留数量，不在导出阶段去重。全部核销仍可返回无能力空壳，不解释为对象析构。

body_runs 调用实际函数体关系；调用者的 infer_body 只查公开签名表，不读取被调定义。每个定义只能调用先前环境中的函数。导出器按依赖排序，将前向声明转换为词法函数索引。check_program 检查每个源码定义的推导摘要与声明一致，核销日志顺序可不同，身份 / 能力与次数不可不同。

TrustedDefinition 与 SourceDefinition 分开。前者的模型实现保留原身份、建立声明的剩余集合并记录核销；这给出受信原语的模型语义，**没有证明真实 C / Rust 宿主、设备配额或源码授权正确**。普通源码定义的契约由程序定理推出，不逐个假设为真。

| 定理 | 已机检内容 |
| --- | --- |
| check_signature_spec | 可计算检查与入口无重复、逐能力分割条件等价 |
| check_direct_routes_spec / check_source_routes_spec | 直接摘要的可计算路由检查与逐定义路由条件等价 |
| contract_conservation / original_identity | 摘要合法且实现履约时，输入义务恰在结果或日志中；返回对象保持原身份与精确剩余集合 |
| frame_conservation / modular_fragment_count | 调用者其余局部不变；连续调用逐“身份、能力”保持精确多重集计数 |
| checked_body_implements | 当前源码体推导符合声明；被调体履约前提明确列出 |
| checked_program_implements | 环境归纳消除普通源码被调体的外部假设，所有检查通过的定义都满足契约 |
| checked_program_total | 对匹配输入，有限无环程序存在正常执行，不能靠空执行关系通过契约 |
| checked_program_conservation | 程序任一函数的正常结果保持原身份 / 核销承诺及逐能力守恒 |

类、能力与身份是逻辑编号，不是物理地址、布局或 ABI。调用片段的逻辑 store 只用于 frame，源码函数体层单列。

## 到既有 P1 核心的逐能力模拟

旧 P1 的一个 VLive 只代表一项义务，不能用它代表整个多能力对象。新桥接对每个能力 c 生成一份 P1 程序：源对象携带 c 时映射为 VLive(id)，否则为 VSpent(id)；void 映射为 VUnit。各投影保留同一个原身份，只筛选该能力的核销日志，P1 的前插日志与源码顺序用反转关系对应。未出现的能力不凭空产生核销。

lower_program / lower_body 在 Coq 内以 continuation-passing 形式降低实际源码体，并按无环环境展开调用。caller 的 infer_body 仍只用签名，目标投影的展开不会增强调用者可用事实；这与用私有实现事实替代公开摘要的做法不同。选择背景见 [D017](../design-discussions.md#d017)。

| 定理 | 已证明的对应 |
| --- | --- |
| checked_program_simulation | 任一合法函数的源码执行，在每个能力的 P1 投影上到达同一续体；结果、核销日志及调用者 frame 对应 |
| checked_program_returns | 先选定同一次源码执行的结果 / 日志，再对所有能力建立目标正常返回；不能为不同能力拼接不同源结果 |
| checked_program_typed / compiled_function_checked | 所有投影通过既有 P1 类型规则 / 可执行检查器，不靠仅比较执行终值 |
| compiled_function_no_fault | 从类型匹配且账本平衡的入口出发，所有可达 P1 执行均不 Fault；复用既有 Safety 保持性 |
| compiled_function_no_trap | 检查通过且存在的函数只降低为顺序指令，不以 Trap 替代源码正常执行 |

回归覆盖 A 核销而 B 保留、组合清理各一次、不存在的能力、空壳返回，以及删核销、误核销和重复核销的目标对照。重复核销确实到达 Fault；Trap 虽可通过 P1 类型检查，却不满足这组源码正常返回对应，因此只证明目标类型化不足以替代执行模拟。

这是**Coq 内的语义投影族**，不是把同一原生对象复制成多个值，也不是当前 Rust / C11 编译器的新后端。它不定义 class / union 布局、一般堆、平台回收或全语言的前后端正确性。

## 导出与独立验收

```powershell
cargo build --offline --bin cappu
& ./build/stage0/debug/cappu.exe emit-coq-calls bootstrap/tests/coq_calls/partial.cappu --bind strip=consume --bind release=consume
python formal/verify_bootstrap.py
python formal/verify.py
```

emit-coq-calls 使用单独的名称解析入口，不运行 ownership::resolve 或函数体检查，也不调用 compile。入口 / 返回能力来自解析后的类型，核销项来自参数及直接 Consume 子句，路由数量来自直接 Route 子句。投影中的能力分割、重复核销、遗漏 / 重复返回路由和函数体错误由 Coq 计算；Rust 不写入预计算裁决。解析、名称与直接路径辨认、编号、排序及源码体缩约仍属于未验证的导出器。

整体裁决同时要求 check_program 和 check_source_routes。接受后从该合取提取原 check_program 证明，再应用既有履约、总性、P1 模拟及目标类型化定理；拒绝证明针对整体检查，不把只由路由元数据拒绝的源码误报为原函数体模型拒绝。

[固定清单](../../formal/call-cases.json)的十七项裁决和十八项边界独立于两个检查器，名义数据类继续明确排除。正例含部分核销链、空壳及前向调用；反例含假部分 / 全核销、不同名义输入及未清理剩余能力。每个正例生成履约、执行存在性、P1 模拟 / 类型化，以及同一源码结果对应整个投影族的定理；反例证明模型的布尔检查拒绝，不强化为错误源码必然故障。Coq 另有原身份替换、重复 / 缺失能力和 frame 回归。

新清单与旧 [P1 投影](coq-projection.md)分开统计，默认 formal/verify_bootstrap.py 同时执行；--case 仅选择旧投影专项范围。全部生成模块进入同一 coqchk -o 无假设 / 无不安全检查标记审计。

## 尚未覆盖的对应与后续范围

1. 直接拥有子集到 P1 的 Coq 内模拟已接通；到 Core-Cap 和完整 M1 的对应尚未建立。
2. 后续纳入局部 / 移动状态、多个输入、聚合字段与可选路径时，须保留独立拒绝和身份反例；当前模型 / 导出器仍明确排除这些构造。
3. 明确 Rust elaboration / 导出器与实际解释器的对应；源码对照是回归证据，不是所有程序的检查器等价证明。
4. 数值、引用、存储和 C11 后端继续各自建立义务，不从本子集守恒推出其正确性。

2026-11-30，[调用层首轮报告](../../build/verification/dcbda7b1819d4a468ed03d7e037a2b70/report.json)八项门槛通过：158 项 Rust 测试、两份实际原生清单、旧 P1 的 17 / 10 项与新调用层的 7 / 3 项裁决 / 边界，以及当时 16 个 Coq 模块的无假设审计。新增模拟模块的验收另行记录，不以该旧报告证明新模块。

2026-11-30，[模拟单元统一报告](../../build/verification/eb52589c184a4cc8898aeb6aa4493ff2/report.json)八项门槛通过，包含 158 项 Rust、两份实际原生清单、旧 P1 的 17 / 10 项与调用层的 7 / 3 项裁决 / 边界，以及全部 17 个 Coq 模块。接受的源码用例均生成 P1 模拟、目标类型化及同源结果投影族定理。报告 / 编译器哈希见 [roadmap](../roadmap.md)；验收后仅补文档证据，不改已验证源码。


## R3G-M3 独立签名复核

此前通用 resolve 会先执行 ownership::resolve，非法签名无法到达 Coq。该入口已与正常编译分开，正常编译仍执行原验证。新增固定源码含显式摘要正例，以及能力增加、遗失、剩余 / 核销重叠、重复核销、核销入口外能力、遗漏 / 重复路由、全部核销后仍路由和非法受信原语签名。清单分别声明签名、路由和原函数体模型的预期，生成独立 vm_compute 定理。旧函数体反例仍证明原 check_program 拒绝；遗漏和重复路由另证明原模型可接受而新增路由检查拒绝，不能用新增合取掩盖旧检查退化。新的路由条件没有补足多输入、聚合 / 条件路由或真实宿主实现的证明。

[本修正统一验收](../../build/verification/2013f83c7d05479997f4dfffe6157366/report.json)十一项通过，包含 416 项 Rust、72 个 bootstrap 固定用例、18 个组件输入与 14 个文件驱动场景。旧投影通过 17 / 25 项，调用投影通过 17 / 18 项，17 个核心模块通过 coqc / coqchk 及无假设审计。基线 f77511b 加工作区快照，288 份输入哈希复核一致；验收后只补本文、路线图和 review 跟进表的状态 / 证据，并修正文档换行。
