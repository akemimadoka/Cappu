# J1 / J2 模块接口产物与多文件构建工程契约（草案）

状态：原由车道 A 在 [PR #35](https://github.com/akemimadoka/Cappu/pull/35) 提出、回应 [J1 讨论 #15](https://github.com/akemimadoka/Cappu/issues/15)，按分工（[PR #54](https://github.com/akemimadoka/Cappu/pull/54)）由车道 C（Gemini）组织收敛并对齐 A5 与车道 B（Claude）的 B6。**J1 v1（`scalar-v1`）与 J2 首版约定已冻结并由 A5.1–A5.4 / B6 双端实现**；下文新增的 **J1 v2（`aggregate-v1` / `resource-v1`）** 为供车道 A（语义与检查见证）及车道 B（Stage 0 / B6 兼容与私有边界）复审的工程草案，待三方收敛后进入 A5.5 / B6 黄金字节冻结。语言裁决沿用 [§2.9.1](../language-design.md#291-封闭模块与单独检查) 与 [D028](../design-discussions.md#d028)，本文不修改规范。

## 首版确定的四项工程边界

1. **共同语义格式与双向差分**：Stage 0（B6）与 F0（A5.2）使用同一份有版本的语义记录格式，分别实现读写器，对同一模块做独立差分核对，不依赖各自私有的 AST / IR 布局，也不以 F0 自读写自证。
2. **分阶段落地**：A5.1 先落地封闭清单、稳定规范身份与模块依赖图（见 [A5.1 模块依赖图](module-graph.md)）；A5.2 / B6 可先贯通无泛型的单态标量接口导出、消费与最终核对，再逐步接入定义期已检查泛型模板及 `Option` / `Result` 等聚合与资源信息，在完整接入前明确列出未实现范围。
3. **格式冻结流程**：本文由车道 C 组织收敛，车道 A 核对完整语义与检查见证，车道 B 核对 Stage 0 / B6 兼容与私有边界；最终字段语法、规范化样例与黄金字节在 A5.2 / B6 联合复审后冻结。
4. **J2 首版宿主 / Cappu 调度边界**：首轮由薄宿主读取构建配置、调度 C 工具链与保留产物，Cappu 完成清单/源码解析、模块依赖图、语义检查、接口读写与 C 代码生成；先生成单个完整程序的 C 文件，不为此新增任意进程执行原语，也不先把 C 符号名固定为接口 ABI。失败时不得覆写或污染已有产物。

## 定义身份、接口与检查记录

三者分开记录：

| 资料 | 作用 |
| --- | --- |
| 定义身份 | 由已解析构建图绑定的包身份、完整模块路径及项身份；导入别名和显示名称不授予定义权限 |
| 语义接口及其 SHA-256 | 决定调用方可依赖的类型、布局、权限、契约及模板；依赖缓存记录这个哈希 |
| 生产检查记录 | 绑定真实源码 / 配置输入、依赖接口哈希、检查器与工具版本、目标配置、受信绑定及生成的接口哈希 |

源码内容哈希用于核对检查输入，不能单独当作包 / 名义类型身份。两个不同包即使内容相同，也不能借相同内容获得同一私有定义权限。接口读入后须与当前构建分配的身份核对，不能相信文件自己声称的包名。

跨构建使用的包身份须来自已解析构建图中稳定的逻辑节点键，不写入宿主绝对路径，也不依赖加载顺序。Stage 0 当前的 `$p{序号}::` 按加载顺序分配，只可作为本次检查的内部索引，不得进入 `.cappui` 的身份或排序键。A5.1 已实现并验证了基于最短词典序依赖路径的逻辑包身份（`root` / `dep:<alias_path>`）与模块身份（`<pkg_canon>::<module_path>`），作为 A5.2 / B6 身份核对的工程基线；后续如需引入外部来源/版本键，随 `.cappui` 格式共同冻结。

单独的私有函数体变更，在重新检查后可以产生相同语义接口：生产记录失效，接口哈希可能不变，未改的调用方因而可以复用。若把整份源码哈希塞进语义接口，会使所有私有实现变更都变成接口变更；因此源码哈希放入生产记录。导出模板的已检查本体属于调用方实例化需要的资料，其变更会影响接口哈希。

SHA-256 用于完整性核对和失效判断，本身不证明任意手写文件经过检查。首轮只消费同一封闭构建中已检查生产者的接口，或输入 / 工具 / 目标绑定均仍有效的检查缓存。无来源记录的外部接口不自动成为安全证明；外部分发的信任机制仍按规范留待后续工程证据。

## 必需的语义记录

| 记录 | 必需内容与边界 |
| --- | --- |
| 文件头 | 格式版本、所需特性、规范 / 语义兼容版本、目标与布局模型、包 / 模块身份、依赖模块身份及接口哈希 |
| 类型与能力 | 声明类别、公开绑定、类型参数 / 约束；名义定义身份或规范化透明形状；完整能力与状态资格 |
| 表示与清理 | 用于布局和清理的表示、字段声明顺序、大小 / 对齐、可达字段偏移、字段权限、Copy / allow drop / 析构条件、清理依赖；泛型须保留条件 |
| 可调用项 | 完整签名与接收者要求、输入前提、正常及效应出口契约、逐身份 ownership / borrows、reads / writes / effects |
| 变体 | 公开匹配成员、有限标签关系及返回成员契约；私有路径只作为已解析的内部身份使用 |
| 导出模板 | 定义期已检查本体、参数与见证、规范化目标、定义环境及已解析私有 / 受信引用 |

透明 `struct` / `union` 按规范化的完整有序形状处理，`class` 保留名义身份。顶层记录按规范化定义身份排序；泛型实例键另包含按形参顺序编码的完整实参身份，不能依加载或发现次序输出。字段、参数、清理动作等有语义顺序的列表保留原顺序，不能为了排序把 `x, y` 布局改成 `y, x`。

归宿必须包含返回值与独占存储参数的写回叶，不能只记录返回值。叶路径按字段声明顺序编码，保持与 Stage 0 `ownership::leaves` / `trust.rs` 逐叶核对相同的粒度；同时须覆盖 Stage 0 的完整路径字母表——除具名字段步外，还包含 `Step::Some`、`Step::HeapPayload` 与 `Step::Variant { .. }`，且仅记录线性叶（非线性叶裁剪）、沿用单摘要上限（Stage 0 当前为 256 叶，超限报 `E0002`）及拒绝线性 union 参数的边界。冻结 `.cappui` 路径编码时须显式命名这些步类型与上限，不能假定路径仅含普通字段。字段可见性和定义权限与布局、拥有路径分别检查；知道一个内部偏移或路径并不提供源码写权限。缺少写域、清理资格或其他必需契约时不能默认为空或可丢弃。

私有受信原语不进入公开可调用名称表，也不能重新导出。但规范允许已检查导出模板保存已解析的私有 / 受信引用，所以它们放在模板的定义环境资料中，只能用于原已检查模板的合法实例化；调用方不能经此命名或直接调用原语，也不能用调用点权限重新授权模板。该边界须由 B6 的固定反例验证。

这里描述规范要求，不表示 Stage 0 已完成定义期检查闭包。当前 `check_program` 在 `generics::monomorphize` 后再次检查整个程序，部分模板错误（如零存储载荷借用匹配）仍可能在此时才暴露。B6 须将这种本体检查前移到生产者，或在规范已有约束范围内把必要前提显式记录并检查；满足公开前提的合法实例不能因调用方重新检查模板本体而新增拒绝。导出模板跨模块保存私有受信引用的实施及最终环境格式还依赖暂缓的 B3b；首轮单态标量链路不宣称解除该依赖。

## 候选编码、字段约束与失效流程

首轮 A5.2 / B6 采用确定顺序的 UTF-8（无 BOM）JSON Lines（后缀 `.cappui`，位于构建产物目录），每条记录以单个 LF（`0x0A`）结尾（含最后一条，无额外空行、无 CRLF），对象键按 ASCII 字节序严格递增且禁止重复键，语义数组保持原顺序，字符串不做 Unicode 归一化，绝不写入地址、时间戳或宿主绝对路径。

- **精确整数文法**：仅接受十进制整数 `0`、`[1-9][0-9]*` 或 `-[1-9][0-9]*`；拒绝 `-0`、前导零、指数或小数形式；布尔值 `true` / `false` 不能充作整数。
- **v1（`scalar-v1`）字符串合法域与唯一转义**：`.cappui` 与 `.cappui.check` 内所有字符串值只允许可打印 ASCII（`0x20..=0x7E`），读写两端一律拒绝控制字节（`< 0x20`、`0x7F`）与非 ASCII 字节（`>= 0x80`）；转义序列仅允许 `\"` 与 `\\`，读端拒绝 `\/`、`\b`、`\f`、`\n`、`\r`、`\t` 及 `\uXXXX` 等非规范转义（报 `malformed_format` / `E0001`）。
- **v1（单态标量首轮）`.cappui` 记录与字段约束**：
  - `header`（必需且仅 1 条，位于第 1 行）：必填 `kind`（`"header"`）、`format`（`1`）、`features`（有序特性字符串数组，首轮要求 `["scalar-v1"]`）、`spec`（规范兼容版本）、`target`（必填对象，键按 ASCII 顺序为 `abi`、`endian`、`layout`、`ptr_bits`，首轮锁定 `c11-v1 / little / c11-v1 / 64`）、`package`（当前构建图规范包身份）、`module`（当前规范模块身份）、`deps`（按规范模块身份排序的 `{"module", "sha256"}` 数组）；无可选字段，出现未知/多余字段一律拒收。
  - `fn`（0 条或多条，按规范项名排序）：必填 `kind`（`"fn"`）、`name`、`visibility`（`"pub"`）、`params`（按声明顺序的标量类型数组：`bool`/`i32`/`u8`/`u32`/`usize`）、`ret`（标量类型或 `"void"`）、`effects`、`ownership`、`reads`、`writes`；无可选字段，多余字段拒收。**单态标量首轮中的空 `effects` / `ownership` / `reads` / `writes` 只能由该子集实际检查得出，不能作为未知或未检查信息的默认值**；超出单态标量子集的声明须报范围不支持，而非写出伪造空摘要。
- **v1 `.cappui.check` 单行记录完整字段表（键按 ASCII 严格递增，以单个 LF 结尾，无可选/多余键）**：

| 序号 | 键名 | 类型 | 含义与约束 |
| --- | --- | --- | --- |
| 1 | `deps` | `[{"module": str, "sha256": hex64}]` | 按 `module` ASCII 升序排列的已消费依赖 `.cappui` 哈希表，与对应 `.cappui` header 中 `deps` 完全一致 |
| 2 | `format` | `int`（固定 `1`） | 检查记录格式版本 |
| 3 | `graph_digest` | `hex64` | 当前封闭构建图的规范图摘要（见下文定义） |
| 4 | `interface_sha256` | `hex64` | 同模块规范 `.cappui` 完整字节的 SHA-256 |
| 5 | `kind` | `str`（固定 `"check"`） | 记录类别 |
| 6 | `manifest_sha256` | `hex64` | 所属包 `cappu.toml` 清单文件**原始字节**（不做换行/空白归一化）的 SHA-256 |
| 7 | `module` | `str` | 当前规范模块身份（`<package>::<module_path>`） |
| 8 | `package` | `str` | 当前规范包身份（`root` 或 `dep:<alias_path>`） |
| 9 | `source_sha256` | `hex64` | 当前模块 `.cappu` 源码文件**原始字节**（不做归一化）的 SHA-256 |
| 10 | `target` | `{"abi": str, "endian": str, "layout": str, "ptr_bits": int}` | 完整目标四元组，与 `.cappui` header 完全一致 |
| 11 | `tool_fingerprint` | `str` | 精确构建指纹（可打印非空 ASCII，须含 `@` 或 `:` 且前后均非空，如 `stage0@<sha>` / `f0-a5.2@<sha>`；拒绝裸标签 `"stage0"` / `"f0"`） |
| 12 | `trust_binding` | `str` | 受信原语绑定与契约版本（首轮单态标量无自定义受信原语，为 `"none-v1"`） |

- **`graph_digest`、`manifest_sha256` 与 `source_sha256` 规范计算定义**：
  - `manifest_sha256` = 小写 64 位十六进制 `SHA-256(所属包 cappu.toml 原始字节)`。固定样例：清单原始字节 `[modules]\nmain = "main.cappu"\n`（LF 结尾）→ `ea112f63155e5abc9605fa6dd6369253de17c30f76c9a37116dea263a2cdc0b1`。
  - `source_sha256` = 小写 64 位十六进制 `SHA-256(模块 .cappu 源码原始字节)`。
  - `graph_digest` = 小写 64 位十六进制 `SHA-256(A5.1 模块图规范输出紧凑 JSON 字节)`，即 `{"modules":[...],"order":[...],"packages":[...],"status":"ok"}`（无尾随换行、键按 ASCII 升序、`packages` 与 `modules` 均按规范身份升序、不含宿主绝对路径且与加载顺序无关）。固定样例：`{"modules":[{"id":"root::main","imports":[],"package":"root"}],"order":["root::main"],"packages":[{"dependencies":[],"id":"root","modules":["main"]}],"status":"ok"}` → `d8e909f3d05bc102a250a1a4361679d3aa298db4e3d6379f11c1267da0fb3b18`。
- **A5.2 / B6 跨工具差分与互读时的 `tool_fingerprint` 规则**：
  - **测试差分对照**：Stage 0（B6）与 F0（A5.2）对同一输入分别产出接口时，`.cappui` 字节与 `interface_sha256` 必须**逐字节完全一致**；`.cappui.check` 在各自通过完整来源校验的前提下，允许仅 `tool_fingerprint` 字段反映各自生产者指纹，其余 11 个字段必须逐一相同。
  - **跨工具互读（`MODE CHECK`）**：不得为了互读而忽略或放宽 `tool_fingerprint` 核对；调用方必须传入实际生产者的期望指纹/受信上下文，缺失、格式非法、不匹配或不受信的 `tool_fingerprint` 仍一律报 `provenance_mismatch`（`E1013`）。
- **错误分类**：所需特性/版本不支持（`unsupported_feature`）、字节/语法/键序/重复键/非规范整数/非法字符串或转义/多余字段损坏（`malformed_format`）、目标或语义签名/身份不匹配（`semantic_mismatch`）、以及缺少或失效的生产检查记录（`provenance_mismatch`）须明确区分报告，不得静默忽略或混为一类。

## J1 v2 扩展草案：聚合与资源接口（`aggregate-v1` / `resource-v1`）

为解除 A5.5 与 B6 对非泛型聚合与资源多文件检查的阻塞，J1 v2 将接口扩展拆为两个可独立落地的阶段：**阶段 1（本草案）** 覆盖单态透明形状、名义类、有限标签变体、C11 布局、引用借用来源（含 `@static`）与逐叶全/部分能力核销归宿（`aggregate-v1`、`resource-v1`）；**阶段 2（后续扩展）** 再引入定义期已检查的导出泛型模板（`generic-v1`，并对齐 B3b 私有受信引用边界）。J1 v1（`format: 1`、`features: ["scalar-v1"]`）保持逐字节冻结不变。

### 1. 版本与特性协商

- `header.format` 固定为 `2`。
- `header.features` 仅允许以下**两种**精确组合（ASCII 升序、无重复、禁止仅含 `["resource-v1","scalar-v1"]`）：
  1. `["aggregate-v1","scalar-v1"]`
  2. `["aggregate-v1","resource-v1","scalar-v1"]`
  （仅导出标量函数的模块继续使用 `format: 1`、`["scalar-v1"]`。）
- **`"resource-v1"` 的确定性判定条件**（完全由导出记录决定，确保 F0 与 Stage 0 逐字节一致）：当且仅当以下任一条件成立时必须使用 `["aggregate-v1","resource-v1","scalar-v1"]`，否则使用 `["aggregate-v1","scalar-v1"]`：
  - 存在任一导出 `concept` 记录；
  - 任一导出 `type` 记录的 `capabilities` 非空或 `destructor` 非 `null`；
  - 任一导出 `fn` 记录的 `ownership`、`borrows`、`reads`、`writes` 或 `effects` 非空；
  - 任一导出 `type` 或 `fn` 的规范类型表达式中包含引用（`&` / `&mut`，含 `&[u8]`）或能力修饰（`+` / `~`）。（注：v2 中 `&[u8]` 计入 `resource-v1`，与 v1 标量子集的划分相互独立，由导出记录本身确定性判定。）
- 阶段 1 遇到 `"generic-v1"` 或未知特性一律报 `unsupported_feature`（`E0002`），不得静默忽略。
- 词法与规范化约束完全沿用 v1：UTF-8 无 BOM、单 LF 结尾、ASCII 严格递增键序、无重复键、无多余/可选字段、精确十进制整数文法与可打印 ASCII 唯一转义。

### 2. 记录顺序、规范类型表达式与阶段 1 不支持边界

`.cappui` v2 记录按以下固定分段顺序排列，段内按 `name` ASCII 字节序严格递增：
1. `header`（必需，1 条，位于第 1 行）
2. `concept`（0 条或多条，覆盖公开的无成员 `[pub] [linear] concept Name {}` 声明；每条固定 4 键 ASCII 序 `{"kind":"concept","linear":bool,"name":str,"visibility":"pub"}`，定义身份绑定到 `header.module + "::" + name`。仅 `pub` 概念产出记录；只在函数体内使用的私有概念不触发 `concept` 记录或 `resource-v1`，若泄漏到公开签名或公开类型字段则报 `unsupported_feature` / `E0002`；带方法或约束的概念在阶段 1 双端报 `E0002`）
3. `type`（0 条或多条，覆盖公开的 D065 `type Name = { ... };`、`type Name = union { ... };` 与名义 `class Name { ... }`）
4. `fn`（0 条或多条，覆盖公开函数）

规范类型字符串（用于 `fields[].ty`、`params[]`、`ret`）不包含多余空白，按以下规则规范化：
- **标量与空返回**：`"bool"`、`"i32"`、`"u8"`、`"u32"`、`"usize"`、`"void"`（仅 `ret` 允许 `"void"`）；
- **字节切片与引用**：`"&[u8]"`、共享引用 `"&<T>"`、独占引用 `"&mut <T>"`。引用只能是 `params[]` / `ret` 的整个类型，或透明 `{...}` 记录形状的直接字段（D077 逐叶记录结果，如 `"{x:&i32,b:&mut i32,s:&[u8]}"`，可经嵌套透明记录到达）；被引用类型自身不得含引用，`union{...}` 成员与 `class` 字段含引用均报 `unsupported_feature` / `E0002`。含引用字段的记录 `copy` 当且仅当没有 `&mut` 字段，`allow_drop` 为真，引用字段按指针、`&[u8]` 字段按切片描述符布局；
- **已知单态容器构造**：`"Option<<T>>"`、`"Owned<<T>>"`、`"Vec<<T>>"`；
- **名义 `class` 与使用点能力集合**：名义类与概念一律写成完整规范身份 `"<canon_package>::<module_path>::<Name>"`（禁止裸名、导入别名或 `$p{序号}::`）。若该使用点带有能力修饰，在规范类名后以单个空格连接按规范概念名 ASCII 升序排列的修饰项，如 `"root::net::Ticket +root::net::Extra +root::net::Live"` 或 `"root::net::Ticket ~root::net::Live"`；其中 `~<CanonConcept>` 仅允许出现在按值 `fn` 形参上；读端核对本模块概念须有对应 `concept` 记录（未声明报 `semantic_mismatch` / `E1012`；他模块 `class` 与概念的解析及缺失裁决见下文第 6 节）；
- **透明形状结构展开（D065）**：透明 `type A = { ... };` 与 `type U = union { ... };` 在类型表达式中一律递归展开为规范结构，使跨模块同字段、同类型、同顺序的透明别名产生相同字节：
  - 透明结构形状：`"{<f0>:<T0>,<f1>:<T1>,...}"`（保持字段声明顺序，逗号与冒号前后无空格）；
  - 透明裸 union 形状：`"union{<f0>:<T0>,<f1>:<T1>,...}"`（保持字段声明顺序）。
  （公开的 `pub type` 声明仍输出独立 `type` 记录，供名称解析与目标布局核对。）
- **阶段 1 显式拒绝的超出范围类型（双端均报 `unsupported_feature` / `E0002`）**：`&[T]` / `&mut [T]`（`T != u8`）、借用形参后置能力 `~> +A ~B`（§3.5）、`Block<A>`、`Arena<@r>`、`ArenaHandle<@r>`、区域品牌参数 `<@r>`、自定义分配器 `Vec<T, A>`、导出泛型模板及未来带来源记录（B12）。

### 3. `type` 记录格式（ASCII 键序）

每条 `type` 记录包含以下 11 个必填字段（无可选/多余字段）：

| 序号 | 键名 | 类型 | 含义与约束 |
| --- | --- | --- | --- |
| 1 | `allow_drop` | `bool` | 是否满足可丢弃条件（由字段类型串重算：任一字段携带线性概念则不可丢弃，不符报 `E1012`；带用户析构的 class 须满足全部字段可丢弃且 `allow_drop` 为 `true`，不得以析构放过线性字段，不符报 `E1012`） |
| 2 | `capabilities` | `[{"linear": bool, "name": str}]` | 按完整规范概念名 `name` 升序排列的类级声明能力/线性义务表；阶段 1 无类级能力声明，固定为 `[]`（非空报 `E0002`，预留给后续类级声明） |
| 3 | `copy` | `bool` | 是否满足 Copy 资格（由字段类型串重算：任一字段携带线性概念则外层类型不可 Copy；无字段 `class` 为资源句柄、带用户析构的 `class` 均恒不可 Copy，写出端遇到 `copy` 声明报 `E0002`，读端不符报 `E1012`） |
| 4 | `destructor` | `null \| {"deps": [], "writes": [{"kind": "default"}]}` | 无用户析构时为 `null`（透明 `record` / `union` 不得非 `null`，否则报 `E1012`）。有用户析构时（须满足 §2.3.1 全部拥有字段可丢弃，字段含线性能力报 `E1012`；无字段且带用户析构的 `class` 在阶段 1 双端报 `E0002`，避免与无字段资源句柄布局歧义）：`deps` 在阶段 1 固定为 `[]`（成员清理已由 `fields` 重算，非空报 `E0002`，预留给显式跨资源清理依赖）；`writes` 沿用 `fn.writes` 的对象数组编码，阶段 1 固定写 `[{"kind": "default"}]`（覆盖独占 `self` 可达存储；重复 / 混排 / 多余字段报 `E0001`，`[]` 或显式写域项在 `writes(...)` 接通前报 `E0002`）。析构条件仅随阶段 2（`generic-v1`）引入；析构本体调用的 `ownership` / `borrows` 不进入析构记录 |
| 5 | `fields` | `[{"align": int, "name": str, "offset": int, "size": int, "ty": str, "visibility": "priv"\|"pub"}]` | 严格保持**声明顺序**；所有可达存储字段均记录目标布局，私有字段标 `"priv"`（仅用于布局与清理，绝不授予调用方源码写权限）。**阶段 1 遇到 `pub read` 或 `priv(C)` 字段权限须双端报 `E0002`**，避免将来扩展读写门槛时破坏旧字节 |
| 6 | `kind` | `"type"` | 记录类别 |
| 7 | `layout` | `{"align": int, "size": int}` | 当前 `target` 下的整体对齐与字节大小（与 C11 静态断言一致；无字段 `class` 为资源句柄，其布局等于目标指针宽度与对齐，如 64 位 `c11-v1` 为 `{"align": 8, "size": 8}`，而非空记录 `{"align": 1, "size": 0}`，不符报 `E1012`） |
| 8 | `name` | `str` | 公开类型名（名义 `class` 的定义身份绑定到 `header.module + "::" + name`） |
| 9 | `shape` | `"class"\|"record"\|"union"` | 区分名义类（`"class"`）、透明结构形状（`"record"`）与透明裸 union 形状（`"union"`） |
| 10 | `tag` | `null \| {"field": str, "members": [{"member": str, "name": str\|null, "tag_value": int}], "payload": str}` | 有限标签类的标签与匹配表（键按 ASCII 序 `field` / `members` / `payload`）：`field` 为整数标签字段名、`payload` 为 union 载荷字段名（两者均为 `fields[]` 中的字段名，其 `0`-based 序号分别对应下节 `Step.variant.tag` 与 `Step.variant.payload`）；`members` 按 `invariant` 分支顺序排列，每项的 `member` 为 `payload` union 的成员名、`tag_value` 为对应整数标签值、`name` 为 `pub match` 公开成员名（仅具 `invariant` 而无 `pub match` 映射时为 `null`，仅供布局与清理核对、不授予调用方公开匹配权）。非有限标签类型为 `null` |
| 11 | `visibility` | `"pub"` | 公开可见性 |

### 4. `fn` 记录 v2 扩展：全/部分核销、256 叶路径与借用来源

v2 `fn` 记录在 v1 的 9 个字段基础上增加 `borrows`（共 10 个必填字段，按 ASCII 键序为 `borrows`、`effects`、`kind`、`name`、`ownership`、`params`、`reads`、`ret`、`visibility`、`writes`）：

- **`borrows`**（返回引用的借用来源列表）：每项为以下两种对象之一：
  - 形参来源：`{"kind": "exclusive"|"shared", "param": int, "source_path": [Step...]}`，结果为含引用记录时另有 `"return_path": [Step...]`（键序 `kind`、`param`、`return_path`、`source_path`），其中 `kind` 取**返回引用**（记录结果取 `return_path` 所指的引用叶）的种类，`source_path` 为来源形参上的投影路径（返回同一参数的两个同型字段会产生不同字节）。返回 `&mut T` 时 `kind` 必须为 `"exclusive"` 且来源 `param` 必须为 `&mut` 独占形参；返回 `&T` 时 `kind` 必须为 `"shared"`，允许借用 `&` 共享形参或从 `&mut` 独占形参弱化借出；违反上述任一规则一律报 `semantic_mismatch` / `E1012`；
  - 静态来源（如 §3.3 / D058 无摘要 `&[u8]` 返回或与形参来源混用的分支）：`{"kind": "static"}`。
  - **排序与核对规则**：若存在 `{"kind": "static"}`，固定排在首位；其余形参来源按 `(return_path, param, kind, source_path)` 严格升序排列（无 `return_path` 视为空路径；乱序或重复报 `malformed_format` / `E0001`）。返回类型为引用或 `&[u8]` 时 `borrows` 不可为空（缺失摘要一律报 `E1012`，不得与 `@static` 混淆）。读端须对多项 `borrows` 逐项核对形参范围、借用权限兼容、路径可达性与返回目标类型一致，不得仅核对排序。
  - **逐叶记录结果（D077）**：`return_path` 只由字段步组成，指向结果记录的一个引用叶；直接返回引用时省略该键，因此原有字节不变，显式写出空 `[]` 报 `E0001`。结果记录的每个引用叶恰有一项来源（缺叶、一叶多项、指向非引用叶或非记录结果带 `return_path` 报 `E1012`）；`static` 只用于直接返回字节，用于记录结果报 `E1012`；同一形参的两项中只要有一项为 `exclusive`，其 `source_path` 不得互为前缀（报 `E1012`）。`return_path` 含非字段步，以及 `&mut [T]` 两半拆分对（`slice_split_at_mut`）的叶，在阶段 1 报 `E0002`。
- **`writes` / `reads` / `effects`**（§4.2 调用摘要，保持为带 `"kind"` 标签的对象数组，零破坏性兼容 v1）：
  - **`writes`**：严格区分“无写”、“§4.2 默认保守写域”与“显式参数路径写域”三种形态：
    - `[]`：严格表示**无写**（§4.2 显式 `writes()`，或无可变实参且无可写全局时的精确空写域）。含 `&mut` 形参的函数显式声明 `writes()` 时合法写出 `[]`；
    - `[{"kind": "default"}]`：严格表示 **§4.2 省略 `writes` 时的默认保守写域**（覆盖所有可变实参可达存储及可写全局）。仅允许作为 `writes` 的唯一元素出现（重复或与 `param` 等其他项混排报 `malformed_format` / `E0001`）；无 `&mut` 形参的函数在当前无可写全局的阶段不得写 `default`（报 `semantic_mismatch` / `E1012`）；
    - 一个或多个 `{"kind": "param", "param": int, "path": [Step...]}`（ASCII 键序）：表示写上界为第 `param` 个形参所指对象沿 `path` 的存储位置及其全部内嵌子字段（`path` 为 `[]` 表示整个所指对象）：
      - **规范形与 `E0001`**：各项按 `(param, path)` 严格升序排列（路径逐步复用下方 `Step` 规范序，较短前缀排在延伸之前）；**禁止冗余前缀项**（同一 `param` 上若前一项的 `path` 是后一项的前缀，后者被前者覆盖，生产端须规范化去重，读端遇到报 `malformed_format` / `E0001`）。**不得把显式整体写域（如 `writes(p)`）折叠为 `[{"kind": "default"}]`**，避免与将来可写全局语义混淆；
      - **语义核对（`E1012`）**：`param` 须在形参范围内且对应 `&mut T` 形参（共享引用、按值、`&[u8]` 均报 `E1012`）；`path` 须沿记录 / `class` 字段可达（允许经过 `class` 的 `priv` 字段作为不相交域标识，读端不据此授予源码访问权），越界或对标量继续投影报 `E1012`；与 `ownership` 一致性要求：凡非原位保持的存储写入归宿（`Dest::Storage { param, path }` 且不满足 `input_param == param && input_path == path && consumed.is_empty()`）必须被 `writes` 覆盖（`default` 或同 `param` 且路径为其前缀的 `param` 项），否则报 `E1012`；
      - **阶段 1 边界（`E0002`）**：`path` 仅接受字段步 `{"i": int, "k": "field"}`，出现变体步或其他步类型报 `unsupported_feature` / `E0002`；`bytes(...)` 后备字节域、可写全局及句柄所指存储项同样报 `E0002`；`type.destructor.writes` 在阶段 1 保持固定为 `[{"kind": "default"}]`（其余形态报 `E0002`，显式析构写域留待后续扩展并可复用同一 `param` 项结构）；
    - **消费者失效要求**：消费者读到 `[{"kind": "default"}]` 时，必须清除所有可变实参可达存储上的值事实、活跃成员（active-member）事实与关系事实；读到 `param` 项时，清除对应实参沿该路径（含全部内嵌子字段）的值、活跃成员与关系事实，同时可保留同一实参写域外字段、其他 `&mut` 实参未列出部分及共享实参上的调用前事实；读到 `[]` 时保留全部实参事实。
  - **`reads`**：沿用同一对称结构约定。当前非 `pure fn` 固定为 `[]`（非空在阶段 1 报 `E0002`）；后续引入 `pure fn` 时同样以 `[]`（显式 `reads()`）、`[{"kind": "default"}]`（§4.2 默认纯函数读域）与显式读域项区分，届时与 `pure` 标记及证明缓存共同核对。
  - **`effects`**：阶段 1 无效应子集内固定为 `[]`（非空报 `E0002`）。
- **`ownership`**（逐叶能力核销与归宿列表）：每项为
  `{"consumed": [str...], "dest": Dest | null, "input_param": int, "input_path": [Step...]}`，按 `(input_param, input_path)` 升序排列：
  - `consumed`：该输入叶被核销的完整规范概念名列表（`"<canon_package>::<module_path>::<ConceptName>"`，ASCII 升序，无重复）；
  - `dest`：剩余未核销能力的转交归宿（`Dest` 或 `null`）。当 `dest` 为 `null` 时，`consumed` 必须覆盖该叶的全部线性能力（完全核销，如返回 `void`）；当 `dest` 非 `null` 时，剩余能力原身份转交至 `dest`（支持部分核销后返回或独占存储原位保持）。非法双重归宿或剩余未核销义务缺失归宿须报 `semantic_mismatch`（`E1012`）；
  - 单函数摘要线性叶上限固定为 **256**（超限或出现线性裸 `union` 参数一律报 `unsupported_feature` / `E0002`）。
- **路径步 `Step` 字母表与规范排序**（对齐 Stage 0 `ownership::Step` 及其派生 `Ord`）：
  - 具名字段步（`fields[]` 的 `0`-based 声明序号）：`{"i": int, "k": "field"}`
  - 可选载荷步：`{"k": "some"}`
  - 堆载荷步：`{"k": "heap"}`
  - 有限标签变体成员步：`{"k": "variant", "member": int, "payload": int, "tag": int, "value": int}`，其中 `tag` / `payload` 为 `fields[]` 的 `0`-based 序号（对应 `tag.field` / `tag.payload`），`member` 为 `payload` union 形状中的 `0`-based 成员声明序号（与 Stage 0 `Step::Variant.member` 一致），`value` 为有符号十进制整数（匹配 Stage 0 `i128`，取值范围受标签字段类型约束）。Stage 0 解释器专用的 `Step::Element` 绝不进入接口文件。
  - **为 D074（[#257](https://github.com/akemimadoka/Cappu/pull/257)）预留的路径步**：预留末尾步 `{"k": "elements"}`（对应借用容器元素池 `q[*]`），在 D074 采纳前的阶段 1 双端一律报 `unsupported_feature`（`E0002`），避免将来扩展破坏现有步类型编码。
  - **路径与步的规范次序**（适用于 `ownership[].input_path`、`borrows[].source_path` 与 `return_cases.paths`）：
    - 路径按步逐项字典序比较，较短的前缀排在前；
    - 步的种类次序固定为 `field` < `some` < `heap` < `variant` < `elements`；
    - 同种步之间：`field` 按 `i` 升序；`variant` 依次按 `(tag, payload, value [有符号整数], member)` 升序（注意此顺序对齐 `Step::Variant` 语义序，而非 JSON 键序）。
- **归宿 `Dest` 编码**（对齐 Stage 0 `ownership::Destination`）：
  - 直接返回叶：`{"kind": "return", "path": [Step...]}`
  - 互斥变体分支返回叶：`{"kind": "return_cases", "paths": [[Step...], ...]}`：`paths` 至少包含 2 条路径，按上述路径规范次序严格升序排列（少于 2 条、乱序或重复报 `malformed_format` / `E0001`）；各条路径的首步须为同一标签载荷上互不相同的 `member`（否则报 `semantic_mismatch` / `E1012`）
  - 独占存储参数写回叶：`{"kind": "storage", "param": int, "path": [Step...]}`
  - **阶段 1 变体路由的 `unsupported_feature`（`E0002`）边界**（F0 与 Stage 0 保持一致）：变体步只能作为路径首步；带变体步的输入须整体转交到无变体的返回位置（不得核销能力或写入存储）；带变体步的输出只能来自无变体的按值输入；存储形参不能包含线性标签载荷。

### 5. `.cappui.check` v2 与 A5.5 / B6 差分要求

- `.cappui.check` 保持与 v1 相同的 12 个字段，仅 `format` 升为 `2`；`trust_binding` 在无线性能力原语绑定时为 `"none-v1"`，启用 B3a 线性能力原语时为 `"linear-cap-v1"`。
- **A5.5（车道 C）与 B6（车道 B）冻结前必过差分与黄金样例清单**：
  1. 同一含 `pub type`（含跨模块同形透明别名展开）、`pub class`（含使用点能力修饰与 `destructor`）、有限标签变体（含无载荷成员与负标签值）、`@static` 与形参混合借用返回、以及全核销 / 部分核销后返回 / 独占原位保持摘要的模块，Stage 0 B6 与 F0 A5.5 产出的 `.cappui` 与 `interface_sha256` 必须逐字节一致；
  2. 更改字段声明顺序、`copy` / `allow_drop` / `destructor`（含 `deps` / `writes`）、有限标签成员、`borrows.source_path` 或 `ownership` 核销/归宿后，`interface_sha256` 必须变化且旧消费者缓存失效；
  3. 仅修改私有函数体（不改变导出类型/布局/签名/摘要）时，`interface_sha256` 保持不变而 `source_sha256` 变化；
  4. 私有字段虽出现在 `fields` 中供布局/清理核对，消费者源码读写该字段仍必须被拒绝；非法双重归宿与引用返回缺失 `borrows` 报 `E1012`；
  5. 超过 256 线性叶、线性裸 union 参数、`pub read` / `priv(C)` 字段权限、`elements` 预留步、阶段 1 超出范围类型及 `generic-v1` 双端统一报 `E0002`（`unsupported_feature`）。

### 6. `CAPPU-INTERFACE-BUNDLE 1` 依赖接口与跨包别名扩展（`DEP_INTERFACE` / `EXPECT_ALIAS`）

为支持公开签名或字段引用他模块 `class` / `concept`（无需读取依赖源码），现行 `CAPPU-INTERFACE-BUNDLE 1` 包头保持不变，向后兼容地新增两类可选记录：

1. **线格式与 `malformed_format`（`E0001`）**：
   - **`DEP_INTERFACE <len>`**：每条 `EXPECT_DEP <module_len> <sha_len>`（及其两段块）之后**至多紧跟一条**可选的 `DEP_INTERFACE <len>` 行与 `<len>` 字节块（以单 LF 结尾），内容为该依赖模块的规范 `.cappui` 字节。`DEP_INTERFACE` 未紧跟 `EXPECT_DEP`（如出现在首部、其他字段后，或同一 `EXPECT_DEP` 后重复出现）一律报 `malformed_format`（`E0001`）。未附带 `DEP_INTERFACE` 的 `EXPECT_DEP` 继续合法，保证既有 v1 / v2 夹具零破坏兼容。
   - **`EXPECT_ALIAS <alias_len> <package_len>`**：bundle 允许 0 条或多条 `EXPECT_ALIAS`，后跟两段长度前缀块，表示当前模块源码中跨包依赖别名到规范包身份的映射。`<alias>` 须为合法非空标识符且**不得为 `"root"`**（`"root"` 恒指向当前 `EXPECT_PKG`），`<package>` 须为合法规范包身份（同 `EXPECT_PKG` 校验）；同一 bundle 内重复 `<alias>` 或格式非法一律报 `malformed_format`（`E0001`）。`MODE CHECK` 中 `.cappui` 已全部使用规范身份，读包仍须对出现的 `EXPECT_ALIAS` 做上述格式与重复校验。
2. **提供即全量核对（eager validation）**：
   - 只要 bundle 附带了 `DEP_INTERFACE`，无论当前源码或接口是否实际引用其中项，消费端都须先做完整核对：
     - 块内 `.cappui` 按 `MODE CHECK` 严格读端解析：格式损坏报 `malformed_format`（`E0001`），版本或特性超出当前支持切片报 `unsupported_feature`（`E0002`）；
     - 块字节的 `SHA-256` 不等于对应 `EXPECT_DEP` 哈希、`header.module` 不等于 `EXPECT_DEP.module`、`header.target` 或 `header.spec` 与当前请求不符，均报 `semantic_mismatch`（`E1012`）。
3. **跨模块引用与导入裁决（按“请求能否明确排除该模块”划分，阶段 1）**：
   - 他模块 `class` 与 `concept` 的定义、布局、`copy`、`allow_drop`、`destructor` 与 `tag` 只能取自对应 `DEP_INTERFACE` 块；**未使用的导入不报错**。
   - **`EMIT` 导入项使用**：`root::<mod>` 恒映射为 `<EXPECT_PKG>::<mod>`；跨包 `<alias>::<mod>`（`<alias> != "root"`）经 `EXPECT_ALIAS` 映射为 `<canon_pkg>::<mod>`：
     - 映射出的规范模块**不在 `EXPECT_DEP` 中**（请求已明确排除该模块）→ 报 `semantic_mismatch`（`E1012`）；
     - 跨包 `<alias>` **未在 `EXPECT_ALIAS` 中映射**（请求未提供该包映射，与双端冻结夹具 `C1344` 一致）→ 报 `unsupported_feature`（`E0002`）；
     - 规范模块在 `EXPECT_DEP` 中，但**未附带 `DEP_INTERFACE`** → 报 `unsupported_feature`（`E0002`）；
     - 已附带 `DEP_INTERFACE`，但其中**缺少对应公开名或类别不符** → 报 `semantic_mismatch`（`E1012`）。
   - **`CHECK` 规范身份核对**：`.cappui` 引用他模块 `<other_mod>::<Name>` 时，`<other_mod>` 不在 `EXPECT_DEP` 中或对应 `DEP_INTERFACE` 中缺少该公开名报 `semantic_mismatch`（`E1012`）；`<other_mod>` 在 `EXPECT_DEP` 中但未附带 `DEP_INTERFACE` 报 `unsupported_feature`（`E0002`）。
   - **两跳传递依赖边界**：阶段 1 `DEP_INTERFACE` 仅挂在当前模块的直接 `EXPECT_DEP` 下；若直接依赖的 `DEP_INTERFACE` 自身又引用第三模块（不在本次 bundle 的 `DEP_INTERFACE` 中）的类型或概念，阶段 1 报 `unsupported_feature`（`E0002`），传递依赖闭包留待 J2 多文件驱动按拓扑序一并处理。
4. **来源记录与图摘要职责边界**：
   - 依赖接口的 `.cappui.check` 不放入 bundle，由构建驱动在拼装 bundle 前完成来源校验；`EXPECT_ALIAS` 与 `EXPECT_GRAPH`（`graph_digest`）的一致性同样由构建驱动保证。

语义接口哈希覆盖完整规范化 `.cappui` 字节，记录在同目录伴生生产检查记录（`.cappui.check`）中，避免把自身哈希写入自身输入。**身份与生产记录绑定规则**：

- A5.1 的 `root` / `dep:<alias_path>` 只是同一封闭构建图内的逻辑节点身份，不是包可自行声称的全局来源身份；消费者读取 `.cappui` 后必须先将文件头 `package` / `module` 与当前已解析构建图节点绑定核对。
- `.cappui.check` 必须显式绑定：当前模块规范身份、当前构建图的规范化依赖别名→规范包/模块解析摘要（不放宿主绝对路径）、源码与清单输入哈希、已消费依赖接口的 `(module, sha256)` 列表、精确工具构建版本/指纹（不能仅写 `"stage0"` 或 `"f0"` 标签）、完整目标键（`endian`、`ptr_bits`、`layout`、`abi`）、受信原语绑定及契约版本，以及生成的 `.cappui` 字节 SHA-256。

### J2 构建调度与多产物提交点

首轮 J2 由薄宿主收集项目字节、物理文件身份与调度外部 C 工具链，清单解析、模块图、源码检查、接口核对与 C 生成均由 Cappu 完成：

- **错误区分**：C 工具链缺失、C 编译失败与 Cappu 源码/语义拒绝须用不同诊断类别与退出码区分。
- **隔离暂存与最终提交点**：若一次构建产出 C 文件、可执行文件、`.cappui` 与 `.cappui.check` 等多个产物，必须先在隔离暂存目录完成全部 Cappu 检查、接口核对与 C 工具链编译，仅在全部成功后统一发布到目标位置（以最终可执行文件发布为提交点）；绝不能先覆盖旧 `.c` 再在 C 编译失败后宣称“旧产物保持”。失败时全部既有目标产物逐字节保持不变。
- **输出别名与最终接口核对**：输出路径别名检查须覆盖规范路径、符号链接与硬链接（禁止覆写源码、清单或同一输出互为别名）；最终构建与链接前仍须逐项核对实际实现重新导出的接口哈希与所有消费者实际读取的哈希完全一致。

检查与构建流程：

1. 构建解析模块图并分配稳定规范身份（A5.1），按确定拓扑序先检查依赖方生产者，在隔离位置保存接口及生产记录。
2. 检查调用方时先核对 `.cappui` 头部的包/模块身份与 `.cappui.check` 的图绑定、工具指纹和完整目标键，再读取已核对的依赖接口；泛型实例化使用其中已检查资料。记录实际消费的接口哈希与自身检查输入。
3. 缓存输入、目标、工具指纹或依赖别名→规范节点绑定改变时使对应检查记录失效；重新检查生产者后，只有语义接口哈希改变才沿该依赖关系继续使调用方失效。调用方自身输入、工具或目标改变，仍独立使其自身记录失效。
4. 最终构建核对实际实现的有效生产记录和接口。消费者所用哈希必须与该实现重新导出的接口相同；否则重新检查或拒绝构建。只比较文件名、C 符号或链接成功不能替代接口核对。

第一阶段保持同一工具链和目标环境。目标键至少区分指针宽度、字节序、布局及调用约定版本；受信原语的实际绑定与契约版本也须在生产记录中核对。跨目标缓存不能靠相同声明文本复用。

## 冻结前与 A5.2 / B6 的验收要求

沿用 [L81 的独立场景](../../bootstrap/tests/planned/module-authority/cases.json)：拥有归宿、借用来源、写域、清理资格变更后旧接口不能与新实现链接；完全相同的已检查接口可复用。A5.2 / B6 黄金字节冻结除正例外，双方还须各自冻结并对照下列边界与负例：

- 格式损坏类：重复键、键未按 ASCII 排序、错误值类型、非规范整数（`-0` / 前导零 / 科学计数 / 小数 / 布尔冒充整数）、多余未知字段、缺少末尾 LF 或含 BOM。
- 版本与目标类：未知格式版本、未知必需 `feature`、目标四元组（`endian` / `ptr_bits` / `layout` / `abi`）不符。
- 身份与绑定类：依赖别名→规范节点绑定改变、包/模块声明身份与当前已解析图节点不符、相同内容的不同包仍保持名义身份与私有权限隔离、改变包加载顺序后接口规范字节与哈希不变且无 `$p{序号}::`。
- 来源与失效类：手写 `.cappui` 无有效 `.cappui.check`、私有单态函数体改变但语义接口哈希不变（消费者可复用）、导出模板变更（接口哈希改变不可复用）、最终实现重导出接口哈希与消费者所读不同。
- J2 产物保持类：C 工具缺失、C 编译失败时所有旧目标产物（含 `.c` 与可执行文件）逐字节保持不变；输出路径与源码/清单互为规范路径、符号链接或硬链接别名时拒绝。
- 模板与后续阶段（不以首轮单态标量通过替代）：字段重排、标签/返回成员契约变化失效；调用方不读取依赖源码；生产者已接受且满足公开前提的模板实例，不能在消费者单态化后的本体重查中新报错（零存储载荷借用匹配等定义期闭包问题留作模板阶段必过场景）；私有受信引用的跨模块反例待 B3b 接通。
- Stage 0 与 F0 两条实现导出相同的规范化接口和哈希；缺工具、未实现的记录与未执行场景不能算通过。
