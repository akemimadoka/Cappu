# F0 引用实现前的调用期参考先验

状态：已冻结 Stage 0 参考行为，接通 F0 直接引用参数的语法 / 签名、显式完整类型身份及普通函数体类型；已单独检查引用实参间的调用期访问冲突；直接引用参数程序已经[接入 Prepared / Checked 并由 F0 执行](f0-reference-execution.md)；[局部借用与最后使用](#局部借用与最后使用)及[直接引用返回](#直接引用返回)已接通。视图、聚合引用结果及借用匹配尚未接通。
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

下文记录稳定借用路径和调用期冲突检查的接入范围，完整消费者接口待做。
返回来源、非 Copy 写入、切片、借用匹配及两阶段借用均不能由这些调用期先验推导为已实现；
[D061](../design-discussions.md#d061) 仍为建议，不能用它放宽当前实参冲突规则。

## 直接参数的语法与签名

解析器在各类型位置识别 `&T` / `&mut T` 与切片 `&[T]` / `&mut [T]`，通过独立 `ReferenceType` arena 保留所指类型、`&`、可选 `mut` 与切片方括号的原 token；参数等类型记录本身只保留所指类型 token。
除标量流水线的共享 `&u8` / `&[u8]`（[B38](f0-typed-ir.md#共享切片)）外，引用都计入资源语法。
含引用记录的序列化 AST 使用版本 8：保留版本 6 的全部 arena，再追加引用记录 `[type_token, borrow_token, mutable_token_or_null, open_token_or_null, close_token_or_null]`；版本 7 的三字段记录不再产生。
不含引用类型的程序继续使用原格式。引用标记与能力修饰分别按类型出现位置关联，不能因所指类型相同而合并。

`resource_types::type_reference(signatures, use_id)` 返回该类型出现位置的引用修饰；`TypeUse.kind / index` 仍只表示所指的基础类型。
名称与能力解析继续区分 struct / class / union 和 concept；引用能力是要求而非核销，所以借用参数上的 `~C` 拒绝，拥有参数的既有 `~C` 保留。
资源签名只开放直接参数：切片以及字段 / 返回类型 / 局部类型注解上的引用由 `resource_types` 以 phase 2 / code 10 指向 `&` 拒绝，引用嵌套是解析错误。
本单元也没有完成参数存活来源的证明。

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

## 显式引用类型身份

`resource_model::analyze_reference_types(source)` 和 `resolve_reference_types(bound)` 形成同一 Types owner 的规范化身份，
不开放普通源码工厂。内部 Type 的 kind 4 / 5 分别表示共享 / 独占描述符，base 指向带有完整能力要求的所指类型；
描述符自己的字段、投影和拥有能力表均为空。共享描述符可 Copy，独占描述符不可 Copy，两者均可 Discard；
这些属性不复制、移动或核销所指对象的身份与线性义务。

规范化以所指完整类型 ID 及引用模式为键。已有同形同序的透明结构引用复用身份，重排结构及不同名义类不合并；
能力要求按既有集合规则规范化，`&T +A +B` 与 `&T +B +A` 共用身份，`&T +A` 与它们保持不同。
引用、独占引用与拥有值三个完整类型身份不能互换；本单元没有实现能力最低要求的借用转换。

普通 Model 入口仍以 4/10 指向 `&` 拒绝；显式引用 Model 进入 `resource_typed::check` 时，中央守门以 5/10 指向 `&` 拒绝。
契约工厂也不能由此产生可升级的 Contracts / Prepared / Checked。不能把类型身份或 Copy / Discard 属性当成借用路径、
别名权限、初始化或调用效果的见证。该范围不涉及引用的物理布局或 C ABI。

外部声明（含 `unsafe extern fn`）没有 FFI 借用契约。显式引用模型在完成类型解析后，
对直接引用形参或按值携带引用的记录形参，在形参名处报 4/10。此检查先于宿主授权。
普通源码函数仍可接收直接引用。切片等更早超出范围的类型保留原有诊断。

[C4840–C4856](../../compiler/fixtures/references/model.json) 与
[专项](../../compiler/verify_reference_model.py) 对直接 / 显式分层工厂的完整类型 ID、所指能力、Copy / Discard 及空拥有表逐项比较固定先验，
并尝试普通入口、显式 Model 到 BodyTypes / Contracts 的升级。VM 与空 PATH 实际本机查询分别核对，
接入完整资源类型门槛；`reference_borrowing_verified` 仍为 false。

```text
python -m compiler.verify_reference_model --cappu <stage0-cappu> --output build/verification/reference-model
```

## 显式普通函数体类型

`resource_typed::analyze_reference_types` / `check_reference_types` 在显式 Model 上解析引用参数的普通类型，
包括 `*p`、自动解引用的字段投影 `p.x`、显式 `(*p).x`、真实嵌入字段路径，以及相同完整引用类型的参数转发。
解引用使用独立 kind 16 节点，其结果类型是描述符 base；字段路径继续引用同一 owner 的真实字段，
不会将描述符当成包含这些字段的拥有聚合。其正常完成状态沿用被解引用操作数。

本单元不检查借用权限、独占重借用、初始化 / 移动、可写性或所有者能力，不能将普通类型成功当作允许读取 / 写入所指值。
直接转发要求完整类型一致，或满足下文的直接实参共享弱化条件。显式共享实参的范围见下文。
普通 BodyTypes 入口保持原有 5/10 守门；显式 BodyTypes 尝试 `resource_storage::prepare` 时，
中央工厂在 6/10 指向 `&` 拒绝，所以不能升级到 Prepared / Checked 或执行计划。

[C4860–C4873](../../compiler/fixtures/references/body-types.json) 和
[专项](../../compiler/verify_reference_body.py) 对直接 / 显式工厂的节点类型及真实字段路径比较固定先验，
核对非引用解引用、错误字段、结果类型冲突的诊断位置与共享转发的来源类型，并尝试升级 Prepared。
直接按值匹配引用描述符（`match p`，`p: &V`）也显式拒绝；不能沿描述符 base 冒充拥有型变体，借用匹配仍待接通。
VM 与空 PATH 本机查询分别验收，专项接入普通资源类型检查门槛；`reference_borrowing_verified=false`。

```text
python -m compiler.verify_reference_body --cappu <stage0-cappu> --output build/verification/reference-body
```

## 引用参数的来源路径

`reference_paths::analyze` / `resolve` 消费并拥有显式 BodyTypes，形成独立的 Paths owner。
每个位置记录来源类别与 ID、所属函数、来源模式、所指类型及完整真实字段路径。
字段路径规范化后，`p.x` / `(*p).x` 与提升字段 / 显式嵌入字段路径共用位置；解引用本身不创建一份所指对象。
`Value.view` 表示引用描述符的所指位置，`Value.place` 表示经引用访问的值位置，二者不混用。
仅一次初始化的引用局部传播来源元数据。可重新绑定的引用局部（含未使用的 let mut）在声明处以 6/10 报范围不支持，避免将初始化来源误当成重赋值或分支汇合后的来源。普通可变局部不受此限制。从借用处复制到普通局部的值不继承原存储地址。

这些参数 ID 是静态来源标签，不是运行时地址：不同参数编号不能证明所指对象不重叠。
共享 / 独占模式也不是借用权限见证；本单元没有检查初始化、别名冲突、最后使用、独占重借用或实际调用效果。
同一来源的真实字段路径可以用于后续前缀 / 重叠判断，但这里不提供已判定互不别名的接口。
完整路径仍沿用 128 步工程上限，不能把前缀截断当作成功。

Paths 的函数体与表均为私有，只提供只读查询，没有转换到 Prepared / Checked 的工厂。
普通资源存储守门保持，因此本表不进入清理或用户 C11 执行。
[C4880–C4891](../../compiler/fixtures/references/paths.json) 与
[专项](../../compiler/verify_reference_paths.py) 核对来源、相同路径去重、两种视图、复制值及非 Copy 宿主的真实字段，
并实际检查私有表访问与向 Prepared 转换被拒绝。直接 / 显式工厂的 VM 与空 PATH 本机查询分别对照固定先验，
专项接入资源普通类型检查门槛；`reference_borrowing_verified=false`。

```text
python -m compiler.verify_reference_paths --cappu <stage0-cappu> --output build/verification/reference-paths
```

## 直接调用中的显式共享借用

显式 BodyTypes 用 kind 17 表示直接调用实参 `&x`、`&x.field` 或 `&*p`。
`index` 是共享形参的完整描述符类型 ID，`left` 是被借用的位置表达式。
求解后检查该位置的类型与形参所指类型完全一致。位置必须以参数、普通局部或解引用为根。
不支持借用临时值、嵌套引用或隐式改变能力集合。显式独占实参另见下文。
[C4910–C4918](../../compiler/fixtures/references/body-types.json) 覆盖上述直接共享实参、类型不符与范围诊断。
其中 C4917 的立即解引用可通过 Stage 0，F0 在此阶段以 5/10 报范围不支持；C4916 的局部借用自 A4c-R4a 起接受（见[局部借用](#局部借用与最后使用)）。

Paths 以 `(local, root)` 区分局部与全局参数编号。模式 0 表示自有存储，
1 / 2 分别表示来源形参的共享 / 独占签名。自有存储按显式借用需求建立位置，沿根到叶重放真实字段路径。
从引用投影或解引用再次取共享引用时复用原位置，所以 `p: &mut usize` 的 `&*p` 来源仍为模式 2，
实参类型为 `&usize`。来源模式不能用于授予写权限。
[C4900–C4904](../../compiler/fixtures/references/paths.json) 核对自有参数、局部副本、重借用与提升字段路径。
上述两组均由本页对应专项运行。Paths 本身不判断调用期重叠与存活，普通存储入口继续拒绝升级。

## 调用期间的实参冲突

[调用检查器](../../compiler/src/reference_calls.cappu) 消费同一 Paths 内的节点与位置。
它按表达式后序遍历，在调用目标入栈时记下当前借用数，按实参链接校验每个实参完成的次序。
引用实参完成时立即保护所指位置，调用结束时仅释放该层新增的借用。
因此 `g(*p,p)` 可以先读后独占，`f(p,*p)` 与 `f(p,read(&*p))` 则在后一个实参冲突。
借用模式由实参语法和形参模式共同决定。投影基底不单独读取，冲突比较使用完整真实字段路径及其前缀。

同源重叠且至少一方独占时返回 6/11。按 D019，函数体在声明的入口权限下检查。
仅当两个不同根确属同一函数的引用形参、模式与签名相符且至少一个入口独占时，
调用检查可依赖入口互斥（C4930）。共享形参仍可别名。每处直接调用都检查实际来源，
不会因被调方形参不同而允许传入重叠位置。无法确认入口条件时仍报 6/10。
[C5061–C5070](../../compiler/fixtures/references/calls.json) 覆盖转发、共享弱化、显式重借用、
局部复制与调用方字段重叠。入口条件不导出后端 noalias，也不证明外部调用者满足前提。
本入口支持具名按值匹配语句，尚未覆盖非 Copy 移动、局部最后使用与语句写入。
`check` 只统计调用、共享与独占实参数及同时保护的峰值。`accesses` 返回私有的 `Accesses`，另外按检查顺序列出每个受保护的引用实参（A4c-R 首片）：实参表达式开始借用，调用表达式结束借用，`place` 指向 Paths 中的来源位置，`exclusive` 为访问种类，只有独占借用可以写入。它只提供 `counts` / `loan_count` / `loan` 只读查询，不能升级到 Prepared 或 Checked。语句写入与独占引用移动见下文，借用匹配不在其中。
[loans.json](../../compiler/fixtures/references/loans.json) 对 7 个已接受的调用夹具固定借用行（调用与实参位置、实参序号、来源函数 / 根 / 字段深度、访问种类）；其余已接受夹具的借用数须等于共享与独占实参数之和，拒绝夹具须报同一诊断。
`Accesses` 也按目标表达式顺序列出可达的引用写入（`write_count` / `write`）：经独占引用形参的赋值语句，记录目标表达式、右值与写入的 Paths 位置。可达性与调用检查相同：已知假分支、`while false` 的循环体和 return 之后的语句不写入，循环体中的写入按语法只记一次；局部存储的写入不是引用写入，不列出。这张表只描述写入效果，不证明局部引用的存活或别名。当前子集里共享引用局部只能复制共享形参，不会与经原参数的写入共存；独占引用局部的移动见下段。
`accesses` 还检查独占引用的移动（A4c-R 第三片）：按 D019，无注解的 `let q = p` 移走独占引用 `p`，此后读 `p`（或在 `q` 继续移走后读 `q`）报 6/13，对应 Stage 0 E3001。函数体按语句顺序遍历，已知条件、`return` 后的死代码和正常完成判定与写入表相同；任一分支或匹配臂的移动在汇合后仍算移动，循环按回边重复到入口状态稳定，并在每轮重读条件。实参位置的独占引用仍是短重借用，不算移动。局部借用表达式的最后使用前访问冲突见[下文](#局部借用与最后使用)。每个函数至多跟踪 32 个独占引用根，超出报 6/10。[C5156–C5170](../../compiler/fixtures/references/calls.json) 固定移动后经原名 / 新名读取、链式移动、返回分支、汇合、死分支、循环回边、`while false`、匹配臂和同一表达式内的读取，均与 Stage 0 的接受或 E3001 一致。
[writes.json](../../compiler/fixtures/references/writes.json) 复用 [write-types.json](../../compiler/fixtures/references/write-types.json) 中 9 个已接受源码，另以 C5150–C5155 固定死分支、return 后语句、`while false`、循环体、匹配各臂及嵌套块 / 已知真分支的写入；新源码须由 Stage 0 接受。调用夹具均不含引用写入。

[C4920–C4939](../../compiler/fixtures/references/calls.json) 覆盖实参顺序、共享重借用、提升字段、
构造器内部读取、嵌套与顺序调用释放。 [专项](../../compiler/verify_reference_calls.py)
核对 Stage 0 的接受结果或 E3006 首诊及位置，逐例比较 F0 直接和分层入口的 VM 与空 PATH 本机查询。字段读取冲突指向整条路径的起点，例如 `p.x` 中的 `p`。
资源 typing 门槛包含该专项，完整借用验收仍为 `reference_borrowing_verified=false`。

```text
python -m compiler.verify_reference_calls --cappu <stage0-cappu> --output build/verification/reference-calls
```

## 直接调用中的显式独占实参

解析器保留 `&` 和 `mut` 两个位置（[C4959](../../compiler/fixtures/aggregate-layout/parser.json)）。
显式 BodyTypes 用 kind 18 表示 `&mut place`，要求引用形参且所指类型精确一致。
[C4960](../../compiler/fixtures/references/body-types.json) 固定 `&mut *p` 的节点与类型，并验证普通 Prepared 入口仍拒绝升级。

Paths 允许借用 `let mut` 的自有存储或沿独占引用重借用。不可变局部、按值参数和共享父引用在取借用处报告 6/12。
对于独占实参涉及的局部，普通读取也记录该局部自己的存储位置；复制出的新局部不会继承原地址。
调用检查比较最外层的真实投影路径，允许拆借不相交的字段。祖先、后代、提升字段和显式路径重叠时仍报 6/11。

[C4940–C4958](../../compiler/fixtures/references/calls.json) 由调用专项覆盖，前四项复用 C4808–C4811 的源码。
核对 Stage 0 接受、E2007 或 E3006，并验证 VM 与空 PATH 本机查询的结果和诊断位置。
仅检查实参期间的来源、可写性及冲突。尚未实现被调函数写入效果或引用程序执行。

## 直接实参的共享弱化

[Stage 0 的独占参数转发](../bootstrap/references.md#独占参数与固定存储更新)区分调用中的两种保护。
对 `f(a:&usize,b:usize)` 和 `p:&mut usize`，`f(p,*p)` 允许后续读取，
而 `f(&mut *p,*p)` 在第二个实参报告 6/11，对应 Stage 0 E3006。

- 直接传入形参或局部名时，读取节点保留绑定自身的完整类型。类型求解完成后，
  仅允许所指类型完全相同的独占描述符向共享形参转发。调用按形参模式建立短重借用。
- 显式 `&mut place` 仍检查可写性，kind 18 节点的类型表示交给被调函数的视图。
  即使该视图是共享的，`argument_exclusive` 也会在本次调用结束前保持独占保护。

这项转换不适用于赋值、返回、跨所指类型或共享到独占的转换。路径来源保持原身份。
[C4872、C4961–C4966](../../compiler/fixtures/references/body-types.json) 核对绑定类型、显式实参类型及不合法的转换。
[C4967–C4978](../../compiler/fixtures/references/calls.json) 对照调用期间的冲突、可写性、嵌套与调用后再次使用。

## 已知短路右项

调用检查器按布尔字面量、逻辑非及已知左项的逻辑与 / 或计算静态真值。
已知短路的右项标为不执行，并向其子表达式传播，覆盖嵌套调用目标、实参和构造字段。
扫描这些节点时不产生访问、借用或调用栈帧。未知条件仍检查右项可能发生的冲突。
调用计数和保护峰值仅包含此分析下可执行的节点，不是运行时次数。

[C4980–C4990](../../compiler/fixtures/references/calls.json) 覆盖跳过与实际执行的共享读取、
逻辑非、未知条件、嵌套调用和构造器。普通类型、可写性与来源检查仍先执行。
语句控制流与按值匹配见下文。

## 语句控制流中的调用可达性

调用检查先从每个非 extern 函数的根块出发，按语句顺序标记表达式。
已知 if 分支和 while false 的死分支不产生调用检查，return、确定无正常出口的块与 while true 阻断后续语句。
未知 if 两侧及可能执行的循环体均检查。每个语法调用最多计数一次，计数不代表运行时循环次数。
普通类型与路径分析继续覆盖整个函数体。

具名按值匹配语句检查判别表达式中的调用，并按定型阶段的首次覆盖结果访问各臂的块。
通配臂遮蔽的后续模式不产生调用保护。所有可达臂均返回时，后续语句不再产生调用。
[C5030–C5039](../../compiler/fixtures/references/calls.json) 覆盖判别表达式及臂内冲突、提前返回、
条件死分支与各臂计数。这里不按运行时标签进一步精化，不开放产值匹配或借用匹配。

表达式子节点查询以 `Some(0)` 表示已知叶子，`None` 表示遍历规则尚未支持。
调用检查在计算可达性前核对所有表达式；遇到未知种类报告 6/10，死分支也不豁免。
新增表达式必须先补齐遍历规则，不能因默认子节点数为零而漏查内部调用。

[C5000–C5011](../../compiler/fixtures/references/calls.json) 固定常量分支、未知分支、循环、
嵌套块与提前返回的行为，并逐项核对 Stage 0。


## 直接独占参数的所指值写入类型

显式引用 BodyTypes 接受直接独占参数的 `*p = value`、`p.field = value` 和
`(*p).field = value`，包括嵌套真实字段。绑定层检查根参数具有独占引用修饰，
普通类型求解把目标表达式与右值联系起来，保留字段 / 解引用的既有诊断顺序。
对引用所指值写入不产生表示“重绑定参数”的 `Target`：该表继续只记录可变局部。
共享参数、按值参数的字段写入、不可变局部及参数变量重绑定继续拒绝。
经独占引用局部的写入（`*r = v`、`r.f = v`）见[局部借用](#局部借用与最后使用)；经共享引用局部写入以 5/10 拒绝（Stage 0 为 E2007）。
可变绑定的推断类型若仍为引用，字段写入在类型求解后以 5/10 指向根局部拒绝；
从所指值复制得到的普通可变局部是独立存储，其既有字段写入保持可用。

此处只证明所选写入的绑定和普通类型约束，不证明借用存活、初始化 / 移动、
写入后的能力或原身份效果，也不提供引用执行。普通 Model / BodyTypes 入口及
显式 BodyTypes 到 Prepared 的中央守门保持不变。

[写入专项](../../compiler/verify_reference_writes.py) 使用
[独立先验](../../compiler/fixtures/references/write-types.json)，分别核对直接和分层工厂的
写入数、目标 / 右值类型、局部 Target 数及拒绝位置；Stage 0 裁决、VM 与空 PATH
实际 C11 本机查询各自核对，并尝试将成功的引用写入升级为 Prepared。
该专项由 reference-body 接入资源 typing 门槛，报告仍保留
`reference_borrowing_verified=false` 与 `user_codegen_verified=false`。

## 引用程序与元素视图的执行先验（B9 / B10）

[C5100–C5127](../../compiler/fixtures/references/execution.json) 在 F0 引用执行接通前写定 Stage 0 行为，
号段 C5100–C5149 留给 B9 / B10。返回值、事件顺序及账本均由手算得出，运行前写入：

- 循环中经独占参数累加、多层重借用链、被调函数的字段写入对调用方可见、不相交字段的两个独占实参。
- 共享读取真实嵌入子对象、每轮新建共享借用、独占 / 共享调用交替及条件写入。
- 线性宿主在循环中更新 Copy 字段后保持原身份并核销一次；观测事件按调用顺序出现。
- 被调函数先写入所指值再除零陷入（E4010，固定字节位置）。
- 独占借用不可变局部（E2007）、经引用覆盖带线性义务的字段（E3002）、部分移动后借用整体（E3001）。
- 视图（C5114–C5122，Copy 元素）：共享视图循环求和、独占视图逐元素写入、子切片写入对向量可见、原地交换反转、
  经元素视图更新 Copy 记录字段、嵌套共享子切片；写入后越界读取陷入（E4006）；视图存活时改变向量长度（E3006）、
  不可变向量取独占视图（E2007）。
- 线性元素视图（C5123–C5127，L21）：共享视图读取、独占视图原地更新 Copy 字段、经视图 `replace` 整个元素并路由旧票，
  核对逐票签发与核销顺序；经视图覆盖仍带义务的元素（E3002）、经共享视图移出元素（E3005）。

[执行专项](../../compiler/verify_reference_execution.py) 与调用期专项使用同一检查器：
Stage 0 解释执行与实际编译的 C11 本机程序（空 PATH 副本）分别对照先验，陷入用例要求两端以退出码 3 和相同位置报告；
拒绝用例检查 `check` / `build` 的诊断代码及无产物。专项接入资源流验收，结果保持 `mode=reference-only`、
`f0_references_verified=false`。C5100–C5113 的 F0 执行差分见[引用程序接入 Prepared / Checked](f0-reference-execution.md)；视图（B10）待 F0 视图静态检查接通后用同一组先验差分。

```text
python -m compiler.verify_reference_execution --cappu <stage0-cappu> --output build/verification/reference-execution
```

## 局部借用与最后使用

A4c-R4a 开放函数体内的局部借用：`let r = &x` / `&mut x`、经引用局部的投影借用（`&mut r.f`、`&*p`），以及带注解的重借用 `let v: &T = q` / `let v: &mut T = q`。注解为共享引用时，独占名称按调用实参的同一规则弱化为共享视图；类型检查后再核对两者所指类型一致。无注解的 `let q = r` 仍按 D019 移动独占引用。

`reference_loans` 与移动检查均在 `reference_calls::accesses` 中运行。局部借用和实参间冲突同时出现时，以源码位置较早的冲突定位。

- 每个函数为引用类型局部分配槽位，借用初始化创建贷款（所指位置、独占性、持有者组）；经持有者再借用或复制 / 注解重借用时加入来源的组，注解重借用另以自身为持有者创建贷款。
- 逆向存活按语句、表达式求值顺序、已知条件剪枝、`return` 截断和循环回边不动点计算。引用实参的持有者保持存活至调用返回。直接引用结果经多层调用转发时，按各层摘要选择实际来源。按值读出的标量只在读取时使用原引用。
- 按位置赋值时，写入发生在右侧求值后。`*m = rhs` 的目标引用及其来源必须在右侧保持存活，`*m = *m + 1` 允许经同一持有者访问。`q.y = *m` 不会在右侧之前读取 `q.y`。若 `m` 独占借用 `q.y` 并在右侧最后一次使用，写入时借用已结束；后续还要使用 `m` 则拒绝写入。同一语句有多处冲突时，按求值次序报告第一处，因此右侧读取先于写入，右侧 `match` 分支块内的访问也是如此。
- 直接传递或移动引用名称时也要检查所指位置。以 `let q = &*a` 为例，若后续还需 `q`，传 `a` 给独占形参或移走 `a` 均冲突，传给共享形参则允许。若 `q` 是独占子借用，共享读取父引用也冲突。带注解的局部按目标类型判断共享弱化，显式 `&mut` 保留独占检查。
- `&mut` 的操作数沿途经过任何 `&T`（包括弱化得到的共享局部、共享结果与共享叶）时报 6/12（E2007）。规范位置只说明所指存储，不说明途经引用的权限。
- 存活贷款与访问重叠且任一方独占时报 6/11（E3006），位置为整条访问路径的起点；经贷款持有者自身的访问不冲突。经引用形参或解引用的访问使用所指位置参与比较。
- 每个函数至多 32 个引用局部或贷款，超出报 6/10。

[locals.json](../../compiler/fixtures/references/locals.json)（LR-01–LR-136）收录 Stage 0 `local_references` 测试中的完整程序及补充用例。接受用例由 F0 生成 C，以 `-Wall -Wextra -Werror` 编译执行，输出与 Stage 0 一致；E3006 / E3001 拒绝的代码与位置均与 Stage 0 一致。由 [verify_local_references.py](../../compiler/verify_local_references.py) 在资源流程门槛中执行。

已知差异：经共享引用局部写入报 5/10 而非 E2007；Stage 0 报 E0002 的输入不在两端一致性承诺内；注解类型不符的位置沿用现有类型检查约定，指向注解。

### 作为值使用的 match 分支

分支的尾表达式和块内语句分别保存在语法树中。语句可以正常结束时才会求值尾表达式。移动检查先处理语句再处理结果，最后使用分析按相反顺序进行。每个可达分支都从同一份后续存活信息出发，独立计算到分支入口，再合并到被匹配值处。例如 `let r = &mut x` 的持有者在匹配之后仍要写入时，分支直接返回 `x + v` 和先执行 `let a = x` 都应在读取处拒绝。

[match-tails.json](../../compiler/fixtures/references/match-tails.json)（MT-01–MT-20）随局部引用专项执行，覆盖嵌套分支、短路、调用、移动、最后使用和不可达结果。反例对照 Stage 0 的错误类别和位置，并检查没有输出 C 文件。正例编译运行生成的 C11，比较完整返回记录。

这一组用例只验证局部借用和分支内部的调用。较早实参持有借用、后续实参进入匹配分支的情况由 [#351](https://github.com/akemimadoka/Cappu/issues/351) 跟踪。直接在分支内解引用外层局部引用时，若初始化节点编号晚于使用处，F0 路径解析仍可能提前拒绝。

## 直接引用返回

A4c-R4b 接通 `ensures borrows { return <- p.path; }` 的直接引用结果（语言规范“直接引用返回的公开固定来源摘要”）。

- 解析：`ensures ownership` 与 `ensures borrows` 可按任意顺序各写一次；普通（非契约）入口遇到 borrows 摘要以 2/10 拒绝。只有带 borrows 摘要的函数结果可以是引用类型，否则仍为 2/10（Stage 0 E0002）。
- 签名：`reference_returns` 解析摘要，要求恰有一条 `return <- 形参路径`，来源为借用形参，字段路径存在且终点类型与结果所指类型一致，独占结果只能来自独占形参。违反时契约阶段报 7/11（Stage 0 E2010；Stage 0 位置在函数起点，F0 指向出错的摘要记号）。逐叶结果路径见下一节。
- 类型：`return &p.x`、返回独占名称或 `&mut *p` 作为共享结果时与注解 `let` 相同地弱化。非泛型函数的独占引用结果在注解 `let` 与共享结果处同样可弱化，来源仍按独占持有。
- 定义处：每条可达正常返回的视图须恰为声明形参的所指位置加摘要路径，否则在 `return` 处报 6/15（E3010）。
- 调用者通过摘要投影得到结果的实际视图，另行保留来源实参的借用范围与独占性。若 `yb` 从 `&mut p` 返回 `p.y` 的引用，`set(yb(&mut p), p.x)` 在读取 `p.x` 时报 6/11。若来源仅为 `&mut w.l`，则允许读取 `w.r.x`。多层调用逐层只沿摘要指定的实参延续借用。
- 局部绑定的来源借用延续到持有者或其派生引用最后一次使用。作为外层实参的临时引用保留来源借用至外层调用完成，已读成标量的值不再保留引用。非泛型调用返回的独占引用可传给所指类型相同的共享形参，原独占来源仍受保护。实参记录中的位置保持为实际投影，不扩大被调方的读写范围。
- 调用期检查另修正：移动非 Copy 局部或按值形参时，与以该变量为根的活动实参借用冲突（`observe(&t, release(t))` 报 6/11）。

[returns.json](../../compiler/fixtures/references/returns.json)（RR-01–RR-115）收录 Stage 0 `returned_references` 测试中的完整程序及补充用例，由 [verify_reference_returns.py](../../compiler/verify_reference_returns.py) 在资源流程门槛中执行：接受用例由 F0 生成 C 并以 `-Wall -Wextra -Werror` 编译执行，输出与 Stage 0 一致；E3006 / E3005 / E3010 的代码与位置均与 Stage 0 一致，E2010 核对代码。

已知限制：经能力子集视图借用（`&Ticket +Live` 借用 `Ticket +Live +Ready`）仍报 5/10；重借用返回临时值（`&*f(&x)`）报 5/10（Stage 0 E0002）；`Option<&T>` 及外部引用返回不支持；F0 本机代码不含 Stage 0 的返回地址守卫。

## 逐叶记录引用结果

A4c-R4c 接通 D077 的标量引用叶：`type` 记录的字段可为 `&T` / `&mut T`，结果为这类记录时按叶写 `ensures borrows { return.a <- p.x; return.b <- p.y; }`。

- 类型：只有 `type` 记录（kind 1）的字段可为引用；含引用叶的记录可以再作另一个 `type` 记录的字段，叶按完整字段路径区分；作 `class` / 联合体字段报 4/10，全部数据定义的嵌套叶路径合计超过 4096 条也报 4/10。含 `&mut` 叶的记录不是 Copy。构造器字段可用借用初始化。
- 签名：结果为记录时每个引用叶恰有一条子句，嵌套叶写完整路径 `return.h.a <- p.x`；不能多写非引用叶、重复叶或整体 `return <- p`；同一形参的两个独占叶来源路径须按字段互不为前缀；直接引用结果不能写叶路径。违反报 7/11（E2010）。含引用叶的记录结果缺少摘要报 7/10（Stage 0 E0002）。
- 视图：`reference_paths` 为记录值记录每个叶的视图，来源为构造器字段、按摘要替换实参的调用结果或单赋值局部的初始化式；读叶 `h.a` 取该叶视图，读子记录 `w.h` 取其下各叶的视图；读不含引用的字段不延长任何叶的借用。按值形参、解引用或 `let mut` 持有的记录没有叶视图，读叶报 6/10。
- 定义处：每条正常返回逐叶核对声明的形参路径，否则在 `return` 处报 6/15（E3010）。
- 调用者：借用检查器为记录局部的每个引用叶分配一个槽位。摘要调用的每个叶持有整个源实参借用直至该叶最后使用（与直接引用返回的祖先锁相同）；同一调用的兄弟叶已证明不相交，经其中一叶的访问不与兄弟叶的贷款冲突。构造器各叶自其初始化式求值起存在，同一构造器中重叠的独占借用报 6/11。整体复制或移动记录逐叶加入原记录的贷款组。取出 `let a = v.a` 后再借用 `a` 时，父引用仍受子借用约束，兄弟叶 `v.b` 可独立传参。
- 移动：独占叶作为 `let` 初始化式（有无注解均同）、调用实参或构造器字段时被移出，之后再读该叶、包含它的子记录或整个记录报 6/13（E3001），位置为路径起点；移出子记录则移出其下所有叶；局部重新声明（如每次循环）时清除其移动状态。移动后使用与实参间的借用冲突同时出现时，报源码位置较早者。
- 弱化：独占叶可在注解 `let m: &T = h.a`、共享实参、共享结果与类型为 `&T` 的构造器字段处弱化为共享引用，叶仍被移出，`m` 继续持有原来的独占贷款。这与独占名称不同，名称在这些位置是重借用，之后仍可使用。
- 执行：计划以位置种类 7（存放在形参 / 局部记录中的叶所指）解引用 `*h.a`；C11 在记录定义前声明字段用到的描述符类型，含引用叶的记录不生成 JSON 输出函数。

引用字段是叶而不是记录：`v.r.x` 及其借用报 4/13（Stage 0 E2008），须先绑定 `let q = v.r;` 再访问 `q.x`。临时记录的叶（`mk(&p).r.x`）Stage 0 接受，F0 仍报 4/10。

直接写 `&*v.a` 或 `&mut *v.a` 需要在重借用计划中保留字段描述符的位置。当前 F0 在定型阶段报 5/10，不生成 C，Stage 0 报 E0002。两端均支持先取出 `let a = v.a` 再写 `&*a` 或 `&mut *a`。

[leaves.json](../../compiler/fixtures/references/leaves.json)（RL-01–RL-143）收录 Stage 0 `leaf_borrows` 测试中标量叶的程序及补充用例，由 [verify_reference_leaves.py](../../compiler/verify_reference_leaves.py) 在资源流程门槛中执行：接受用例由 F0 生成 C 并以 `-Wall -Wextra -Werror` 编译执行，输出与 Stage 0 一致；E3006 / E3001 / E3010 的代码与位置均与 Stage 0 一致，E2010 / E0002 / E2001 核对代码。同一门槛还用 [allocation_faults.py](../../compiler/allocation_faults.py) 让发射器的每次向量扩容依次失败，要求被拒绝的程序不会因此被接受，失败时也不写出 C。

已知差异与限制：

- 切片叶、`split_at_mut` 和按值记录形参的叶不支持（F0 尚无切片引用）。
- 独占叶移出后又再次读取该叶的程序两端都拒绝；若两者之间还访问了来源，F0 先报来源冲突（6/11），Stage 0 视移出的引用已结束而报重复移动（E3001）。
- 直接读取独占叶 `*h.a` 时，Stage 0 报 E0002，F0 能通过位置种类 7 解引用并执行。需要两端一致时先取出 `let a = h.a;`。
