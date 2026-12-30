# A4c 变体静态前端与验收

状态：union / 有限标签及具名按值匹配的静态检查已由 [#75](https://github.com/akemimadoka/Cappu/pull/75) / [#76](https://github.com/akemimadoka/Cappu/pull/76) 合入 main `8d8f60c`；本段补齐双端有限标签的显式原身份路由，以及资源和有限标签中的字节字面量。入口为空仍可能返回授权签发的新资源，原身份约束只来自公开签名；字节字面量固定为 u8，原 token 跨度及其解码值保持。

本段沿用 [#66](https://github.com/akemimadoka/Cappu/pull/66) 分离的路由与字节实现，在 main 的具名匹配静态检查之上交付。源码裁决和独立先验保持原范围；各快照的证据及重基说明见 [#78](https://github.com/akemimadoka/Cappu/pull/78)，当前头仍须完成自己的合入门槛。

工作登记为 [#65](https://github.com/akemimadoka/Cappu/issues/65)。普通输出的条件输入缺席新建归宿已在本分支接通；泛型库变体、借用匹配和用户执行仍未完成。匹配 Actions、活跃成员执行与清理由 B 车道接续；本段不新增语言裁决，不把参考执行当作 F0 用户资源 C11 完成证据。

## 产值匹配的能力流

正常 `resource_contracts::analyze` / `resource_moves::analyze` / `resource_flow::analyze`
接通产值 match 的契约、移动及原身份 / 逐能力检查，与显式
`resource_model::analyze_results` → `resource_contracts::resolve` → `resource_flow::check`
使用同一组前置规则。结果源码保留公开拥有条款，仍须经过契约解析。
每个正常臂先把尾值的原有叶 / 成员事实转入臂外结果，
再检查尾值余项及臂局部，读取结果不生成另一份票据。嵌套结果、投影和循环使用同一组原身份。

臂内语句只退役自身作用域的临时值；操作数边界只检查该操作数及其嵌套求值的余项。
较早外层实参和未完成构造仍有独立义务，中途 return 必须一并履行。没有正常后继的
条件 / 短路路径不恢复可达性。条件入口缺席与后续已移动保持区别：只有已证缺席才允许
对应返回叶带新建来源；不同外部刚性身份及共存结构字段不能因共用结果槽而合并。

[C4300–C4319](../../compiler/fixtures/variants/match-result-capabilities.json)及
[专项](../../compiler/verify_match_result_capabilities.py)核对接受 / 拒绝、剩余能力、
原始 / 调用点来源记录、调用可达性与正常出口，两条入口各自比较检查器的 VM / 空 PATH 本机观察。
调用点来源记录包括静态存在但运行不可达的调用，不能把其数量当作实际签发次数。
普通输出的条件输入缺席新建归宿已接通，范围及独立夹具见下文“双端有限变体的原身份路由”。
借用结果与一般品牌未在本单元开放。`evaluation_input::from_checked` 携带臂尾值与 B14 预留，
共用计划为整体位置与大部分操作数位置（含循环条件与短路右项）的产值 match 生成 Action，范围与执行见
[清理 IR 的 C11 生成](f0-cleanup-ir.md#c11-生成)（B31–B33）；静态通过不构成 Coq 证明已完成的证据。

## 已有规则与实现顺序

### Copy 与自定义析构

类的 Copy 声明与自定义析构在定义期互斥（§2.3 / L90），不因类型未使用、零存储或声明顺序而放宽。联合前端在完整类型层以 phase4/code11 指向 Copy 关键字拒绝，不能产生 Model 或 Checked。`copy` / `drop` 字段名仍按字段解析；合法 Copy 类和无 Copy 的析构类保留原规则。

[C4400–C4412](../../compiler/fixtures/variants/copy-destructor.json)与[专项](../../compiler/verify_copy_destructor.py)通过 Model / Checked 的 VM 和隔离本机查询核对定义拒绝及对照，接入普通资源类型门槛。Stage 0 对同样的冲突定义拒绝；无字段 Copy 类的 Stage 0 E0002 单列为范围边界，不能替代 F0 的合法预期。本专项不证明用户析构执行。

共享路径状态模块跟进 A4b `4c8cc69` 的函数内 Cell / Boundary 范围，额外存在性、union 选择和候选成员也按函数分组。全局 Root / Union / 成员与 Source 路径身份保留，通过私有索引访问紧凑状态；接口和上限见[检查后消费约定](resource-checked-interface.md)。普通移动观察、union 观察、标签 / 能力分支和规模回归须分别验证，不能仅以无 union 的规模输入证明额外状态已经改为局部范围。

依据规范 [§2.3](../language-design.md#23-复合值变体与复制丢弃的递归组合规则)、[§2.5](../language-design.md#25-无隐藏标签的-union-与-active-member)、[§2.6](../language-design.md#26-标准库变体与首版显式表示)，及 [D041](../design-discussions.md#d041)、[D047](../design-discussions.md#d047)。Stage 0 的[裸 union、标签与借用匹配](../bootstrap/union.md)提供当前独立参考。

- union 没有隐含标签；只有证明所选成员活跃且初始化时才能投影，成员的类型或尺寸相同也不能替代证明。分支 / 回边合流须保留候选成员、初始化、原身份和剩余能力，状态放宽后重检循环。
- M0 的逻辑 Option 与普通库 `option::Option` 身份不同。库变体以私有标签 / union、经过验证的不变量及公开成员表实现，复制条件由声明决定；当前所选成员是 None 或 Ok 也不能让非 Copy 的完整实例隐式变为 Copy。
- 按值匹配移交载荷，借用匹配保留操作数所有权与整个变体的借用锁。首版借用匹配输入是带公开匹配表的类；逻辑 Option 的借用匹配在当前 Stage 0 明确为 E0002，参考清单分别保留这项边界和库版本的成功 / 冲突场景。
- 资源载荷仍按原身份及逐能力义务检查，活跃成员切换不能抹去未核销票据。裸 union 的线性公开归宿仍是单独的 E0002 参考边界，不把它作为普通类型错误或已支持路径。

后续按独立工作单元接通必要的语法 / 名义与结构类型 / 成员表及契约，再将成员候选与逐路径初始化、移动和能力流整合；生成私有检查后 owner 供清理端消费。Option / 裸 union / 显式表示的成员路径不能仅擦成无证明的整数编号。生产者 / 消费者接口变更请实际受影响负责人复审；活跃成员分派、清理计划和用户 C11 另由执行侧实现并验收。

## 裸 union 条件清理边界

[独立清单](../../compiler/fixtures/variants/union-cleanup-witness.json)登记 C2700–C2799，C2700–C2709 与 C2714–C2716 固定十三份静态观察，C2710–C2713 固定四份 Stage 0 清理参考；[专项](../../compiler/verify_union_cleanup_witness.py)经原 `verify_variant_flow.accept` 接入 Full 的资源流门槛。

静态观察覆盖两个已知成员、合流后不同成员但相同载荷、合流后同一成员但不同载荷、不透明返回、已知成员的部分移出、整个值移出、跨函数查询、零存储成员，以及单一候选但仅条件选定。观察器在移交同一份 Checked 前读取静态事实，计划成功后再按边界编号核对 Boundary Action。观察结果区分初始化、存在性、选择确定性、候选集合和唯一成员。`selection=2` 不选择某个候选，唯一成员也不推出载荷完整。移出整个成员后 union 存储仍存在；在一个分支移出而另一个分支保留时，合流为初始化 1、存储存在性 2、选择状态 1。完整消费规则见[检查后接口](resource-checked-interface.md#union-成员事实与清理分派)。

参考按单模块项目检查。Stage 0 将无字段且无析构器 / 不变量 / 公开匹配表的 class 视为不透明宿主类型，C2705 / C2706 / C2709 保留原源码、Stage 0 的 E1003 和 F0 的静态移动事实。F0 在构造位置（字节 91、63、66）以 10/10 拒绝生成计划，三例均要求 `planned=false`。C2714–C2716 用有实际字段的名义类提供同类移动对照，并要求计划包含对应的边界动作。清理参考的两个载荷都有值为 7 的 u8 字段，其中 Bad 的析构器会整数除零 Trap。裸 union 即使局部已知成员，当前 Stage 0 对这种需清理类型仍以 E0002 关闭；这记录 D032 的实现范围。显式标签包装则分别验证跳过非活跃 Bad 和执行活跃 Bad，解释器与实际 C11 原生程序须一致。此参考不证明 F0 已实现用户析构、运行时成员分派或清理，也不以“所有未知裸 union 均拒绝”代替规范规定的证明路径。

## 具名 match 的表达式语法

用户指出 match 应采用可产值的表达式表示后，本单元撤回尚未提交的 Statement.kind=10 原型。当前 AST 使用 Expr.kind=9 和 `MatchExpression`：记录原表达式 ID、match / & / mut token、唯一操作数与臂范围。独立写法是普通表达式语句，不新增专用 match 语句种类。`MatchArm` 保留公开成员名或通配、可选限定名、载荷绑定 / `_`、原 `=>` token 及独立 Block；`BlockResult` 记录臂的表达式结果，区分空块、显式语句和尾值。`=> value` 使用空语句块加结果，`=> { statements; value }` 保留两部分。表达式可出现在初始化、实参、返回、二元运算及其他 match 的臂结果中。

解析器先登记实际 match 的原 token 索引，跳过 `pub match` 声明表，按内层到外层准备语法；表达式栈仅消费已准备的区间。没有打印 / 重解析源码或构造虚假标识符，也没有引入表达式与块解析的递归调用。匹配记录按源码登记，臂链接保留每个 match 的源码顺序，语法节点继续引用同一扁平 arena。匹配嵌套受 1,024 层上限约束；无 match 的程序不分配 token 索引表并保持原序列化版本 1–5。新语法仅使用版本 6，追加四个 arena，不改变旧格式。

[C2800–C2866](../../compiler/fixtures/variants/named-match-parser.json)包括 43 份正常语法和 17 份错误语法。独立预期覆盖按值 / 共享 / 独占模式、具名 / 限定 / 通配 / 丢弃模式、嵌套与不同函数、else-if / 循环、UTF-8 / CRLF、一次调用操作数、公开声明表共存、表达式位置及块尾值，以及 70 层嵌套和 70 个同层 match 的最高身份索引。空 match、重复成员名和未解析类型等仍可作为语法输入；解析成功不授予穷尽性、成员访问或资源转移证明。

严格分号整合单元补齐 ME30–ME33、ME35–ME37 的 F0 解析边界：match 使用普通二元 / 后缀解析，表达式语句必须以 `;` 结束；只有值臂块保留尾值。固定 AST、运算 token 的确切区间和分组后的来源位置，区分继续运算与新语句。前缀 `*` / `&` 目前只保留语法，C2870–C2871 在普通及资源类型入口显式报告范围不支持，不生成引用执行或误作标量取负。C2806 / C2912 的内部 match 保留为臂尾值；C2912 后由下节的普通结果类型单元接通，最终 Checked 仍关闭。[只读迁移审核器](../../compiler/audit_match_migration.py)用于 #84 的冻结迁移快照，传入迁移前 `--base`、带旧语法定位器的 `--cappu` 和 build/ 下的 `--output`；它只接受 Source、插入位置及明确的字节列变化，不适用于已按新语义升级先验的结果类型快照。严格分号整合自身不表示产值类型、一般引用或清理执行已完成；规范采纳与原子整合门槛见 [#69](https://github.com/akemimadoka/Cappu/pull/69)。

用户已采纳的 [#69](https://github.com/akemimadoka/Cappu/pull/69) 产值规则在普通类型及结果位置准备层的支持见下节；结果的拥有归宿、借用来源、臂局部清理前的实际转移和执行仍待接通。默认签名 / 契约入口和最终 Checked 对产值语法继续以 phase2/code10 关闭；显式普通类型入口不授予初始化或清理证明。借用匹配仍未开放。普通入口按资源扩展边界关闭。[语法专项](../../compiler/verify_named_match_parser.py)经原资源 parser 专项强制调用，不新增重复 Full 门槛。

## match 产值的普通类型

`resource_typed::analyze` 可以检查 match 在初始化、赋值、实参、函数返回、构造字段、二元子项、投影及嵌套表达式中的普通类型。形参、注解、返回类型和外层运算的约束传入各显式尾表达式；块尾值在臂局部退出前解析绑定，运行时表达式编号经过同一 owner 的重映射。透明结构按完整有序形状统一，名义类保持独立身份，不增加隐式数值转换。臂内未注解局部先按现有规则固定类型，不从臂尾的使用倒推其初始化类型。

普通完成但没有尾值的块产生 void；return 和确定无正常出口的控制流不向 match 提供正常值。结果等式的传播等待实际成员表与 first-cover 信息，避免把已完全覆盖后的通配臂误当成正常后继；被排除臂自身仍接受普通名称和类型检查，其潜在正常结果也须兼容。调用按公开返回类型处理，不窥视函数体猜测不返回。短路、实参和部分构造中的正常后继按表达式顺序分析，尚未求值的部分仍接受普通静态检查。

只读 `match_result` 返回可选的普通结果类型和正常完成标记。无正常结果、也没有上下文的独立 match 没有虚构的结果类型；正常 void 明确为类型 0。需命名且没有上下文的无正常结果要求注解。旧 `Match.type_id` 继续表示判别对象类型，不能当作结果类型。Node 的内部占位不替代 `match_result` 的类型见证。

当所有臂均返回时，作为操作数的匹配还须有类型上下文（#356）。记这样的表达式为 M。
在未注解的初始化式里，`M == 1` 缺少操作数类型，比较结果的 bool 和右侧未定整数都不能定型左侧。
`1 == M` 可以先确定左侧整数，再把类型传给右侧。`M == y` 中已定型的 y 也能约束左侧。
算术及负号保留对外层类型的要求，逻辑运算给出 bool。短路跳过的部分仍须通过类型检查。
外层匹配没有正常完成臂时，仍检查显式尾表达式提供的类型。例如 `M + x` 中已有类型的 x 可以给外层提供提示，
即使求值会在 M 处提前返回。尾值 `M + 1` 的整数默认值可用于确定所在匹配的类型，但不能为比较左侧另一个 M 提供类型。
这些提示不产生正常后继。需要命名结果时，若显式尾值和外层都无法提供类型，仍须注解。
[MC-01–MC-43](../../compiler/fixtures/variants/match-operand-context.json) 随局部引用专项共用资源发射器，
核对 Stage 0 E2003 与 F0 4/9 的 match 位置、失败时不输出 C，以及合法上下文下的 C11 执行结果。

若所有臂均无正常后继，显式尾表达式仍须与外层要求及彼此的普通类型兼容（#360）。
例如，尾值 `M + x` 中的 x 为 i32 时，外层匹配不能与 true 比较。裸 return 不提供 void 约束。
独立语句中的裸匹配可以不产生值，给内层 M 加括号、取负或取反后则须有值的类型上下文。
[NC-01–NC-20](../../compiler/fixtures/variants/nested-match-tails.json) 保留两种臂顺序及带上下文的对照。
缺少上下文的三个反例核对 match 的诊断位置。尾值不兼容时，F0 4/19 定位添加冲突约束的模式，
Stage 0 的操作数位置另存。

一臂正常产值、另一臂在显式尾表达式之前已经返回时，仍检查两个尾值的普通类型（#364）。
例如 `Left(v) => v` 产生 i32，另一臂写 `{ return 2; true }` 会因 bool 不兼容被拒绝。
改为 `{ return 2; true; }` 时带分号的表达式不提供尾值，提前返回也不添加隐式 void。
NC-21–NC-36 覆盖丢弃、变量注解、函数返回、臂顺序、分号与嵌套匹配，拒绝时核对无 C 产物，
正例比较 Stage 0 与 C11 执行。C3815、C3839 保留源码并改为拒绝，C3840、C3841 换用同型尾值，
核对外层 u8 与嵌套穷尽匹配的正常完成标记。显式尾值的类型约束不增加运行时前驱或所有权来源。

这些视图不证明结果已初始化、原身份与逐能力归宿、借用存活或清理。独立的 `resource_types::analyze` 签名视图仍以 phase2/code10 拒绝产值语法；正常契约源码入口与显式 `parse_result_source` / `analyze_results` 接通后续检查。Prepared 的只读准备与 Moves 的逐路径支持见下节；原身份 / 逐能力归宿另由本页开头的 Checked 检查，用户 match C11 与完整 L94 验收继续待做。

[C3800–C3841](../../compiler/fixtures/variants/match-result-types.json)及[专项](../../compiler/verify_match_result_types.py)冻结普通结果类型、正常完成、局部身份和工厂边界，解释器与实际空 PATH 本机查询比较同一先验；专项由原 named-match-types 入口调用。C2912、C2942–C2945 的 Source 保持，原“产值范围不支持”先验按新普通类型入口升级；独立签名的范围拒绝与 Prepared / Contracts / Checked 的阶段边界分别检查。聚合类型编号先验按既有依赖顺序修正，透明 struct 与名义 class 的对照保持区分。

## 具名 match 的普通静态检查

首批接通已采纳 §2.6 的独立按值、无尾值块臂范围。它仍是 Expr.kind=9，独立使用沿普通表达式语句进入检查。签名拥有者压紧运行时表达式时同时重映射 match 的表达式及唯一操作数；原 match / 模式 / 绑定 token、臂 ID 和块 ID 保留。原来的语法清单中 `Choice` 未声明的场景现在按普通未定义类型拒绝，原 Source 和 AST 预期保留。

`resource_bind` 为每个具名载荷产生独立 Payload 身份，名称 Binding.kind=5 引用该身份，普通 let 仍为 kind=4 及真实语句 ID。载荷在臂体开始前进入作用域，臂结束即退出；同名参数、其他臂及后续表达式不会接收该绑定。载荷绑定自身不可赋值。所有臂均解析名称，不因较早通配或重复成员而跳过普通检查。

`resource_typed` 依唯一操作数的实际完整类型寻找规范化的有限标签关系，再使用该关系的公开成员表解析名字；限定名须对应同一名义类。同型载荷的两个成员保持不同成员身份。非 void 成员必须带绑定或 `_`，void 成员可省略绑定。覆盖与可达性按源码顺序计算，通配仅覆盖尚未覆盖的成员；重复臂仍检查普通类型，但不为函数返回分析增加正常路径。空匹配或遗漏仍可能的成员拒绝。

类型求解沿原延迟投影队列等待操作数类型固定，再将成员的完整字段类型赋给载荷读取，唤醒其投影和后续局部推断。载荷读取使用 Node.kind=15，匹配表达式使用 kind=14；原 kind=1–13、普通 Local 的真实语句身份及无 match 输入的原诊断顺序保留。只读 Match / MatchArm / Payload 视图发布规范化关系、case、绑定和首个覆盖信息；这些记录不证明载荷已移动、义务已履行或余项已清理。

`BodyTypes` 只证明普通类型，存储准备接通后的边界见下节。逐路径移动、清理端的载荷移交、余项臂前清理、所有权合流及结果归宿仍需分别接通，不能把新节点静默忽略或把普通类型当作最终 Checked。完整产值规则、借用与整个变体锁、泛型库 Option / Result 及用户 match 执行仍待接通。

[C2900–C2951](../../compiler/fixtures/variants/named-match-types.json)冻结 45 项先验，其中 19 项普通类型观察，另外覆盖普通拒绝和明确未支持边界。[专项](../../compiler/verify_named_match_types.py)比较 VM 与实际隔离空 PATH 本机观察器，查询实际成员、载荷绑定来源 / 类型、局部类型和真实投影路径，并接入原资源类型专项。70 个匹配及载荷身份用动态输出查询，不以旧观察表的固定容量裁剪。另检查携带线性能力的载荷仍保留其完整字段类型；该观察不核销线性义务，最终资源入口仍受公开归宿契约约束。它验证 F0 检查算法，不代表用户 match 已经经 F0 生成并执行 C11。验证结果另在本页证据段记录。

## match 的独立判别存储与臂作用域

存储准备沿用已通过普通类型检查的 Match / Payload 身份，不合成 AST 节点或 let 语句。Place.kind=4 是载荷绑定存储，root 为 Payload ID；kind=5 是一次求值后匹配所拥有的完整判别存储，root 为 Match ID。它们与原参数、局部及求值临时分开，类型继续保留完整字段 / 能力。载荷读取的 Value.place 指向本臂绑定，投影仍引用真实字段；独立判别存储的 tag 路径和所选 payload / member 路径都指向该存储，不能误用原输入或另一匹配的标签。

生成路径追加在原 BodyTypes 路径索引之后，原路径编号和原参数 / 局部根编号保持。公开的 `place_step` 统一返回规范化真实字段；同一实际根及路径仍复用 Place 身份。无 match 输入不建立新增的块到臂索引或生成路径，原查询的内容及次序由旧专项对照。

Prepared 发布只读 Match（原表达式 / 操作数、独立存储、tag 路径、transfer / join 锚点）与 MatchArm（所属匹配、臂作用域、所选成员 / 可选绑定路径、entry / residual 锚点）。臂作用域的 parent 是匹配表达式所属作用域；载荷最先加入 Scope.members，然后按原声明顺序加入臂内局部，因此逆序退出会先处理臂内局部。不同臂的同名绑定各有存储；重复或已被通配覆盖的臂也保留其普通作用域信息。

新增锚点 kind=10 表示原操作数转入独立判别存储；kind=11 保存选择成员并完成可选载荷绑定后的状态，不执行隐式丢弃；kind=12 保存进入臂体前尚待清理的完整判别余项；kind=13 表示正常匹配结果的汇合位置。它们引用同 owner 的原 Value / Place / Scope 和 token 位置，不伪装为源语句。实际执行顺序须沿 Match / MatchArm 控制关系消费，不能把全局边界表的物理编号当作顺序指令流；锚点存在本身不证明其可达、初始化或清理义务已经检查。

Prepared 本身不证明移动或能力义务；后续逐臂移动及最终能力检查的接通范围见下节。最终能力入口在路径缓存失败且含 match 时先经 Moves 转交原诊断；路径检查成功后按真实所选成员转交原身份和能力。普通输入的能力优先及条件输入的授权优先保持，线性契约仍可能先拒绝缺少条件归宿摘要的输入。原 45 项类型场景的 Source 与类型预期保留，仅更新已经推进的工厂边界；70 次重复消费同一非 Copy 输入的语法规模场景仍不是合法移动程序。

[C3000–C3018](../../compiler/fixtures/variants/named-match-storage.json)逐字节复用 19 份类型成功输入，独立列出原输入的真实根 / 路径、匹配 / 臂作用域、载荷 / 局部次序及新锚点预期。[存储专项](../../compiler/verify_named_match_storage.py)动态查询同 owner 的实际 Prepared，在 VM 与隔离空 PATH 本机对照；原存储门槛强制调用此专项。它还核对 Expr / Match / 原操作数一致、判别存储与原输入分离、tag / member 属于同一判别存储、载荷绑定所属臂以及锚点参数；不把普通准备记录当作可执行 IR。验收结果另记于本页证据段。

## match 的结果位置与臂结果预留

`resource_storage::prepare` 可准备产值 match 的普通位置数据。只读 `match_result` 另列结果类型、普通正常完成标记与可选结果 Place，原 Match 的判别对象字段保持原义。正常非 void 结果使用独立的 kind=3 临时根，其 Value 属于外层词法作用域，不能复用判别存储、载荷或臂局部；嵌套 match 的内层结果属于包含它的外层臂，两个结果根仍不同。正常 void 与无正常完成均无物理结果槽，依类型及 normal 区分；旧无结果语法保留原占位表，逻辑结果接口不把占位公布为结果槽。

`arm_result` 保留原臂尾 Value 与可选 kind=14 结果预留锚点。只有 first-cover 且普通正常完成的臂在其 B2 前预留结果；return、死路径、重复臂和完全覆盖后的通配臂不产生 B14。B14 引用本臂 Scope、原尾值及外层结果 Place（void 无 Place），不合成 let 或重用臂局部存储。无尾值的正常 void 使用原箭头位置；有尾值时使用原表达式来源。全局锚点表仍不是执行顺序；消费者先转移 / 预留结果，再按 B1 口径清理尾值表达式的临时余项，最后沿 B2 清理臂局部与绑定载荷。B14 对应已预留、尾值临时尚待清理的边界，B2 对应尾值临时已退休、臂局部 / 绑定尚待清理的边界，不另加一个 B1；判别余项已在 B12 臂前处理。

结果位置及 B14 本身不证明初始化、移动、能力归宿或清理。正常源码与显式模型入口均须逐层建立 Contracts / Moves / Checked；支持范围见后续各节。`Moves` 和 `Checked` 的只读 `match_result` / `arm_result` / `scope_tail` 从各自保留的同一个 owner 转发，消费者可直接取得结果槽、原臂尾 Value 与词法块尾值，无须重新解析源码。Prepared 或 Moves 不能升格为 Checked；资源计划对操作数位置的产值 match 仍以 phase10/code10 拒绝。

C3910 / C3912 和对应的 C4010 / C4012 保留原源码。普通臂要求 `u8`，另一臂在直接或嵌套返回后写了 `true`，
因此在准备存储前报 5/19。C3918 / C3919 和 C4040 / C4041 只将尾值改为 `0`，仍保留尾值来源，
仅正常臂预留并初始化结果槽。

[C3900–C3919](../../compiler/fixtures/variants/match-result-storage.json)及[结果存储专项](../../compiler/verify_match_result_storage.py)对 Prepared / Moves / Checked 分别比较同一组正常 / 无正常 / void、臂局部与载荷、嵌套、投影、构造中断、覆盖和 UTF-8 位置的独立先验，并核对 `scope_tail` 与原臂尾 Value 一致及工厂边界；原存储专项强制调用。VM 与实际空 PATH 本机查询对照的是位置与锚点，不是用户 match 的 C11 执行。

## match 的逐成员初始化与移动

产值 match 的路径检查先求值实际所选臂的尾值，按已有 Copy / 移动规则缓存并转交其真实 union 候选，在 B14 初始化外层结果位置。B14 保留尾值临时余项的清理前状态；先退休这些临时根，再记录 B2，最后退休臂局部与绑定载荷。只合并正常后继；return、未选臂和被覆盖臂不贡献已初始化结果。B13 记录可供外层消费的合流结果，随后才按外层需要复制 / 移动或保持用于投影。非 Copy 的结果投影保留聚合根至字段读取，不能把整个结果提前移动；结果成员候选由实际臂转交，不重新猜测或扩大为任意成员。

嵌套 return 会停止后续实参、构造字段和投影；未知短路的未求值路径仍可正常继续。臂内语句只退休本词法范围的求值临时值，保留外层较早实参及部分构造的余项；操作数 B12 之后则只退休本次操作数树及其内部臂作用域的临时拥有者，不清掉同一外层作用域中较早实参的包装余项。这些是路径状态及清理候选边界，实际清理执行与 Trap 顺序仍由后续消费者实现。

[C4000–C4041](../../compiler/fixtures/variants/match-result-moves.json)及[结果移动专项](../../compiler/verify_match_result_moves.py)由原 named-match-moves 入口调用，比较 B14 / B2 / B13 的初始化、尾值移动、无正常后继、结果成员候选和指定真实根的余项状态，并覆盖非 Copy 二次读取反例。VM 与实际空 PATH 本机检查的是 F0 路径算法；Moves 本身不证明能力归宿，该职责由 Checked 承担，也不表示用户 match 已经生成或执行。

共享路径状态引擎为真实载荷根和独立判别根建立普通初始化、存在性、union 选择及候选成员记录，并继续按函数分组；原参数 / 局部 / Value 的逻辑根编号保留，新根追加。Node.kind15 是对载荷存储的别名读取，与普通局部一样检查当前路径是否完整，不创建另一份值。别名 Value 的候选缓存仍与真实存储分开，不作为独立拥有者保存。

操作数只求值一次，读取时沿原规则检查完整初始化和 Copy / 移动，再将其候选成员缓存装入独立判别存储，记录 Boundary10。每个仍可能的实际成员选择源码中第一个覆盖臂，逐一恢复相同匹配入口并收窄该对象的真实 union。通配臂覆盖多个成员时，其代码须在每种所选成员状态下成立；不同成员不因载荷同型而合为一个。只读 MatchCase 保留原关系 case ID、所选臂和跨求值 / 循环汇总的可达性，普通类型检查仍覆盖未选中臂。

有绑定的载荷转交到本臂独立存储，内部 union 候选按真实相对路径转交。无绑定载荷（含 `Name(_)`、通配和无绑定的 void 成员）仍归判别余项所有，在 Boundary11 / 12 中保留初始化及成员事实；是否有权丢弃仍由后续能力 / 义务层裁决。Boundary12 保存实际清理前的状态，随后在进入臂体前清空判别存储。普通臂局部退出按已有 scope 状态处理；正常完成的臂进入汇合，函数 return 或不终止的分支不贡献正常后继。所有可达臂都无正常后继时，不产生 Boundary13 或外层表达式语句的正常完成记录。循环仍按原状态放宽后重检，不能第二次读取已消费且未补回的输入。

移动层不执行析构或核销线性义务，也不替代原身份 / 能力来源的分支转交证明。路径检查失败由最终入口转交原诊断；路径成功后还须通过下节的逐能力检查才能形成最终 Checked。缺少必要条件归宿摘要的线性接口仍可先按原契约边界拒绝。

[C3100–C3149](../../compiler/fixtures/variants/named-match-moves.json)冻结 36 项先验：26 项接受状态观察和 10 项拒绝，17 份 Source 逐字节复用原类型成功输入。覆盖首个覆盖 / 通配、正常与返回分支合流、已知或来自另一对象的标签、载荷重复 / 部分移动、循环重检 / 补回、不可达匹配和 70 个函数分组。[专项](../../compiler/verify_named_match_moves.py)检查同 owner 的 Moves、Boundary10–13 和臂状态，逐个核对成员到臂的来源；额外核对所有可达臂体边界中判别存储均已退休。原移动门槛强制集成此专项，实际 VM / 隔离本机的判定和观察对照不构成用户 match 代码生成声明。验收结果另记于本页证据段。

## match 的原身份与逐能力义务

`resource_flow` 接通独立按值、无尾值匹配的最终 Checked。操作数先按现有移动规则求值一次，其逐叶来源和完整能力转入独立判别根；载荷绑定与判别根分别使用 Root.kind=4 / 5，追加在原参数、局部及 Value 根之后。根的 kind / index / 完整类型须与同一 Contracts 缓存的路径见证一致，不能接入其他 Prepared 或外部提供的状态。

能力遍历维护当前执行边的成员候选，构造、读取、存储、标签条件、分支汇合及循环重检均按真实相对字段路径更新。MatchCase.reachable 是路径层跨循环的汇总信息；还须与当前判别根的候选相交，不能把曾经可达的成员当作本轮实际成员。调用结果只使用公开签名，不窥视私有函数体推断它总返回空成员。

每个可行成员从相同匹配入口恢复，再选择首个覆盖臂。未选成员的条件输入来源记为实际不存在；所选完整载荷的每一叶保留原来源位和完整能力，转交到对应绑定。路径见证可将选中载荷的条件存在性提升为确定存在，但不能为缺失来源签发新票。绑定余下能力及未绑定载荷 / 其他字段的义务分别受检：判别余项在臂体前必须可丢弃，绑定则在其实际正常退出或 return 路径履约。`Name(_)` 或通配不能抹去活票，核销 A 也不能自动核销同值的 B。

只合并正常完成臂的能力状态，原输入身份仍按既有 rigid 规则对应；函数 return 分别检查公开归宿和剩余义务。所有臂均无正常后继时不制造正常结果。原身份不能换成同类型的其他输入或新签发值，循环不能重复使用已经消费且没有补回的载荷。不可达匹配仍接受普通定义期检查，但不执行调用或产生运行期履约义务；即使 extern 未被调用，也必须有显式合法授权。

[C3200–C3233](../../compiler/fixtures/variants/named-match-capabilities.json)固定 34 项先验，17 项接受、17 项拒绝，覆盖双能力 / 部分核销、条件载荷、原身份返回与条件核销、聚合载荷、循环补回、死路径、授权错误、12 个函数的独立身份组，以及各匹配臂对外层票据处置不一致的正常 / 返回路径。[专项](../../compiler/verify_named_match_capabilities.py)比较 VM 与实际隔离空 PATH 本机检查程序，查询真实载荷叶路径 / 完整能力、rigid / 新建来源数、调用身份和可达性，并经资源流门槛强制执行。原类型场景的合法无能力匹配现在可进入 Checked；重复消费及未支持契约仍保留原诊断。

Checked 仍不是执行计划。匹配 Actions 由下段的共用计划生成，清理与用户 C11 执行见 [F0 清理 IR](f0-cleanup-ir.md)。

后续[共用计划输入](resource-checked-interface.md#共用求值计划)接收同一 Checked 的匹配、首覆盖 case / arm、独立判别与载荷存储及 B10–13 元数据。完整 SourcePlace 路径使用自己的 arena，原字段 / 类型 / 存储身份保持；旧 from_moves 不带这组数据。计划侧据此生成[匹配 Actions](resource-checked-interface.md#匹配-actions)。[C3300–C3319](../../compiler/fixtures/variants/match-evaluation-input.json)及[专项](../../compiler/verify_match_evaluation_input.py)经匹配能力流强制接线，验收结果另记证据段。

## match 清理消费接口

Claude 对 `f360d9d` 的[消费侧复审](https://github.com/akemimadoka/Cappu/pull/66#issuecomment-7463025696)指出两处需在匹配进入最终 Checked 前写定的接口。当前采用以下约定，沿用 §2.3.1 / §2.6 的清理顺序，不新增语言规则。

共用求值计划后续必须按下列次序生成，而两个执行端消费同一 Action 流：

1. 求值一次操作数，将结果转入独立判别存储，再到 B10。
2. 读取该存储自己的标签，按公开有限关系分派到第一个覆盖臂。绑定臂先将所选载荷转入本臂存储，再到 B11；没有绑定则直接到 B11。
3. 到 B12，以其清理前状态清理判别余项，完成后退休整个判别存储，再执行臂体。未绑定载荷与其他字段统一按字段声明逆序清理，不能在 B11 提前析构。已转交的载荷不属于余项。union 的清理只访问该对象所选且仍初始化的路径，部分移出值沿剩余路径处理。
4. 带结果预留锚点的正常臂先经 B14 预留结果并清理尾值表达式的临时余项；随后在作用域退出 B2，先清理臂局部，再处理仍由绑定持有的载荷，跳到匹配汇合点。B13 仅接收正常后继，最后到外层独立表达式语句的 B1。
5. 臂内函数 return 沿既有路径先预留函数结果，再到 B3 清理所退出的存储并返回，不经过该臂的正常 B2、B13 或外层 B1。Trap 不沿任何正常清理后继继续执行。

每个源码臂只保留一对静态 B11 / B12 和一份臂代码。通配臂覆盖多个成员时，运行期按当前判别存储自己的标签选择清理路径；静态逐成员检查合并到同一边界视图，不生成同一次运行中连续执行的多份清理。边界中多个候选表示不同可能执行，不能作为多个同时存在的 union 成员。标签读取只用于分派 / 选择，不重新求值操作数。

这些次序是生产者 / 消费者的对接要求。共用计划已按此生成匹配 Actions，清理端不得从 Prepared / Moves 自行重建执行计划；手写 Action 先验见[匹配 Actions](resource-checked-interface.md#匹配-actions)，解释器与 C11 的实际执行对照见 [F0 清理 IR](f0-cleanup-ir.md)。

[C3180–C3193](../../compiler/fixtures/variants/named-match-cleanup-views.json)独立列出 14 份真实边界视图先验，包含成员丢弃、绑定、通配共用、已知成员、void、全返回 / 部分返回、死匹配、循环重建、改变字段声明顺序及臂内部分移动。[专项](../../compiler/verify_named_match_cleanup_views.py)检查 B11 / B12 中根、tag、payload union、每个成员与其候选、前后余项字段及绑定的状态，并沿实际作用域检查臂体已不再拥有判别存储。它经原 match 移动专项集成，不增加重复 Full 门槛。验证状态与失败记录另见证据段；这些状态查询不证明析构、能力核销或 Action 执行。

## 冻结输入

[清单](../../compiler/fixtures/variants/cases.json)登记 C1500–C1599，首批 C1500–C1552 共 53 项，状态为 planned：23 正常返回、25 静态拒绝、1 整数 Trap、4 范围不支持。新增场景后续续号，不能按实现输出反向修改已冻结预期。

| 范围 | 先验覆盖 |
| --- | --- |
| C1500–C1507、C1546 | 裸 union 的已知 / 错误 / 未知成员、借用锁、分支 / 回边和零存储成员切换 |
| C1508–C1512、C1538–C1539、C1547 | 逻辑 Option 按值匹配、穷尽性、Copy / 移动、死臂类型检查、单臂事件与 UTF-8 / CRLF Trap、零存储求值 |
| C1513–C1515 | 库 Option 的共享 / 独占匹配、载荷更新及绑定存活时的整值冲突 |
| C1516–C1518、C1527–C1529 | 线性载荷移出 / 核销 / 重建、遗留义务及两个入口身份交换反例 |
| C1519–C1526、C1549 | 有限标签不变量、受保护字段、标签验证 / 失效、公开成员表和显式 Copy |
| C1530–C1537、C1542–C1545、C1548 | 普通标准库 Option / Either / Result：公开匹配、条件 Copy、完整类型参数、私有表示、返回成员契约及逻辑 / 库身份区别 |
| C1540–C1541 | affine Option 在循环与分支上合流，保留初始化与成员状态 |
| C1550–C1552 | 逻辑 Option 借用匹配的三个显式 E0002 参考边界 |

每项保留原源码、目标位宽、宿主绑定、返回值 / 资源身份 / 逐能力核销账本或精确错误码，以及观察事件。Trap 独立固定原表达式起点的 UTF-8 字节偏移；行列按现有源位置规则核对。标准库场景实际生成项目清单，读取仓库 stdlib 包，不复制伪造的库定义。

## 参考预检

```powershell
python compiler/verify_variant_reference.py --cappu <stage0-cappu.exe>
python -m unittest compiler.tests.test_variant_reference
```

[参考验证器](../../compiler/verify_variant_reference.py)仅调用 Stage 0，对接受项分别执行解释器、实际 GCC 构建及复制到独立目录后的空 PATH 本机程序，核对结构化账本、观察事件和所选 Trap 位置。拒绝与不支持项分别以退出码 1 / 2 核对 check、build 和没有 C / 二进制；不可将生成器异常视作静态拒绝。语言检查不由 Python 承担。

报告固定保留 `mode=seed-only`、`f0_variants_verified=false`；即使将来清单激活，参考入口也不因此升级为 F0 证明。单纯 seed 正反例与当前核心通过不代替 F0 的解析 / 类型 / 活跃成员检查、用户程序生成、非作者复审或最终当前提交 Full。

## 初次预检中的修正

冻结提交前的失败报告全部保留。首轮 C1513 使用了逻辑 Option 的借用匹配，与已经记录的 E0002 边界不符；改为普通库 Option，并新增 C1550–C1552 保留原三份边界源码。第二轮的标签类缺少受保护 tag / payload，与有限标签不变量的既有要求不符；补上 priv 后继续验证，不改语言规则。第三轮 Trap 偏移先验错写为斜杠位置，按已有表达式来源规则改为 `x / 0` 的原起点。另修正参考验证器生成 TOML 时的换行转义。上述调整发生于冻结前，不根据 F0 输出生成预期。

## 裸 union 生产解析与关闭边界

[生产解析器](../../compiler/src/parser.cappu)现在把 `union U { name: Type, ... }` 写入现有声明 / 字段 arena；`Aggregate.kind` 的 1=struct、2=class 保留，新增 3=union。成员声明顺序、原类型 token、字段来源及 capability 修饰仍引用同一 AST / Source；构造与投影沿用普通记录 / 字段表达式，不因此建立活跃成员事实。普通 union 使用现有 v2 AST，包含资源语法时沿用 v3；旧树格式与编号不变。

最初的解析单元在普通布局层关闭 union。普通 union 布局接通后，该关闭边界移到 [函数体绑定入口](../../compiler/src/bind.cappu)：即使 types::Program 已有布局，也以 code 10 拒绝创建包含 union 的旧函数体 owner；未使用的声明同样关闭。资源完整类型单元允许非空 union 进入 Signatures / Bound / Types，现也接通普通 BodyTypes / Prepared；空 union 仍为 phase 2 / code 10。[契约入口](../../compiler/src/resource_contracts.cappu)现允许普通 union、局部带票 union 与新建条件输出；裸线性输入及原身份输出路由穿过 union 时以 phase7/code10 显式关闭，互斥输出保留条件性。资源语法在普通入口的既有范围拒绝保持。BodyTypes / Prepared 只证明普通类型 / 存储，成员状态另由共享状态引擎检查，不能混作最终资源或代码生成 owner。

[解析清单 C1600–C1623](../../compiler/fixtures/variants/parser.json)有 18 个合法语法树和 6 个语法拒绝，登记区间 C1600–C1649。先验手写树覆盖三类声明区别、字段顺序、构造 / 投影 / 切换语句、前向字段类型、参数 / 返回、UTF-8 / CRLF、能力记录、零存储成员，亦刻意保留重复字段、多个构造成员、递归 union 等尚未做语义裁决的语法树。两个普通 struct / class 对照不带 union 关闭预期。C1622 的泛型 union 声明可解析，字段类型保留为 T。类型参数的区间由 G1-14 另验。单态类型、资源签名和检查入口仍在声明名处拒绝模板，两个旧发射器也不得生成 C。成员访问修饰仍在语法阶段拒绝。

```powershell
python compiler/verify_variant_parser.py --cappu <stage0-cappu.exe>
python -m unittest compiler.tests.test_variant_parser
```

[专项](../../compiler/verify_variant_parser.py)实际构建 Cappu AST 驱动，逐项比较 VM / 隔离本机序列化结果与独立树。九个损坏控制覆盖将 union 冒充 struct / class、未定义 kind、布尔 / 浮点冒充整数、外部字段范围、无归属字段和错误来源。16 个 union 语法场景另在双端查询普通 types 的布局成功或精确错误、资源 Signatures 的接受 / 原声明错误，以及最终 Checked 的关闭阶段 / code / 字节位置，再实际调用两种 C11 驱动，要求精确失败且没有 C 输出。重复字段、递归与多成员构造各保留其更早的精确错误。成功的语法报告始终 `active_member_semantics_verified=false`；不将范围关闭定义为 union 的最终语言语义。

## 普通 union 的完整成员类型与重叠布局

[types.cappu](../../compiler/src/types.cappu)的私有 types::Program 只证明声明 / 类型 / 布局，现支持非空、普通单态 union。成员完整类型沿既有依赖图解析，前向引用允许，递归拥有拒绝。所有非零存储成员偏移为零；整体大小是成员大小最大值按最大对齐取整，检查目标地址空间溢出。void / 零存储成员继续保留逻辑路径但 offset=None，不制造实际 C 字段。

union 和 struct 分别按声明种类、成员名称 / 顺序、完整类型及嵌入标记规范化；同形 union 透明别名共享类型身份，union / struct 即使字段和布局相同也不混合。名义 class 载荷的身份保留，不因布局相同而合并。union 的 Copy 要求所有成员可复制，嵌套传播；没有观察当前活跃成员便宣称整体可 Copy 的捷径。

当前空 union 暂保留 phase1/code8 的显式范围关闭，Stage 0 对同一源码以 E2008 拒绝；不把两种分类冒充完全一致。union 中的字段提升，以及将 union 当作不重叠嵌入子对象，均明确不支持；普通命名字段可包含 union。资源 capability 修饰、泛型和借用仍沿各自当前范围边界，不从此普通布局单元推定已经接通。

[类型清单 C1650–C1683](../../compiler/fixtures/variants/types.json)含 22 个独立布局 / 身份正例、12 个错误或范围边界，登记区间 C1650–C1699。覆盖最大大小与最大对齐来自不同成员、尾部取整、嵌套与零存储、透明 / 名义身份、全部成员 Copy、前向依赖、递归、重复 / 未知名称、32 位目标边界与 UINT64_MAX 尾部对齐溢出。

```powershell
python compiler/verify_variant_types.py --cappu <stage0-cappu.exe>
python -m unittest compiler.tests.test_variant_types
```

[专项](../../compiler/verify_variant_types.py)复用既有独立观察校验器，实际 VM / 本机查询 Cappu 类型器，并为 22 个成功手写布局生成独立 C ABI 探针，编译后在空 PATH 下运行静态断言。该探针由测试按固定 schema 写出，用来核对宿主 ABI，不是 Cappu 后端的 union 用户程序。11 个观察损坏控制检查偏移、大小 / 对齐、完整类型、声明种类与 Copy；快速控制另检查 union / struct 形状池分离及没有提示关系时的规范身份。

普通 types::Program 有 union 布局后仍不能通过 bind / typed 进入后端：标量驱动在 extended 语法边界拒绝，聚合驱动在 union 名称处拒绝；资源 Checked 已接通当前普通 / 局部范围，但两个旧后端仍要求各自 IR owner。成员状态分析本身也不等于资源守恒或可执行清理证明，不会用 C 的 union 读取规则代替这些要求。

## 含完整成员能力的 union 类型图

[资源签名](../../compiler/src/resource_types.cappu)、[绑定](../../compiler/src/resource_bind.cappu)与[完整模型](../../compiler/src/resource_model.cappu)现支持普通非空单态 union。TypeUse.kind 与声明一致为 3；构造在绑定层要求恰好一个有效命名成员，保留所选字段的真实身份和原初始化表达式。此阶段尚不检查表达式完整类型、active member 或转移义务，不能当作合法用户程序。

模型按完整成员类型规范化 union：成员所含 class 的能力集合不擦除，union / struct 使用不同形状池，类保持名义身份。当前无自定义析构的有限类型图中，Copy 和类型级 discardable 分别要求全部成员满足；后者不是当前所选载荷的流事实或已经生成的清理代码。支持前向、共享 DAG 与零存储逻辑成员；字段提升 / union 子对象嵌入、union 自身附加能力与空 union 保持明确范围边界。含能力字段仍限已有空名义 class 子集。

模型保留 ID 6 的历史 kind=3 哨兵，聚合从 ID 7 起。状态分析和条件路径只把 ID>=7 的 kind=3 当作 union，不误拒普通程序。BodyTypes / Prepared 已允许 union，当前 Contracts 对裸线性输入及原身份 union 输出路由报告范围边界；新建输出和局部互斥负载由能力流的条件槽位处理，不能从完整类型图推导成员初始化。

[C1750–C1779](../../compiler/fixtures/variants/model.json) 登记 C1750–C1799，包含 16 个完整模型正例和 14 个声明 / 构造错误或范围边界。先验复用固定的原资源模型清单，记录其 SHA 与每项显式表变更；关键的交叉形状、同形 union、不同成员完整类型和 70 能力字段均有独立变更记录，不由本轮编译器输出生成预期。

```powershell
python compiler/verify_variant_model.py --cappu <stage0-cappu.exe>
python -m unittest compiler.tests.test_variant_model
```

[专项](../../compiler/verify_variant_model.py)复用原严格完整表观察器，实际比较 VM / 隔离空 PATH 本机模型，并逐项查询 Signatures、BodyTypes、Contracts 与 Checked。沿用原 owner / 100 层共享 DAG 控制，另检查 union 种类、形状池与阶段协议；当前普通 BodyTypes / Contracts 可以接受；Checked 还要求有效宿主绑定、完整成员状态和能力流，70 能力模型的未配置 extern 因而在 Checked 报 phase9/code5。模型子报告本身仍明确 `function_bodies_verified=false`、`active_member_semantics_verified=false`、`user_union_codegen_verified=false`；类型图专项不代替独立成员状态专项，也不提供大小、对齐、资源布局或用户程序生成证明。

## 候选成员、存储存在性与逐路径初始化

[共享状态引擎](../../compiler/src/resource_path_state.cappu)现对同一 `Prepared` 验证 union 读取 / 转移。每个参数、局部与表达式逻辑结果按真实字段路径登记所含 union；候选成员用动态布尔向量，类型、成员名称 / 顺序和完整能力继续引用原 owner。构造仅选择一个成员，完整调用结果 / 参数保留所有可能成员，单成员 union 因只有一个候选可直接选择。数值相等不提供成员证明。

状态分别记录初始化（0=无初始化部分，1=条件或部分，2=完整）、存储存在性，以及成员选择（0=无已初始化成员，1=某些路径上没有确定选择，2=选择存在且候选集合有效）。成员部分移出保留其选择和其他字段，整成员移出清除选择；整 union 移出还清除该存储存在性。读取必须满足每个祖先 union 的唯一成员证明与所选字段完整初始化。整个 union 可在候选不唯一但整体完整时复制 / 移动；Copy 资格继续按所有成员，不取决于当前选中哪一项。

表达式求值先缓存逻辑结果的嵌套成员事实，再移动源存储，装入目标时从缓存恢复。构造与整值转移不会把嵌套 union 简化成无选择的完整结构。成员切换在 RHS 完成后处置旧目标状态，再清除旧成员、写入新成员。目标的存储 / 祖先在 RHS 后重新检查，不能由 RHS 移走整个 union 或外层对象后再写回一个字段。这里验证初始化与成员状态；旧载荷的线性守恒、确定性清理仍由后续能力 / 执行层完成。

分支和短路对候选取并集，对初始化 / 存在性合流；回边状态放宽后重检条件和循环体，直到稳定。静态死路径仍检查普通类型，不导出成员 / 移动效果，保留不可达 Boundary。没有 union 的旧稀疏 Cell 分区与状态保持；含 union 的必要路径物化，普通不含 union 的巨大 Copy 子图仍保持共享。每个逻辑根最多 256 个 union 出现、路径最多 128 字段，成员总位及状态 / 边界、快照有显式 1,048,576 单元预算；超限为 phase8/code10，不静默截断。

状态 Data 只含本次 Prepared 的只读分析表，未独立绑定最终可执行 owner。消费者仍须借用同一 Prepared；Data 不可替代 Moves / Checked / IR。普通错误保留原类型阶段；phase8/code1 为初始化 / 存储不可用，code11 为缺少唯一活跃成员证明，code10 为分析预算边界。状态本身不签发、核销或验证资源原身份。

[C1800–C1835](../../compiler/fixtures/variants/state.json)固定 36 项先验，覆盖直接 / 错误 / 未知成员、单成员参数、Copy / affine 整值转移、嵌套、部分负载及兄弟字段、重建 / 覆盖、分支 / 回边、零存储、RHS 移走祖先和死路径；四个补充探针验证第 70 个成员与出现次数 / 路径深度限额。36 份源码的 Stage 0 check 裁决另核对，不把参考结果视为 F0 分析成功。

```powershell
python compiler/verify_variant_state.py --cappu <stage0-cappu.exe>
python -m unittest compiler.tests.test_variant_state
```

[专项](../../compiler/verify_variant_state.py)实际构建 Cappu 状态查询消费者，VM / 隔离空 PATH 本机分别核对固定观察和精确诊断。普通观察器的成员位图只用于小样例显示；70 成员探针逐位查询原动态向量，不使用该显示位图。报告只在此范围设置 `union_member_state_verified=true`，同时保留 `capability_flow_verified=false`、`cleanup_verified=false` 与 `user_union_codegen_verified=false`。普通 / 局部 union 的最终 Checked 已在下一层接通；本状态专项仍不证明资源守恒或用户 C11 程序。

## 普通与局部带票 union 的最终 Checked

[契约层](../../compiler/src/resource_contracts.cappu)允许普通 union 的参数 / 返回、局部带票 union 与新建线性 union 输出。裸线性输入及原身份路由穿过 union 仍报告 phase7/code10，保留真实签名 / 路由位置，与 Stage 0 的公开 active-member 归宿边界一致。互斥输出枚举潜在叶，同时保留其条件性；C1879 的原源码现接受，上一单元的 F0 范围差异及报告仍保留在历史证据中。

[能力流](../../compiler/src/resource_flow.cappu)为局部 / 表达式登记潜在成员叶。路径经过 union 的槽位可为缺席（0）、条件存在（1）或确定存在（2），整值转移保持该状态及来源集合，再清空原位置。普通票据参数 / 核销仍要求确定存在，成员与初始化最终由同一 Prepared 的 Moves 状态检查；条件槽位不授予无证明的成员读取。普通结构中的无条件叶继续遵循原规则。

构造只装入所选成员的槽位，其余为空。覆盖完整成员前，RHS 先求值并合法移走 / 核销负载，再检查整个旧 union 的潜在义务；不能只检查新成员路径而漏掉旧成员或未移出的兄弟票据。嵌套检查限定在该 union 的真实路径前缀，不处置外部无关兄弟字段。正常退出、丢弃临时和整值覆盖仍拒绝任何可能遗留义务；已知不返回的循环无正常退出。

既有刚性输入来源、逐能力核销许可和返回原身份检查不放宽：票据装入 union 不能获得新的消费许可，返回新票不能冒充原票，分支交换两张入口票据仍拒绝。私有新签发来源可以沿互斥路径取并集；同一个签发站点不代表多次运行产生同一个票号。单文件 Grant / Primitive 范围仍按 A4b，不代表模块授权。

Moves / Checked 新增 `member_root_count/member_root`、`union_count/union_info`、`union_path_count/union_path_at`、`presence_at`、`selection_at` 与 `member_possible`，直接转发其私有同源状态见证。成员路径是第四个独立 arena，不与存储片段、资源 Slot 或契约 Leaf 的路径混读。详细消费约定见 [Checked 接口](resource-checked-interface.md)。两个旧 C11 后端继续拒绝这个 owner；清理端须另外产生自己的可执行 IR。

[C1850–C1882](../../compiler/fixtures/variants/flow.json) 固定 33 场景：普通 union 参数 / 返回、局部票据搬移与逐能力核销、缺席 / 条件槽位、嵌套 / 部分旧负载覆盖、循环新签发、刚性身份反例、公开线性签名边界及未绑定宿主。独立消费者直接从 Checked 查询顶层与嵌套成员路径 / 状态，实际 VM 与隔离空 PATH 本机分别对照先验；33 份 Stage 0 check 的退出码单独核对。

```powershell
python compiler/verify_variant_flow.py --cappu <stage0-cappu.exe>
python -m unittest compiler.tests.test_variant_flow
```

[专项](../../compiler/verify_variant_flow.py)也由原能力流 accept 调用，因此现有统一 Full 的资源门槛会覆盖。报告只在此范围设置 `checked_union_flow_verified=true`，保留 `public_linear_union_routes_verified=false`、`cleanup_verified=false` 与 `user_union_codegen_verified=false`。普通 Checked 查询通过不等于资源布局、清理计划或用户程序执行通过。

## 新建线性 union 的条件输出

潜在输出叶的真实字段路径经过至少一个多成员 union 时，`conditional_output(leaf)` 为 true；单成员 union 不引入条件性，嵌套路径逐层判断。调用产生的这种新来源只记为可能存在，不能直接当成已初始化的票据，也不能因被调函数私有实现总是返回 empty 而免除调用方的潜在义务。整值转发保留条件义务，普通票据参数仍要求确定存在，成员读取还须通过同源 Moves 证明。

返回点允许条件输出叶缺席或条件存在，但其中任何入口来源仍须遵循原身份和消费许可；不能以新建输出之名转交已声明消费的原票。无条件输出仍要求确定存在。普通原身份输出与新建 union 并存时，须用显式拥有摘要路由普通字段；隐式推断与显式路由均不穿过 union。输出枚举不改变既有 Leaf / Function 记录或 arena 的含义。

[C1900–C1931](../../compiler/fixtures/variants/outputs.json) 登记 C1900–C1949，固定 32 场景，覆盖单 / 多成员、嵌套、分支 / 循环、整值转发、混合原身份路由、逐能力消费、丢弃 / 覆盖、错误成员读取及伪造宿主签发绑定。独立 Checked 消费者查询每函数的输入 / 潜在输出 / 条件输出数、选中叶真实路径深度和条件性。观察与源码预期独立于本轮检查器输出；Stage 0 的外部线性 union 签名 E0002 与 F0 对伪造签发绑定的拒绝分别记录。

```powershell
python compiler/verify_variant_outputs.py --cappu <stage0-cappu.exe>
python -m unittest compiler.tests.test_variant_outputs
```

[专项](../../compiler/verify_variant_outputs.py)同样接入原能力流门槛。`conditional_union_outputs_verified` 只记录上述静态范围，公开原身份变体归宿、清理和用户代码生成仍分别未验证。

本单元首次 Stage 0 源码预检为 31/32：C1924 的外部线性 union 签名同样报告 E0002，修正其先验退出码并保留与 F0 绑定裁决的区别，源码未改；C1921 另在正式验收前加强为双输入反例，使普通原身份路由正确、仅条件输出试图藏入已承诺消费的入口票据。第二轮 32/32。首次 F0 专项在 C1927 停止：拒绝阶段 / code 正确，先验误将位置放在 return；按既有先读取操作数再检查返回的规则，改为已移空的 u 读取位置。没有改成接受或宽松位置比较，失败报告保留。

## 有限标签不变量与公开匹配表的语法

[生产解析器](../../compiler/src/parser.cappu)在 class 中保留 `invariant(predicate)` 与 `pub match { Name: field }`。Invariant 记录类归属、原关键字与完整表达式根；MatchTable 记录类、pub / match 原 token 和独立表项 Range，MatchEntry 保留公开名及负载字段的两个源 token。声明顺序、重复不变量 / 表 / 名字 / 负载及缺漏 / 未知映射均不在解析阶段擦除或自动补齐；无有效有限关系的输入仍需后续拒绝。表达式使用原扁平 arena，不递归分配树，也不执行条件中的调用。

打印器仅在有这些元数据时使用版本 5：保留原九个资源格式元素及五个拥有摘要 arena，再追加 invariant / match table / entry 三个 arena。没有新语法的源码保持原 1–4 格式。独立树读取器只在显式传入额外根时认领不变量表达式；默认仍拒绝未引用表达式，重复使用同一根继续失败。新观察器同时核对结构树和条件各叶 / 运算符 / 调用 token 的精确 UTF-8 字节范围，不能用别处同名 self 替换来源。

普通 types 入口保留 resource_start 的 phase1/code10。Signatures 现按下一节检查有限声明关系；合法声明产生只读签名见证，绑定与普通函数体类型不充当构造证明。下游 Moves 验证字面量构造与实际成员；受保护字段的原地写入仍在存储准备层关闭，当前标签分支精化由共享路径引擎继续检查。非法关系 / 公开表分别报告 phase2/code11 或 code12，未支持谓词形状仍 code10。AST 不充当类型或 active-member 见证，旧双 C11 驱动保持精确失败且没有用户 C 输出。条件 Copy、函数体 match、公开 case 承诺与逻辑 Option 的类型应用仍需后续单元，不能把类声明解析完成写成 Option 或匹配语义已完成。

[C1950–C1980](../../compiler/fixtures/variants/tagged-parser.json) 登记 C1950–C1999：20 份 AST、11 个精确语法拒绝，覆盖声明前后顺序、可选逗号、完整成员头消歧（`invariant` 仅在后接 `(` 时为不变量，`invariant:` 是普通字段名）、Some / None 公开名、两个类归属、重复 / 缺漏 / 未知映射、未支持谓词、拥有摘要共存及 UTF-8 / CRLF。每项固定结构 / 源 token 或诊断位置，单独核对 Stage 0 源码裁决；19 项 AST 均在 VM / 隔离本机检查普通、Signatures 与 Checked 三层边界及两个后端无 C 输出。另固定三份旧格式探针，实际核对原标量、前缀 / 调用与控制流的完整 AST，保持版本 1 / 2；原资源与拥有摘要专项分别继续核对 3 / 4。

```powershell
python compiler/verify_tagged_parser.py --cappu <stage0-cappu.exe>
python -m unittest compiler.tests.test_tagged_parser
```

[专项](../../compiler/verify_tagged_parser.py)由原 resource parser accept 调用，因此接入现有 Full 资源门槛。语法子报告只设置 `tagged_syntax_verified`，保留 `finite_tag_proofs_verified=false`、`public_match_semantics_verified=false` 和 `user_codegen_verified=false`；有限声明表由下面独立专项验证，函数体成员证明仍未完成。

首次 Stage 0 预检为 27/30：一般谓词 true / side() 实际为 E0002，透明 struct 中 invariant(...) 为 E0001。仅修正三个参考退出码分类，未修改源码或 F0 的解析预期。首轮实际 F0 专项 `a4c-tagged-parser-first` 的 30 场景、源 token 控制与语义边界均通过，后续在注册入口和最终快照重跑；该结果依然只证明语法和关闭边界。

## 有限标签声明的签名见证

[Signatures](../../compiler/src/resource_types.cappu)在解析及签名类型名检查后，迭代收集有限谓词的各个析取分支。每支是同一对象的直接 tag 等式与 active(self.payload.member) 合取，所有分支使用相同 tag / payload 字段。两个字段须为受保护的直接类字段，tag 为当前支持的整数类型，payload 为直接 union。标签值与成员须各自唯一且完整覆盖；公开表须为每个成员提供唯一公开名。重复不变量或未支持形状仍明确为范围边界，不执行谓词中的普通调用。

当前 64 位目标支持 i32 / u8 / u32 / usize 的数学标签值，累积数字前先检查上界；i32 最小负数合法，负零规范成零后参与重复检查。其他目标、后缀字面量、泛型和 pub read 仍按各自入口的既有范围推进，不能将 F0 的未接通部分改写为语言禁止。普通公开或默认可写字段不能建立受保护的不变量。

同源 Signatures 私有保存 `Tagged` 与 `TagCase`，通过 `tagged_count/tagged` 和 `tag_case_count/tag_case` 只读观察。Tagged 的 declaration / tag / payload / union_declaration 都是本 owner 的 AST 声明 / 真实字段 ID，未冒充规范化存储类型 ID。cases 按谓词源码顺序排列，公开名按成员附着，独立于公开表行序；TagCase 的 value 保存绝对值，negative 保存负号，at 指向原数字词素。name 为公开名的原 token 或 None。完整成员类型及能力仍从同一签名字段 / TypeUse / Capability 表读取。

这只验证声明关系，不验证任何构造对象已满足它。绑定层消费划分后的运行时表，完整模型另行转换规范化身份；构造与受保护字段写入分别由后续工厂检查。Signatures 的普通入口仍关闭未接通的拥有摘要，Contracts 专用入口保留原行为；带空拥有摘要的 C1968 因此在两个入口有不同、明确的阶段预期。字面量构造与当前标签精化的实施边界见下节；公开匹配和清理继续逐项接通。

[C2000–C2049](../../compiler/fixtures/variants/tagged-declarations.json) 登记 C2000–C2099：50 场景与独立 70 成员探针。覆盖数值域 / 正负零、定义 / 真实字段身份、两个类、公共名称位置、线性载荷完整能力、无匹配表、声明顺序、重复 / 缺漏 / 未知映射、未支持形状及 UTF-8 / CRLF。C2038 的错误构造在 Stage 0 及最终 Checked 均拒绝，声明查询仍成功，明确区分声明见证与整程序接受。所有源码的 Stage 0 先验预检首轮 51/51，预期未从 F0 输出倒填。

```powershell
python compiler/verify_tagged_declarations.py --cappu <stage0-cappu.exe>
python -m unittest compiler.tests.test_tagged_declarations
```

[专项](../../compiler/verify_tagged_declarations.py)实际构建独立签名表消费者，分别执行 VM 与隔离空 PATH 本机，逐表比较原 ID / 数学值 / Source token / 完整成员类型及能力，并检查普通 / Signatures / Checked 阶段及记录不能伪造 owner。它由原 signatures accept 接入统一资源门槛，报告 `finite_tag_declarations_verified=true`；构造、分支成员精化、公开匹配、清理和用户代码生成标记分别为 false。

## 声明谓词与运行时表达式的划分

Signatures 在有限声明验证成功后，从原 invariant 根迭代标记幽灵表达式，构建独立的运行时表达式表。`expression_count` / `expression_at` 的 ID 属于该签名的运行时表；`expression_source` 保留对应原 AST 表达式 ID，`syntax_expression_count` 保留原总数。原 token、origin 和 Source 字节位置不变。没有不变量时，表达式与链接编号保持原值。

调用参数与代码块共用的 links 表先按用途分类：删除幽灵调用参数，只重映射运行时参数中的表达式 ID，代码块内的语句 ID 保持不变，Range 起点同步调整。语句的表达式根、kind9 的赋值目标以及记录初始化值同样重映射；kind3 的 item 仍是代码块 ID，if / while 分支仍是代码块 ID。声明、字段、函数、语句、代码块和初始化项各自的身份不变，既有签名类型与公开成员表不进入运行时值表。有限关系不支持记录构造谓词；将来扩展该规则时须一并处理幽灵初始化项，不能静默擦除。

这项划分准备构造检查所需的输入，Signatures 不证明函数体。绑定层现处理普通函数体名字，最终 Checked 另检查构造；缺失运行时名字与错误构造分别保留各自的阶段诊断。运行时的普通 `active(...)` 调用、未绑定名字和错误构造保留在值表中，不能因出现同名字或同词素而被删除。非法或不支持的声明关系在划分前按既有诊断拒绝。

[C2100–C2119](../../compiler/fixtures/variants/tagged-runtime.json) 登记 C2100–C2199，另有 70 个谓词调用的探针。固定观察覆盖声明前后及函数之间的谓词、多个类、无函数 / 空函数、嵌套调用、聚合初始化、投影、块语句、位置赋值、if / while、负数和分组 origin、同名运行时调用、错误函数体，以及 UTF-8 / CRLF。原始表达式 ID、全部运行时节点与源码 token、语句 / 块 / 参数链接及初始化值分别有独立预期，不从 F0 查询结果生成。

```powershell
python compiler/verify_tagged_runtime.py --cappu <stage0-cappu.exe>
python -m unittest compiler.tests.test_tagged_runtime
```

[专项](../../compiler/verify_tagged_runtime.py)实际构建运行时表与最终 Checked 边界的消费者，执行 VM 和隔离空 PATH 本机，并检查有效行、未使用填充、标量突变及严格协议。由原 signatures accept 调用，沿用现有 Full 资源门槛，不扩大核心范围。该专项只记录 `runtime_partition_verified`，构造由下面独立专项验证；成员精化、公开匹配、清理和用户生成仍分别待接通。

## 字面量构造与已关闭对象的写入

沿用 [D031](../design-discussions.md#d031)，完整模型在 Bound 之后提供独立的 `Tagged` / `TagCase` 类型：type_id / payload_type 指向规范化类型，tag / payload / member 指向规范化真实字段，cases 保留专用标签表范围。Signatures 中的同名记录仍使用 AST 声明 / 字段 ID，两种身份不混用。透明 union 别名的成员转到代表类型的真实字段，名义类各自保留关系，公开名及数字 token 仍来自原 Source。BodyTypes 与 Prepared 只读转发这些记录，本身不证明任何构造有效。

共享路径状态引擎在构造表达式的各初始化项求值后，先恢复缓存的真实载荷成员及完整初始化状态，再核对字面量标签与该成员的关系。支持已检查类型的正整数、直接负整数字面量及负零规范化，覆盖当前 64 位目标的 i32 / u8 / u32 / usize。标签不是直接字面量时保留 phase8/code10；标签未定义、选择错误或载荷成员无法唯一证明时为 phase8/code12。部分移动 / 未初始化仍按既有 phase8/code1 拒绝，不由标签值补齐初始化。

载荷可以来自具有确定成员的局部值及同成员分支汇合。独立检查的裸 union 参数 / 调用结果保留未知候选，不能读取被调用者本体来替代证明。已关闭的带标签对象可以整值传参、返回、搬移或替换；对象内部成员不因整值调用自动获得确定选择。C2238 现可通过当前标签的直接 if 精化；分支、短路和循环的范围见下节。

存储准备层按赋值的完整真实路径检查每个祖先类型：路径穿过任一带标签类的 tag / payload 时，原地写入继续为 phase6/code10，等待打开与重封闭实现。整值替换该对象，或普通外层结构的该对象子字段，可以接受；无关额外字段及其后代可写。构造时的初始化与受保护字段赋值分开。该检查不替代覆写旧值时的线性义务，也不将外部符号赋予测试宿主 Grant。

[C2200–C2239](../../compiler/fixtures/variants/tagged-constructors.json) 登记 C2200–C2299，另有第 70 成员构造探针。固定预期覆盖上述正反例、初始化项顺序、负数 / 最大整数、透明 union 别名的规范化字段、两个名义类的不同关系、类字段顺序、嵌套构造、部分移动，以及正确标签仍须核销资源 / 处置旧值的场景。构造 Moves 与最终 Checked 分别观察，不能把前者当作能力守恒的证据。

```powershell
python compiler/verify_tagged_constructors.py --cappu <stage0-cappu.exe>
python -m unittest compiler.tests.test_tagged_constructors
```

[专项](../../compiler/verify_tagged_constructors.py)实际构建 Prepared 元数据、Moves 与 Checked 的同源消费者，分别运行 VM 和隔离空 PATH 本机。输入首字节只选择本夹具明确的单文件 issue / clear Grant，源码另存并独立核对 Stage 0 退出码。元数据核对两个类、前四项及最后一项和总计数，宽表全部声明关系仍由原声明专项核对。观察包括有效行 / 填充的标量突变、严格结果协议及只读记录不能伪造 owner 的真实 check / build 控制。该专项由原 resource flow accept 接入现有 Full 资源门槛，不扩大核心范围。

旧 C1950 / C2000 / C2100 源码及主要 AST / 签名 / 运行时表预期保持，仅更新最终工厂的阶段观察：合法空函数体可以通过，错误构造到达 phase8/code12，未绑定运行时名字仍在绑定层拒绝。C1968 普通 Signatures 入口继续拒绝未接通的拥有摘要，Contracts 专用入口与最终 Checked 保留独立裁决。语法、签名与运行时划分子报告仍只宣称各自范围，不因总体前端扩展而冒充完整构造或匹配验收。

## 当前标签的分支、短路与循环

依 [§2.6](../language-design.md#26-标准库变体与首版显式表示) 与 [D031](../design-discussions.md#d031)，只有关闭且完全初始化的对象，才能用其当前标签建立新的成员证明。共享路径引擎识别该对象直接 tag 的等式 / 不等式与整数字面量，包括对称比较、直接负数、负零及当前支持的最大整数。依据真实存储路径与名义类型找到同一对象的 payload，只保留符合分支的现有候选，不读取其他对象、旧标签标量或旧布尔副本来替代证明。

涉及这些比较的布尔表达式一次计算正常为真 / 为假的两份状态。`&&` 的右侧在左侧为真时检查，`||` 在左侧为假时检查，`!` 交换结果。各结果保留实际求值引起的移动与未执行路径，再分别汇合；不是求值后才给整个对象附加一个成员标签。直接 if 的两臂和提前返回沿各自结果进入，正常汇合合并候选。普通、不涉及标签证明的条件仍走既有路径。

while 头按既有单调汇合迭代；真结果进入循环体，假结果用于正常退出，不能用未收窄的头状态代替退出证明。整值替换清除旧成员事实，新对象须独立闭合。没有可达假结果且回边稳定的循环没有正常退出。移动后的或部分初始化的对象不会因为旧 tag 仍可读，就重新生成初始化事实；这种对象的空候选也不能被当作分支不可达的证据。只有完整关系下排空候选才说明该结果不可达。

内部快照省去别名表达式恒为空的成员 / 选择行：参数、局部值和投影的逻辑结果只写已有缓存，不在这些逻辑根建立存储。实际拥有存储根仍完整保存；发布的状态表、Root / Union / Path 身份及空行保持原形状。`owns_value` 与建立新存储的条件共用定义，避免快照策略与求值规则漂移。该优化由宽组合探针和原逐路径移动 / 资源流回归核对。

[C2300–C2347](../../compiler/fixtures/variants/tagged-refinements.json) 登记 C2300–C2399，另有 70 成员单次精化与 69 次逻辑比较排除前 69 成员的组合探针。固定预期分别观察成员候选、完整 / 部分初始化、存在性、选择状态和可达性，覆盖上述正反例、不同根 / 名义类 / 嵌套子对象、提前返回、正常汇合、RHS 移出、替换失效及 UTF-8 / CRLF。70 成员探针逐位观察首 / 末成员及总数，不使用截断的机器字掩码。所有场景保留原一亿执行预算。

```powershell
python compiler/verify_tagged_refinements.py --cappu <stage0-cappu.exe>
python -m unittest compiler.tests.test_tagged_refinements
```

[专项](../../compiler/verify_tagged_refinements.py)构建真实状态与最终 Checked 消费者，执行 VM 和隔离空 PATH 本机，独立核对 Source 身份、状态查询、最终诊断、标量突变、严格协议及 owner 拒绝。Stage 0 已按同一规则支持无副作用的组合条件、`while` 头精化，以及完整对象排空候选时的结果不可达（R3-F7），相应参考裁决改为接受。仍逐项记录两类差距，不能将其拒绝写成语言禁止：条件右侧读取由左侧刚建立证明的载荷（C2324 / C2325），以及含调用的组合条件（C2336）。C2319 按规范的完整对象前提拒绝：无关字段移出后也不能凭 tag 新建证明。

该专项由原 resource flow accept 注册，不扩大核心范围。C2345 在 `2e9120f` 的 Moves 已能证明实际读取与移动，当时最终 Checked 仍报 phase9/code2；下节接通能力条件边后，该固定源码的 Checked 改为接受，Stage 0 仍以 E3002 保守拒绝。公开原身份变体归宿、Option / 匹配、清理与用户代码生成继续分别完成。

## 标签分支中的逐能力检查

[成员状态分析](../../compiler/src/resource_path_state.cappu)为每个布尔结果记录同一表达式全部求值的可达性，并为直接当前标签比较保存对应物理 union 的候选集合。循环重复求值取并集；任一次在对象不完整或关系未闭合时求值，就撤销该比较的成员筛选资格。空候选仅在原有完整关系证明下才能排除结果。动态成员向量保留完整宽度。

这些证据缓存于私有的 [Contracts](../../compiler/src/resource_contracts.cappu) 内，只能由其自身 Prepared 计算。成功与失败都缓存；能力检查只读取成功证据，Moves 最后取走同一份结果并封装源码 owner，避免重算整个分析。没有接受外部 Data 的构造 / 安装入口。公开只读 Edge 记录本身不授予 Checked / Moves 身份，失败状态不能充当证明。缓存计算提前，但原有能力错误优先于移动错误的裁决顺序保留。

[能力流](../../compiler/src/resource_flow.cappu)沿真 / 假结果保存和汇合实际逐槽义务及原身份集合，支持 if、while、`&&`、`||`、`!` 与被丢弃的布尔结果。短路右侧只计算一次，条件临时值逐结果核对。已证明不可能的结果不进入该分支；成员筛选仅影响同一物理根及真实子路径下的对应 union 成员，不能清掉兄弟对象的义务。读取选中成员时，同一 owner 的成功移动检查证明该实际读取完整；能力流保留已有身份位，只把有身份的条件存在性提升为确定存在，不生成缺失票据。未核销、重取、覆盖、原身份消费权限和刚性身份汇合检查继续执行。

[C2400–C2433](../../compiler/fixtures/variants/tagged-capabilities.json)登记 C2400–C2499，另有 70 成员资源探针。独立预期覆盖已知 / 未知返回成员、相等 / 不等 / 对称 / 否定、提前退出、短路移出 / 跳过、循环假出口 / 返回 / 无限循环 / 替换汇合、旧标签、不同根、部分对象及嵌套兄弟资源。只读观察直接查询原比较运算符 token 的 Source 字节位置，核对真 / 假可达性、证明资格、首 / 末成员与候选数量，不用机器字截断成员表。UTF-8 / CRLF 源码保留原字节。Stage 0 的接受及 E3002 / E3013 保守拒绝逐项记录；F0 的能力首诊断与最终接受由固定预期单独判定。

```powershell
python compiler/verify_tagged_capabilities.py --cappu <stage0-cappu.exe>
python -m unittest compiler.tests.test_tagged_capabilities
```

[专项](../../compiler/verify_tagged_capabilities.py)通过既有 resource flow accept 注册，不新增核心或独立 Full gate。它实际编译 Cappu 检查消费者，在 VM 与隔离空 PATH 的本机核对同一源码、输入、精确诊断和只读观察，并检查标量突变、协议类型以及私有缓存访问 / 外来 Data 不能成为 Contracts。这是静态组件的原生验收；公开原身份变体归宿、Option / 匹配、用户变体清理与 C11 生成仍待实现，不能从检查消费者运行推出用户程序已支持。

## 原身份到互斥变体输出的归宿

沿用规范 [有限标签路径](../language-design.md#拥有聚合的公开归宿摘要)与 [D033](../design-discussions.md#d033)。显式 `ensures ownership` 可为一个普通输入资源叶列出多个返回叶，每对路径须在同一个已验证有限标签 union 的不同成员处首次分歧。共存字段、重复路径或不同输入占用同一返回叶在签名处拒绝；每条路由的名义基底与剩余能力都独立匹配。单个条件选择可位于普通包装字段下，路径不通过第二个标签选择。裸 union 仍报告原范围边界；条件输入由下节接通，不从函数体推断隐式条件路由。

[Contracts](../../compiler/src/resource_contracts.cappu)保存完整的只读 Route 表，记录所属函数、输入 / 返回 Leaf ID 与子句的 Source 起始 token。原 `Leaf.destination` 仅保留单归宿观察：无归宿或多归宿均为 None。消费者必须枚举 `route_count/route_info`，不能从 None 推出资源已消费或没有公开归宿。普通单归宿及其已有观察不变；Moves / Checked 原 owner 转发同一表，普通 Copy 路由记录不能构造检查后 owner。消费约定见 [Checked 接口](resource-checked-interface.md)。

定义处逐实际正常返回检查：当前存在的路由载荷必须携带指定原身份及全部剩余能力，不存在的成员不要求交付，但入口资源仍须有实际归宿或合法核销。返回一个空成员不能抹去入口义务。核销旧值再签发、交换同类型输入，以及仅用相等能力数量都不能履约。调用处把同一输入的候选原身份分别放入互斥返回位置，随后移走实参；这些位置是条件候选，不表示复制出多个同时存在的值，也不新增签发来源。

分支 / 回边允许同一刚性身份在同一物理对象的互斥成员间汇合，普通字段换位和不同根继续拒绝。汇合后仍核对每个返回路径应承接的具体输入，因此互斥分支中的同型输入互换也不能通过。标签证据汇总循环全部求值，能力流同时保留当前迭代的存在性：只有每个候选成员均含固定、必有的线性叶，且当前确有其他成员资源时，才能排除当前没有资源的那一分支。任何空成员或可选内叶均禁用该推理，不以“没看见票据”泛化为不可达。

[C2500–C2543](../../compiler/fixtures/variants/original-routes.json)登记 C2500–C2599，另有70归宿探针。固定预期覆盖完整表 / 单归宿观察、调用后恢复原身份、部分能力核销、分支与循环切换、嵌套包装与透明 union 别名、单成员有限标签，以及重复 / 共存 / 冲突路径、缺失摘要、能力或名义类型不符、空输出、伪造新原值和同型输入互换。两层标签和条件输入单列范围边界，Stage 0 的接受、拒绝或 E0002 分类分别记录，不据其保守结果改写语言规则。Source 与 UTF-8 / CRLF 保留；70条路由和末成员查询不截断为机器字位图。

```powershell
python compiler/verify_variant_routes.py --cappu <stage0-cappu.exe>
python -m unittest compiler.tests.test_variant_routes
```

[专项](../../compiler/verify_variant_routes.py)复用真实 Checked 查询消费者，实际编译并执行 VM / 隔离空 PATH 本机，核对精确诊断、完整归宿表、逐字段标量突变、严格协议及两组 owner 拒绝。该专项由既有 resource flow accept 注册；不新增核心或独立 Full gate。公开表是清理端所需的静态信息，条件输入由下节接通；该专项本身不覆盖条件缺席的新建普通输出、双端标签及用户执行；前两项当前静态范围见下文，用户清理与资源 C11 执行仍分别验收。

## 条件输入的独立身份、归宿与核销

沿用 [D033](../design-discussions.md#d033) 与规范的有限标签归宿。输入路径可穿过定义处已验证的有限标签类，选择其真实 union 成员及后续固定字段；裸 union 和第二个条件选择仍明确不支持。相同输入对象的互斥成员可路由到同一普通返回叶；不同参数、同一参数内不同子对象或同一成员中的共存字段不能借此争用返回叶。每条来源的名义类型与剩余能力仍独立匹配。一个普通返回叶须覆盖所选输入 union 的全部成员，否则当前报告范围不支持；可选输入 / 新建返回来源的组合模型继续待做，不把这个限制写成语言禁止。

[Contracts](../../compiler/src/resource_contracts.cappu)为每个入口叶保存私有条件描述，以参数、规范化 union、完整前缀和成员位置区分互斥关系。`conditional_input` 只将多成员选择下的入口叶标为条件存在，单成员仍为无条件。`exclusive_inputs` 检查同一实际入口对象的不同成员；类型或能力相同不能代替路径关系。完整 Route 表允许多个互斥来源指向普通输出，旧 `Leaf.destination` 的单归宿观察含义不变。

[能力流](../../compiler/src/resource_flow.cappu)仍为每个入口叶分配不同的刚性 Origin；不是把所有同型候选压成同一编号。调用时保存各来源的候选身份，实际不存在的成员不转交也不核销；覆盖完整的互斥来源可以汇入确定存在的普通输出，但其原身份候选继续保留。定义处逐出口检查返回候选只属于该叶声明的来源，同时检查其他义务；同一成员内两个资源互换、返回新签发值或漏掉存在的成员均拒绝。部分能力核销也逐原身份检查，不能拿另一成员的许可核销当前成员。

入口条件存在性和当前位置已移动是不同事实。私有账本为每个刚性入口身份另记“已证为空”：只有成功路径见证上的当前标签排除其最后一个候选位置时才能建立；普通移动、覆盖或核销后的空槽不能建立它。快照连同该事实一起保存，正常汇合只保留所有前驱都成立的空事实。这样短路条件的未选中结果与已转交 / 已核销结果可以正确汇合，同时不遗失尚可能存在的入口义务。存在的条件输入可显式 `consume`，空成员则没有该义务；带空成员的调用者也实际经过相同检查。

条件入口的能力读取依赖成功的同 owner 路径见证。如果整份路径检查失败，先验证宿主 Grant，再返回原路径诊断；不因缺少见证在前面合法的函数中虚构“资源不存在”。普通入口程序保留原能力诊断优先顺序。失败路径不会建立 Checked。普通类型与签名阶段仍先于这两层，外部符号本身仍不授予授权。

[C2600–C2645](../../compiler/fixtures/variants/conditional-inputs.json)登记 C2600–C2699，另有70个独立入口身份探针。观察包括输入 / 条件入口 / 独立 Origin 数、能力核销项、同一对象互斥关系和完整 Route 的 Source 字节位置；UTF-8 / CRLF 的位置直接按原字节核对。宽探针声明70条归宿并实际检查第69成员读取及其已知成员调用者；其他成员路径不正常返回，不能把它当作70个正常返回分支的执行验收。其预算在第一次F0检查前固定为一亿，普通场景仍为五千万。

固定预期覆盖原身份往返、未知入口转发、部分核销、空 / 非空成员消费、短路合流、循环正常出口、整值局部转移、同型共存字段与不同子对象、名义类型错误、新值替代、已移动值再用、旧标签、错误对象标签及缺少Grant。Stage 0 对未知身份合流、条件核销等仍有 E0002 或保守拒绝，逐项记录，不把它们改写为规范禁止。旧C2522的原Source保留，双端标签单元现已开放其显式归宿；历史7/10报告保留原快照范围。

```powershell
python compiler/verify_variant_inputs.py --cappu <stage0-cappu.exe>
python -m unittest compiler.tests.test_variant_inputs
```

[专项](../../compiler/verify_variant_inputs.py)实际编译并执行Cappu静态查询消费者，VM / 隔离空PATH本机核对精确结果，使用逐字段突变、严格协议和两组owner拒绝控制，并接入已有resource flow accept，不新增核心或独立Full门槛。条件输入、资源守恒的静态组件验收与用户变体的清理 / C11生成分别报告。泛型库Option及用户执行仍待做；普通输出的条件缺席新建、具名按值匹配和双端标签归宿的当前静态范围见对应各节。

## 当前标签分支单元验收证据

报告对应父提交 `74c1d6d` 加本单元快照。六核心、原注册 signatures accept 及原逐路径 moves accept 均通过；后者包含原 30 场景和 union 状态 36 场景 / 4 探针，核对快照内部稀疏保存后原公开状态、成员表和来源仍一致。注册 resource flow accept 包含旧能力 / 移动、检查后接口、局部 union、新建条件输出及构造专项，连同本单元全部通过。旧构造 C2238 仅更新名字 / 状态分类及 Moves / Checked 为接受，源码和规范化元数据逐项未变。

新增 48 场景 / 2 宽探针的 VM 与隔离空 PATH 本机观察一致，2430 次状态标量突变、150 次最终诊断突变、200 项严格协议控制及 1 组真实 check / build owner 拒绝通过。50 份源码的 SHA 与 Stage 0 预检 `a4c-tagged-refinements-reference-frozen` 一致，参考接受 / 拒绝与 F0 独立预期分别保留。新增五项快速控制并入核心 compiler-tests。

原型曾容许额外字段移出后再根据 tag 新建证明；核对 §2.6 的“完全初始化”前提后，C2319 改为拒绝并同步收紧拥有对象检查，源码未改。长组合探针在初始一亿预算及额外的五亿诊断试跑中均耗尽 fuel，失败记录保留。定位到快照复制别名结果恒为空的行后，改为只保存实际动态行；最终两个宽探针及其最终 Checked 消费均在原一亿预算通过，没有扩大最终验收预算或截断成员集合。

四份报告具有相同 518 项输入，合计 1377 条命令和 983 项产物哈希。输入、日志 / 预期退出码、源码 / 输入 / C / 二进制 / 输出 JSON 哈希逐项核对通过，之后仅追加本文证据。Stage 0 沿用 SHA `14e400991d0b511acab8e087d30e9c6f3afa1d2a49556526ba85584092bb386b`，本单元未修改或重建 Rust。

| 报告 | 命令 | SHA-256 |
| --- | ---: | --- |
| a4c-tagged-refinements-final-core | 10 | df210eee2ebf431e57fe82276ee0d60e608b10210bf7f676ef40063e2cb22461 |
| a4c-tagged-refinements-final-signatures | 446 | 9c2021ee17b1662eca241238019ef2a58dca6a6bfff46285e634f7d540882d4d |
| a4c-tagged-refinements-final-moves | 167 | 1d265671a6b3da3ac2846288dfd24b5939bba8455957b2db7336bb004f56cc57 |
| a4c-tagged-refinements-final-flow | 754 | cadfd1845afad1df21b6f78a6f65934053cf3ab0e7dbfdb61357f70bdbae8cb3 |

仍全部为 core / scoped，`complete_acceptance=false`。本单元设置普通当前标签精化与布尔结果状态的验证标记，能力流条件边、公开原身份归宿、Option / 匹配、清理和用户代码生成没有由此通过。当前头 Full 与实际非作者复审继续分别完成，A4c 保持进行中。

## 有限标签构造单元验收证据

报告对应父提交 `43217de` 加本单元快照。六核心通过；原 signatures accept 连同声明 50 场景 / 70 成员探针、运行时划分 20 场景 / 宽探针均通过。原 parser accept 连同资源 AST 22 场景、标签 AST 30 场景、3 个旧格式探针、15 个损坏控制、19 组阶段边界及旧后端拒绝通过。资源流的原 40 场景 / 6 探针 / 17 重叠、检查后接口 13 场景 / 78 查询、局部 union 33 场景及新建条件输出 32 场景回归通过。

新增构造 40 场景和第 70 成员探针在 VM / 隔离空 PATH 本机一致，2199 次标量突变、82 项严格协议控制及 2 组真实 check / build owner 拒绝通过。独立首轮 `a4c-tagged-constructors-first` 也通过全部构造观察；最终注册入口另在下面统一快照执行。首轮 Stage 0 预检误将未授予 Grant 的外部函数声明记为范围拒绝，实际 check 接受；仅更正参考退出码为 0，并记录 F0 单文件 Grant 的独立边界，源码未变。`a4c-tagged-constructors-reference-final` 41/41 预检通过，最终 41 份源码 SHA 与之逐项一致。

旧三个标签夹具的源码和主要 AST / 签名 / 运行时表预期逐项未变，普通及 Signatures 的已有诊断未改；声明表更新 20 组最终 Checked 边界，AST 表更新 9 组，运行时表增加明确的最终诊断。C1968 专用拥有入口、C2038 / C2119 错误构造和 C2113 缺失名字分别到达各自工厂，未用放宽预期掩盖消失的运行时表达式。

四份报告具有相同的 515 项输入，合计 1236 条命令和 712 项产物哈希。输入、日志 / 预期退出码、源码 / 传输输入 / C / 二进制 / 输出 JSON 哈希核对通过，之后仅追加本文证据。文档检查 1112 条本地链接通过。Stage 0 沿用 SHA `14e400991d0b511acab8e087d30e9c6f3afa1d2a49556526ba85584092bb386b`，本单元未修改或重建 Rust。

| 报告 | 命令 | SHA-256 |
| --- | ---: | --- |
| a4c-tagged-constructors-final-core | 10 | 8e44f04902ba8bd4332ce8596f20c107ca794e33f5ff226eb8cbdfde893e9f13 |
| a4c-tagged-constructors-final-signatures | 446 | 093cb06b327f2bc4470dc244eae8b1af64b47f6c28ce53a24b0e4787ca18d37f |
| a4c-tagged-constructors-final-parser | 281 | 381b563e65f7e699e6e77e82869961416aabd1d69f1606eacddfa5405969482b |
| a4c-tagged-constructors-final-flow | 499 | 2c32d4948545bdfaf627dfa6b224535c5720abf10030c574874312997ec6ff15 |

仍全部为 core / scoped，`complete_acceptance=false`。本单元验证当前字面量构造与关闭受保护原地写入；分支标签精化、公开原身份归宿、Option / 匹配、清理执行及用户变体代码生成继续待接通。当前头 Full 和实际非作者复审分别待完成，A4c 保持进行中。

## 运行时表达式划分单元验收证据

报告对应父提交 `e833dbf` 加本单元快照。六核心通过；注册 signatures accept 通过旧 31 场景、70 能力观察与有限声明 50 场景 / 70 成员探针，再通过本单元 20 场景及 70 个谓词调用探针。新增消费者在 VM 与隔离空 PATH 本机观察一致，1995 次标量突变、42 项协议控制及 21 组最终 Checked 边界通过。独立专项复跑也通过同一观察。原资源流、检查后接口、局部 union 及新建条件输出回归通过，未用签名观察替代其拥有与初始化检查。

首次预检把用户定义的普通 active 函数误记为拒绝，按已有支持更正为接受。首轮专项暴露两处新观察预期的位置错误：普通块语句沿用原解析器的右花括号位置，宽探针的数字词素应来自函数体，不能来自同字节的成员名。根据已有解析规则与固定源码修正这两项并增加控制测试，生产划分代码未因此改动。所有首轮失败报告保留，21 份源码在此过程中未变；最终源码 SHA 与 21/21 Stage 0 预检 `a4c-tagged-runtime-reference-frozen` 一致，旧标签声明及 AST 场景文件逐字节未变。

下面四份报告具有相同的 512 项输入，合计 938 条命令及 530 项产物哈希。输入、命令日志 / 预期退出码、源码 / C / 二进制 / 输出 JSON 哈希逐项核对通过；之后仅更新本文状态与证据。文档检查 1109 条本地链接通过。沿用 Stage 0 可执行文件 SHA `14e400991d0b511acab8e087d30e9c6f3afa1d2a49556526ba85584092bb386b`，本单元未修改 Rust 或重新构建 Stage 0。

| 报告 | 命令 | SHA-256 |
| --- | ---: | --- |
| a4c-tagged-runtime-final-core | 10 | 01a7952766639dffbfd352512e9a65b94a1a7972967542cec488e0cce2703838 |
| a4c-tagged-runtime-final-signatures | 446 | 67ee7a6fd4a0c442c0082ab67cb37438a34ecbe8cea2de8eb1d1a827d2909ba3 |
| a4c-tagged-runtime-final-flow | 371 | b5fe0ba26e5212f024c5636978cf45922547bf77786fbd305f31629c9687a5b4 |
| a4c-tagged-runtime-second | 111 | 4a7b538be6cd90d525c5b464c3ba2375ca651341112c15ae0b10633d9e6f90f0 |

仍全部为 core / scoped，`complete_acceptance=false`。本单元仅设置 `runtime_partition_verified=true`；有限类的构造、成员分支精化、公开匹配、清理及用户生成没有由此通过。当前头 Full 与实际非作者复审分别待完成，A4c 保持进行中。

## 冻结单元验收证据

`a4c-frozen-reference-final` 的 53 项全部通过：23 正常返回、25 静态拒绝、1 E4010、4 E0002。24 个接受 / Trap 程序实际由 Stage 0 生成 C、GCC 编译，再复制到含空格的隔离目录、清空 PATH 运行；16 项标准库场景使用真实项目依赖。报告记录 480 输入 / 134 命令，SHA-256 `6027e58223e11dbcba990e9229d8042659cd67781ac80a4ba6d714623f5ddfd7`；全部输入、日志 / 预期退出码，以及 117 项原源码 / 项目清单 / C / 二进制哈希核对通过。

`a4c-frozen-core` 六项核心通过（480 输入 / 10 命令），报告 SHA `1190441eb6ef0cfd42ebc4b8007e261c064d25ea1523b65b9af0f0b6a7a05f2b`。五项快速 Python 控制另覆盖场景矩阵、严格整数 / 布尔区分、身份账本与参考入口不扩大证明范围。报告对应父提交 `635852c` 加本冻结工作区快照，之后仅追加本段；Stage 0 工具复用 A4b 基线上重建的可执行文件，本工作单元未修改或重建它。

两份报告均 `complete_acceptance=false`，参考子报告始终 `f0_variants_verified=false`。当前只是先验冻结与 Stage 0 参考验证，F0 变体静态检查、清理 / 活跃成员执行、Full 与非作者复审分别完成。

## union 解析单元验收证据

`a4c-union-parser-fixed-snapshot` 的 24 个 AST / 语法拒绝、15 组普通类型 / 资源签名 / Checked 关闭边界、两种 C11 驱动无输出控制及 9 个坏表控制通过。实际构建 Cappu 解析器和三个消费查询 / 驱动，再分别执行 VM 与空 PATH 本机查询；本机产物是解析器及检查查询，不是通过 union 活跃成员检查的用户程序。

同一快照另重跑原聚合解析 35 场景、资源解析 22 场景、资源签名 31 场景（含宽能力控制）与能力流 40 主场景 / 6 探针 / 17 重叠记录及其原观察变异 / owner 控制，全部通过。C721 的整数后缀解析边界保持原分类。六项核心亦通过。各报告均有 483 份相同输入；合计 520 条命令日志及预期退出码、246 项源码 / AST 输出 / C / 二进制哈希复核一致。

| 报告 | 命令数 | SHA-256 |
| --- | --- | --- |
| `a4c-union-parser-final-core` | 10 | `e041db60ec915dcfa7ec60ff67fd4ce3c25ab7b90f931a7994754cf4ea2cd7ee` |
| `a4c-union-parser-fixed-snapshot` | 146 | `cb317f38e5d93283be79ed49d7fcba22da12c03ee07c0b2db02ebb770117c177` |
| `a4c-union-aggregate-regression` | 80 | `bc159ade78c9fdc762111af283c0f447e1289f45e27f00b0917e29a91508f12f` |
| `a4c-union-resource-parser-regression` | 67 | `3ed23228c3261930072fd874111d4ebaf735ede3eab7993318d9cbf70148c723` |
| `a4c-union-signature-regression` | 76 | `f109e7a7334aa0011b4772f72ef531d2fe53f166c570a78ff08078fa7c3fd218` |
| `a4c-union-flow-regression` | 141 | `70fa4563f44cc6ab5be53dde5d438ebf69a1e0336ed41e925d642d758da393cc` |

报告对应父提交 `f17511b` 加本生产 / 验收快照，之后仅补本文、索引和 workplan 状态。首轮 `a4c-union-parser-first` 在边界查询器的 i32 / usize 索引注解处失败，补显式 usize 后未改生产裁决。`a4c-union-parser-guards` 虽完成所有专项操作，但运行期间追加本文导致输入变化，最终状态为 incomplete / inputs_changed，未计入通过。固定全部输入后重新执行得到上表结果，未覆盖或删除失败记录。

该解析单元的 core / scoped 报告保持原快照；其中 stage 3 / code 72（资源语法为 74）是当时布局关闭边界。后续普通布局单元将拒绝移到 bind，最终当前头的精确诊断由更新后的专项另行记录，不改旧报告。Full、非作者复审及完整成员语义和执行仍待完成。

## union 类型与布局单元验收证据

`a4c-union-types-final` 的 C1650–C1683 共 34 项通过：22 个布局 / 身份正例与 12 个错误或范围边界，均实际比较 Cappu 类型器的 VM / 空 PATH 本机查询；22 个独立 C ABI 探针编译执行通过。33 个同目标 Stage 0 源码检查退出码符合各自预期；32 位目标边界只查询 F0 的显式不支持，不拿 64 位参考检查冒充同目标对照。11 个实际观察变异和五项快速 Python 控制通过。空 union、opaque class 和尾部溢出按各自范围 / 错误分类记录，未声称 F0 和 Stage 0 的拒绝分类完全一致。

同一固定输入快照的六项核心、24 项 union 解析 / 15 组消费关闭边界、原类型 39 项及其四个坏表控制均通过。原聚合 C11 专项实际运行 187 场景和 13 控制，其中 144 个用户程序由 Cappu 生成 C，经 GCC `-O2` 编译并隔离空 PATH 执行、与解释器对照；C571 的约 1 MiB 大聚合返回仍通过，生成 C SHA 为 `431bb5af2d897f34fb42653107929d30501730682e5f7dde5c9e7fda350dba6d`。这些是原 struct / class 后端回归，不是 union 用户代码生成证明。

五份报告各有 486 份相同输入；1309 条命令的日志 / 预期退出码及 762 项源码 / 观察 JSON / C / 二进制哈希已实际复核。原 53 项变体冻结记录未改。

| 报告 | 命令数 | SHA-256 |
| --- | --- | --- |
| `a4c-union-types-core` | 10 | `53e35ca0d9f178a8fb2bb4e5bd8088089cf4b3e5513aceb308e38231df1c9ff7` |
| `a4c-union-types-final` | 151 | `e559e52bfcb5e77da9a2345d3fac83689e6b2fc10a9913e70498d90f56dabeef` |
| `a4c-union-types-parser-guards` | 146 | `4547d2edb0e9e1b17e5d0fe9722bfc94ea0ea13619876f06f822bd3665d3b3ad` |
| `a4c-union-old-types-regression` | 124 | `775eee60633ae5fc841d5fbe1ce9f27387c6b38cadc78dc41da076e785b07178` |
| `a4c-union-old-c11-regression` | 878 | `073c95d1a1a9fc7388a2ebd3150c5de12dd0b243ec2291fa927ff823b771954e` |

报告对应父提交 `3be9ebd` 加本生产 / 验收快照，运行期间未改输入，结束并审计后仅补本文。所有报告 `complete_acceptance=false`，布局子报告明确 `active_member_semantics_verified=false` / `user_union_codegen_verified=false`。Full、真实非作者复审、成员状态与资源变体执行仍待完成。

## union 资源完整模型单元验收证据

`a4c-resource-union-model-first` 的 C1750–C1779 全部通过：16 个完整模型正例、14 个声明 / 构造错误或范围边界；每项实际比较 VM / 空 PATH 本机完整表，并查询 Signatures、BodyTypes、Contracts 和 Checked 四层边界。九个完整模型坏表控制、None 标签协议、30 个阶段协议控制、三组 owner check / build 和 100 层共享 DAG 均通过。13 项新旧快速 Python 控制另通过。先验未按本轮运行结果修改。

六核心与 `tools/quick_check.py --gate f0-resource-checks` 的实际注册入口通过：十个原资源专项共 299 主场景、82 重叠、14 探针及原变异 / owner 控制，另外包含原 Checked 消费者的 13 场景 / 78 观察、645 变异与 26 协议控制。更新后的 union 解析专项 24 场景 / 15 组消费边界和两种 C11 无输出检查通过。解析树和原 53 项变体冻结记录未改，仅更新资源阶段关闭预期。

四份报告各记录 493 输入；生产源码、夹具与验证器在四份快照间逐字节相同。新模型查询后补充了本文、资源说明、索引和 workplan；其余三份报告包含这些文档更新，之后仅追加本证据段。合计 1291 条命令的日志 / 预期退出码、624 项源码 / JSON / C / 二进制哈希及清单摘要已实际复核，没有将文档更新前后的输入整体哈希冒充相同。

| 报告 | 命令数 | SHA-256 |
| --- | --- | --- |
| `a4c-resource-union-model-first` | 135 | `3a0a150895bafdfbde535216b38e62421aeb0586b79a46afeb1d40aa8c5328a2` |
| `a4c-union-model-core` | 10 | `ada28bdfd5a80c1768a8336358879f0ea1d2524cf0c71aaa5c96ee9067e2f80b` |
| `a4c-union-model-resource-regression` | 1000 | `2bd26d8740ed1d7680ec058be24f9954fd36df239edbdf5c613f86a3ecf01d75` |
| `a4c-union-model-parser-guards` | 146 | `d3d01ffe6247245c97922098e530a8c30a8b908790c8c2a174d3520bdaec4703` |

报告对应父提交 `4e75c02` 加本生产 / 验收快照。模型查询复用 A4b 的 Stage 0 工具 SHA `4c9ecb059e8f1622f33fb89ff502034df0f6be914ca57960a021e5343d759fb1`；原资源注册入口实际执行当前 worktree 的 release 构建，解析边界使用该新工具，SHA `14e400991d0b511acab8e087d30e9c6f3afa1d2a49556526ba85584092bb386b`。本工作未修改 Rust 源码。最初误用不存在的 verify.py --only 参数而退出 2，该调用没有执行资源门槛或产生通过报告；随后改用现有 quick_check 入口得到上表结果。

所有报告仍 `complete_acceptance=false`，新模型明确未验证函数体 / active member / 用户 union C11。当前头 Full、非作者复审，以及后续活跃成员、条件拥有与清理执行分别完成，不因完整类型图通过而提前关闭 A4c。

## union 成员与初始化状态单元验收证据

36 项固定状态场景与四个补充探针在实际 Cappu 查询器的 VM / 隔离空 PATH 本机中通过，1824 项逐标量变异全部拒绝。两个 70 成员探针保留低位 / 第 70 位及成员计数，不经 usize 位图截断；出现次数和路径深度超限各返回 phase8/code10。17 项新旧 Python 观察 / 矩阵控制通过。原 36 份源码的 Stage 0 check 全部符合先验，源文件仍与最初预检逐字节相同；这是单独的源码检查对照，不是资源用户程序执行。

成员状态专项已由原 `verify_resource_moves.py` accept 调用，所以统一 Full 的资源移动门槛会实际覆盖本分析。最终回归包含原移动 30 场景 / 1 状态规模探针 / 815 变异 / 9 组 owner、完整模型 30 场景 / 30 组四层入口查询 / 原 owner 与 100 层 DAG、能力流 40 主场景 / 6 探针 / 17 重叠与原控制，以及 Checked 消费者 13 场景 / 78 观察 / 645 变异 / 26 协议，全部通过。六项核心也通过。BodyTypes 的模型入口预期按本次普通类型开放更新；Contracts / Checked 仍关闭，没有把状态 Data 扩大成资源守恒 owner。

四份报告记录相同 497 输入，运行期间未编辑源码、夹具或文档；486 条命令的日志 / 预期退出码及 280 项输入 / JSON / C / 二进制哈希和清单摘要已实际复核。报告对应父提交 `b961123` 加本实现 / 验收快照，之后仅追加本段。最终文档 1094 条本地链接及 diff 检查通过。

| 报告 | 命令数 | SHA-256 |
| --- | --- | --- |
| `a4c-union-state-final-core` | 10 | `16d1c9f70126bad330bdb0674d4c343d9c700dc2f832f692d821d6ef06800676` |
| `a4c-union-state-final-moves` | 167 | `181572962350cd5ef71b986cff5345e5fcb722db9873d77511ba425f5a28d51c` |
| `a4c-union-state-final-model` | 135 | `91eb8195e9096321f6a1bbb593ba2e9a26d458f401cfbdde8282d7fb2a7ddfd8` |
| `a4c-union-state-final-flow` | 174 | `7075ac7722b5a6533a25d0728cc300cdb4ede03a132a60079cb79da6b8b7b90c` |

首轮查询器缺少闭合括号，`a4c-union-state-first` 失败；补括号后 35 项通过，C1835 发现查询写成根 u 而源码实际移动的是 v.t，`a4c-union-state-query-syntax` 失败。只把该项第三个观察的根改为 v，源码、返回 / 拒绝和其他先验不变，得到 `a4c-union-state-fixed-root` 的 36 项通过及原移动回归通过。宽探针消费者又有一个多余闭合括号，`a4c-union-state-wide-probes` 失败；修正后先做项目检查，`a4c-union-state-wide-fixed` 的 36 项与四探针通过。上述失败和中间报告保留，未计入本次最终快照；最终四份报告固定全部输入后重新执行。

当前仍为 core / scoped，全部 `complete_acceptance=false`。本单元只证明候选成员与初始化 / 移动状态，资源原身份 / 条件归宿、借用锁、标签关系、Option、实际清理与用户 union C11 未由此证明。当前头 Full 和真实非作者复审仍待完成，A4c 保持进行中。

## 普通与局部带票 union Checked 单元验收证据

`a4c-union-flow-final-flow` 通过原 40 能力流主场景 / 6 探针 / 17 重叠及原变异、协议和 owner 控制，再通过 Checked 消费者 13 场景 / 78 观察 / 645 变异 / 26 协议，以及新增 C1850–C1882 共 33 场景 / 1697 观察变异 / 66 协议控制。查询程序实际由 Cappu 生成 C，经 GCC 构建后复制到隔离目录，以空 PATH 运行；VM / 本机分别核对固定预期。新增顶层与嵌套消费观察读取最终 Checked 的成员路径、候选与状态，覆盖对旧 union 的整体义务检查及不误处置外部兄弟字段。

原契约 40 场景 / 7 探针、完整模型 30 场景 / 30 组四层入口与原控制、解析 24 场景 / 15 组实际消费入口与双后端无 C 输出控制亦通过。普通 Contracts / Checked 的开放只更新这些查询的阶段预期，未更改其源码 / 完整模型 / AST 或原资源夹具。12 项新旧快速控制及六项核心通过。

33 份源码的 Stage 0 check 退出码已逐项核对。首轮源码预检为 32/33：C1879 的新建线性 union 返回被 Stage 0 接受，纠正原“所有线性返回都不支持”的假设；F0 此时仍 phase7/code10，清单保存 seed_exit=0 与明确的 reference_scope。该范围差异保留，未修改源码或把 Stage 0 接受改记成拒绝。局部 Checker 的错误 / 范围规则不因此成为语言限制；下一项继续接条件输出来源。

五份报告记录同一 500 输入，运行期间未编辑输入；676 条命令的日志 / 预期退出码与 366 项输入 / JSON / C / 二进制哈希和清单摘要已复核。报告对应父提交 `2ae47f4` 加本生产 / 验收快照，结束后仅追加本段。最终文档 1099 条本地链接及 diff 检查通过。

| 报告 | 命令数 | SHA-256 |
| --- | --- | --- |
| `a4c-union-flow-final-core` | 10 | `fca4c02652758deec3e2ca1977f01d65fba8fd323d85bf6d5059c93dafa1c634` |
| `a4c-union-flow-final-contracts` | 111 | `6cabfd65d26e9173aab60374d8b38fcf83dfa005b3a29fa313e08525ca9aef21` |
| `a4c-union-flow-final-flow` | 274 | `5338e9eff4b794e0b89f24cded105be55bf691be5cf50ca733c6f8c9836a8bdd` |
| `a4c-union-flow-final-model` | 135 | `9493a3014e2bd1a9e475f7745881ca6fc3e82c3ff4b2f82d72b42299343ca56c` |
| `a4c-union-flow-final-parser` | 146 | `59e9dde5613d8a410fa356c36dc21274f52f5103f612f1993cf0308b06317683` |

以上仍为 core / scoped，全部 `complete_acceptance=false`。新子报告只设置当前范围的 `checked_union_flow_verified=true`，继续保留公开线性归宿、清理和用户 union 代码生成未验证标记。本轮非作者复审、当前头 Full 及后续条件输出 / 标签 / Option / 清理执行分别完成，不把局部 Checked 扩大为 A4c 全部完成。

## 条件输出单元验收证据

`a4c-fresh-output-final-flow` 通过新增 C1900–C1931 共 32 场景 / 1628 观察变异 / 64 协议控制；每项由同一真实 Checked 消费者在 VM 和隔离空 PATH 本机分别对照固定预期，32 份 Stage 0 check 的退出码另核对。原 40 能力流场景 / 6 探针 / 17 重叠、13 场景 / 78 观察的 Checked 消费者及原 33 union 场景同步通过。C1879 保持原源码，仅将旧 F0-only 范围边界改为接受；该组变异因错误记录变为空成功记录而由 1697 变为 1693，并非删除控制。

原契约 40 场景 / 7 探针、原初始化 / 移动 30 场景 / 9 owner 控制及 union 状态 36 场景 / 4 探针 / 1824 变异全部通过。六项核心含格式、Clippy 和 Rust 核心测试亦通过；原 53 参考源码、模型表、状态夹具与前 33 场景的源码 / Grant / 查询均未改。

四份报告记录同一 503 输入；659 条命令日志 / 预期退出码、463 项源码 / 输入 / JSON / C / 二进制哈希已逐项复核，32 份新源码亦与第二轮先验预检摘要一致。报告对应父提交 `b681e0e` 加本生产 / 验收快照，运行期间未编辑输入，结束后仅同步早期状态摘要并追加本证据段，生产 / 夹具 / 验证器未改。Stage 0 可执行文件 SHA-256 仍为 `14e400991d0b511acab8e087d30e9c6f3afa1d2a49556526ba85584092bb386b`，本单元未修改或重建它。

| 报告 | 命令数 | SHA-256 |
| --- | --- | --- |
| `a4c-fresh-output-final-core` | 10 | `7bdee79b7c7fc05f97014b42c3b40eb3fb4d2ca1fa1eb89aaabe70d9830f12d3` |
| `a4c-fresh-output-final-contracts` | 111 | `435be3aae1fe3ae5e04f17f19e4d1e62face9eb5986a7c81e1d5a1cbe37078d1` |
| `a4c-fresh-output-final-flow` | 371 | `365b6a6dd1d7af0d33d6cfa20af8872c7e2c13f47294f3b86bad599a6cb1218e` |
| `a4c-fresh-output-final-moves` | 167 | `2aec5e9b3858d34b1a112ca0f68fe41d8a985e0265b1422d6be0c899b78b341c` |

本轮为 core / scoped，全部 `complete_acceptance=false`。公开原身份变体归宿、库 Option / 标签匹配、清理 / 用户代码生成、当前头 Full 与非作者复审仍待完成。

## 有限标签声明 AST 单元验收证据

`a4c-tagged-parser-final-registered` 实际运行原 resource parser accept：22 个原资源解析场景及原控制通过，再运行新增 C1950–C1979 的 19 个版本 5 AST / 11 个精确语法拒绝、3 个旧格式探针、15 个损坏观察控制及 19 组普通 / Signatures / Checked 关闭边界。双后端在这 19 份源码上的 VM / 空 PATH 本机入口均精确失败且没有用户 C 输出。30 份 Stage 0 源码 check 的退出码分别核对，未把一般谓词的 E0002 改作语言禁止或 F0 语义通过。

`a4c-tagged-parser-final-legacy-valid` 通过原聚合 AST 35 场景 / 4 控制、拥有摘要 AST 24 场景 / 12 控制 / 30 入口边界，以及原 union AST 24 场景 / 15 组消费入口和双后端无 C 输出 / 9 控制。没有新声明元数据时保持原 1–4 格式；独立树读取器未放宽默认的表达式认领规则。六项核心亦通过。

三份报告记录同一 506 输入；625 条命令日志 / 预期退出码、251 项源码 / AST / C / 二进制与清单哈希已复核。30 份源码与最初参考预检的摘要逐项一致，仅先验退出码分类有前文所述修正。报告对应父提交 `11b273a` 加本生产 / 验收快照，运行期间输入未改；之后仅追加本证据段。

旧 AST 组合复验的首次 `a4c-tagged-parser-final-legacy` 因临时编排脚本的 gate ID 含下划线，在执行任何命令前被统一 runner 拒绝；改用合法 ID 后完整重跑为上表的 legacy-valid。该初始化失败报告保留，未复用其空结果。

| 报告 | 命令数 | SHA-256 |
| --- | --- | --- |
| `a4c-tagged-parser-final-core` | 10 | `e3320366ffeaad45202af79b3ebb8affbc33b29262afdd2814e8496c9fabac00` |
| `a4c-tagged-parser-final-registered` | 281 | `70db5381da66eba7238950d591e86dabbedc302fc7ec514c82500eb305aae08b` |
| `a4c-tagged-parser-final-legacy-valid` | 334 | `60b4acce82c7626467b8a51c9324ebec394c95b32c5ae05201992fe7a6eea04b` |

全部为 core / scoped，`complete_acceptance=false`；本单元仅标记 `tagged_syntax_verified=true`。有限关系 / 公开匹配语义、逻辑 Option、清理 / 用户变体生成、当前头 Full 和实际非作者复审仍未完成。

## 有限声明关系单元验收证据

`a4c-tagged-declarations-final-signatures` 从已注册的 signatures accept 通过原 31 个签名场景、3 组 owner 控制与 70 能力观察，再通过新增 C2000–C2049 的 50 场景及独立 70 成员探针。实际独立消费者在 VM 与隔离空 PATH 本机逐表对照固定预期，2078 个观察变异、102 个协议控制、51 组三入口边界及 3 组真实 check / build owner 拒绝全部通过。标签值域包含 i32 最小值和 usize 最大值；公开表行序、谓词行序与实际成员身份分别核对，线性成员保留完整类型与能力身份。

51 份原源码的 Stage 0 check 退出码逐项核对；与第一轮独立预检的源码 SHA 一致，首轮 51/51。本轮未从 F0 输出改写预期。C2038 的签名见证和错误构造明确分开，最终 Checked 仍在绑定层报告 phase3/code10，不能凭已验证声明表推出用户程序已通过。

`a4c-tagged-declarations-final-parser` 通过原资源 AST 22 场景和标签 AST 30 场景 / 3 旧格式探针 / 15 损坏观察 / 19 组入口边界及双后端无用户 C 输出。旧 C1950–C1979 的源码、完整树、源 token、参考退出码和三个旧格式探针均与父提交逐项相同，只追加独立 guards 元数据并更新阶段查询。C1968 分别保留普通 Signatures 的 ensures 关闭位置与 Contracts 路径的绑定层边界。

`a4c-tagged-declarations-final-flow` 通过原能力流 40 场景 / 6 探针 / 17 重叠、原 Checked 消费者 13 场景 / 78 观察，以及局部 union 33 场景和条件输出 32 场景及各自原控制。六项核心亦通过。四份报告记录同一 509 输入；1001 条命令日志 / 预期退出码与 539 项源码 / 输入 / JSON / C / 二进制及清单哈希已复核。报告对应父提交 `8fdb159` 加本生产 / 验收快照，运行期间未编辑输入，结束后仅追加本证据段。

| 报告 | 命令数 | SHA-256 |
| --- | --- | --- |
| `a4c-tagged-declarations-final-core` | 10 | `003ddd2b1af25ebe9b18bab6b9ec0213489189953787438a57f4632bf2a46a17` |
| `a4c-tagged-declarations-final-signatures` | 339 | `cdabc7d80e7e5936b720d702d951bf1607b18973a280252d1dcfb20fee74ddba` |
| `a4c-tagged-declarations-final-parser` | 281 | `530d7651b15c9622ec43fe5e508e6c6d3524b807ab4ffe7f2fc09eae6160d0a1` |
| `a4c-tagged-declarations-final-flow` | 371 | `bd449f6d6a1649a365ad4097d41b844d911889b36eb2cf7ec2676fd2c588f3ce` |

本轮均为 core / scoped，`complete_acceptance=false`。新子报告只设置 `finite_tag_declarations_verified=true`；构造、成员分支精化、公开匹配、清理及用户代码生成仍 false。实际非作者复审与当前头 Full 待完成；按用户要求停止 issue / PR 巡检不豁免这些合入门槛。

## 标签能力单元验收证据

2026-12-06，六项核心、契约、移动与注册资源流专项通过。新增34场景及70成员资源探针在VM / 隔离空PATH本机一致，490项标量突变、70项严格协议控制及两组真实check / build owner拒绝通过。原C2345仅改变最终接受分类，Source、成员状态及其他旧预期不变。原48项标签精化和两个宽探针仍在原一亿fuel预算通过。

契约40项 / 7探针、移动30项及union状态36项 / 4探针，资源流原40项 / 6探针 / 17重叠、13项交接、新建条件输出32项、局部union33项、构造40项 / 1探针均通过。Stage 0沿用SHA `14e400991d0b511acab8e087d30e9c6f3afa1d2a49556526ba85584092bb386b`，未修改或重建Rust。

以下四份报告共享521项输入，共1152条命令、954项产物哈希；输入、日志 / 退出码与源码 / 输入 / C / 二进制 / JSON哈希核对通过。提交前将两份JSON夹具文件的CRLF统一为仓库要求的LF；反向换行SHA与原报告一致，解析值、嵌入Source字节及固定预期不变。规范化后另重跑核心，未将原专项的原始文件SHA冒充LF文件SHA。只有夹具文件的空白换行及本文证据追加晚于专项输入快照。

| 报告 | 命令 | SHA-256 |
| --- | ---: | --- |
| a4c-tagged-capabilities-final-core | 10 | 6c64f8f5200630075ce5a0f8f832385bc1ad697dfc0f51df8f64fc579f36b419 |
| a4c-tagged-capabilities-final-contracts | 111 | bb48e5453cb5c91151678fce3f5d3c90f5c2bf52820d1a0a9083164fa54be675 |
| a4c-tagged-capabilities-final-moves | 167 | 5b42c417f54547339dfc2ff7dcd6141794bcbdf4bf56b4ca642e858da5367c47 |
| a4c-tagged-capabilities-final-flow | 864 | deeda92daa963b627a175ea5a2d6cb94f15d4497df53eac51b7b95ab9b840a81 |
| a4c-tagged-capabilities-lf-core（换行统一后） | 10 | 22190080e2bb0d45c0fcb01bba2463965e22c91ee97025faa8f1c819ad17fbcd |

全部为core / scoped，`complete_acceptance=false`。能力条件边在本组件范围设置验证标记；公开原身份变体归宿、Option / 匹配、用户清理及用户变体代码生成继续待做。当前头Full与实际非作者复审没有由这些报告完成。

## 原身份输出归宿单元验收证据

2026-12-06，六项核心、契约、移动及注册资源流专项通过。新增44场景与70归宿探针在VM / 隔离空PATH本机一致，2309项标量突变、90项严格协议控制和两组真实check / build owner拒绝通过。原契约40项 / 7探针、移动30项及union状态36项 / 4探针、资源流40项 / 6探针 / 17重叠、13项交接、局部union33项、新建输出32项、构造40项 / 1探针、精化48项 / 2探针及标签能力34项 / 1探针全部通过。新增五项快速控制并入compiler-tests。

四份报告具有相同524项输入，合计1292条命令和1091项产物哈希；输入、日志 / 预期退出码及源码 / 输入 / C / 二进制 / JSON哈希逐项核对通过，之后只追加本文证据。全部45份新增源码、查询与最终固定预期与冻结清单一致，既有夹具未修改。新文件在验证前已采用仓库要求的LF，无验证后换行转换。Stage 0仍为SHA `14e400991d0b511acab8e087d30e9c6f3afa1d2a49556526ba85584092bb386b`，未修改或重建Rust。

| 报告 | 命令 | SHA-256 |
| --- | ---: | --- |
| a4c-original-routes-final-core | 10 | bee6f2af6c0e54bb27211dca6c7be50d06d6e76979ffe3b2c5f2edf088f04125 |
| a4c-original-routes-final-contracts | 111 | a18fae47ce9d98af7d99e8dde9e64fd85912f7ff29aae858a20301a406a5f51f |
| a4c-original-routes-final-moves | 167 | 2326532c043fd9f72eeae8977e3ca3489e6f55b866471708238b1b7b06e7090d |
| a4c-original-routes-final-flow | 1004 | ce100790e7c2d4fc70ae4a25e4747de76095f0e5a45b7f5d8d63d009e9a0f346 |

失败证据保留：首轮C2509的签名冲突裁决为预期的7/5，但位置预期误取箭头；对照解析器OwnershipClause.token改为子句起始token，相关源码和拒绝裁决不变。第二轮C2517的合法循环报9/1；实际生成的静态消费者以GCC `-O0 -g`重新编译，在GDB断点中核对调用栈、当前空能力槽与成功的路径缓存，定位到全循环标签结果和当前迭代混用。修正当前必有资源约束后，原循环源码及接受预期保留，第三轮32场景 / 宽探针、扩展后44场景 / 宽探针及最终注册回归均通过。没有把该原生调试消费者当作用户变体生成完成。

本单元仅在有限输出归宿范围设置验证标记；变体条件输入、Option / 匹配、用户清理和资源C11生成仍待接通。全部报告为core / scoped，`complete_acceptance=false`；当前头Full与真实非作者复审继续分别完成。

## 条件输入单元验收证据

2026-12-06，六项核心、契约、移动及注册资源流专项通过。新增46场景与70个独立入口身份探针在VM / 隔离空PATH本机一致，2383项标量突变、94项严格协议控制和两组真实check / build owner拒绝通过。六项新增快速控制进入compiler-tests；与既有归宿 / 输出 / 契约控制合计24项专项单元测试通过。

原契约40项 / 7探针、移动30项及union状态36项 / 4探针、资源流40项 / 6探针 / 17重叠、13项交接、局部union33项、新建输出32项、构造40项 / 1探针、精化48项 / 2探针、标签能力34项 / 1探针及原身份输出44项 / 1探针全部通过。旧C2522的源码、7/10分类和其他原身份输出夹具保持，只有该条名称与具体诊断位置随新的支持边界调整。

四份报告具有相同527项输入，合计1438条命令和1234项产物哈希；输入、日志 / 预期退出码及源码 / 输入 / C / 二进制 / JSON哈希逐项核对通过，之后只追加本文证据。全部47份新增源码、查询及预期与冻结清单一致；新文件在验证前已为LF，无验证后换行转换。普通场景保持五千万fuel，宽输入探针预先固定为一亿；原宽组合也保持原一亿。Stage 0仍为SHA `14e400991d0b511acab8e087d30e9c6f3afa1d2a49556526ba85584092bb386b`，未修改或重建Rust。

| 报告 | 命令 | SHA-256 |
| --- | ---: | --- |
| a4c-conditional-inputs-final-core | 10 | 0f69b32545edb0065c61f140d1bff6b8cb78e625a23b9825f09e860f599388d8 |
| a4c-conditional-inputs-final-contracts | 111 | cbe8c4a96523c193ee639011b63c43623abfdde0168173eb7244c7c3187ae3a3 |
| a4c-conditional-inputs-final-moves | 167 | af735abfc3fae1ee643e05e5599ebbc69d52356c2c11269ccd1898e2cb1b82b3 |
| a4c-conditional-inputs-final-flow | 1150 | bd21a1f1a63b96e99994c6bff8911e5df6bfafdc9137f983a57dc05158a29027 |

失败记录保留：第一轮已通过32个场景，C2632的后续函数重用已移动输入使全程序路径见证失败，能力流却先在前面的合法函数报9/1。修正条件入口对路径见证的诊断依赖后，同一错误源码以原移动位置的8/1拒绝，旧标签 / 错误对象以原投影位置的8/11拒绝；没有把错误程序改为接受。第二轮40场景 / 宽探针、第三轮46场景 / 宽探针及最终注册回归通过。额外的失效路径加缺失Grant反例核对授权诊断仍优先。

本历史单元只验证当时的条件输入归宿与条件核销；条件缺席新建普通输出、双端标签及匹配的后续静态范围见对应各节，泛型库 Option、用户清理及资源 C11 生成仍单独验收。全部报告为core / scoped，`complete_acceptance=false`；当前头Full和真实非作者复审继续分别完成。

## 函数内成员快照与规模回归（2026-12-06）

16 个 A4c 提交从旧 A4b `02e3b43` 重基到 `4c8cc69`，重基头为 `eaae7c23e03a4a948779b72903cd8cb58dc7c265`。抽取路径分析器的提交仍保留共享模块结构，本单元将上游函数内 Cell / Boundary 实现移入共享模块，并一并处理存在性、union 选择、候选成员和布尔 / 循环快照。新工厂沿实际 `Prepared` / `Contracts` / `Moves` / `Checked` owner 接通；没有以复制的表记录伪造检查阶段。

Cell 通过稳定计数分组按函数连续存放，重映射父子与 Place 查询并保留直接兄弟的声明次序。全局 Root / Union / 成员 / 真实路径身份和次序不变；私有额外状态索引将这些 ID 映射到对应函数的行。正常状态与额外状态共同计入原 1,048,576 单元上限，分配前核对，不提高限额。分支、短路精化、循环、状态恢复和临时退役都只遍历当前函数的相关范围；恒为空的别名结果行继续不参与快照复制。

新的[规模验收](../../compiler/verify_variant_state_scale.py)通过实际 `Checked` 工厂观察普通状态数、额外状态数和首 / 中 / 末函数的范围、候选、存在性及跨函数隔离。源码在改动前冻结：每个 `fN(u:U)` 只返回零，`U` 有两个 i32 成员，末尾另有一个空 main。固定 20 亿 fuel；旧头接受 1 / 120 个带 union 参数的函数，但 300 项报 phase 8 / code 10。旧头实测的 300 项源码为迁移前的 8,623 字节，SHA-256 `06b87919b21e6edd5b75897ffe686af6cd5ce36825532decca104e3776972667`；D065 迁移为 `type` 形状后为 8,632 字节，SHA-256 `e9a8ae21b27fdb04924636cbb9e9b2251f0c59d5a1f45ef4eb38d2738c8eae0c`。新验证使用迁移后的源码，预算与独立结构预期不变，旧头没有运行过新语法。

VM 和空 PATH 原生检查消费者均得到以下实际结果。每个带 union 参数的函数有四个 Cell、两个 Boundary，每个边界额外宽度为七；空 main 另有一个零宽边界。

| 带 union 参数的函数 | Cell | Boundary | 普通状态 | 额外状态 | 合计 |
| --- | --- | --- | --- | --- | --- |
| 1 | 4 | 3 | 8 | 14 | 22 |
| 120 | 480 | 241 | 960 | 1,680 | 2,640 |
| 300 | 1,200 | 601 | 2,400 | 4,200 | 6,600 |

原 36 项状态场景及四项宽 / 深度探针保持原样。新增九个跨函数对照，在既有复制、重赋值、成员合流、循环重检、嵌套与部分移动源码前加入一个无关函数；仅按新增的字面量 / 局部及 Source 前缀推导观察索引和诊断位置，保留成员状态及接受 / 拒绝预期。45 项共 2,273 项变异控制通过；三项规模输入的 105 项元数据变异控制也通过。原 70 成员探针仍核对最高成员，没有改成机器字位掩码。

验证报告均为 core / scoped，`complete_acceptance=false`：

| 报告 | 命令数 | SHA-256 |
| --- | --- | --- |
| a4c-function-states-first-core | 10 | 1a4fac3ef3602336131c236d8f23766126c38ee45fbc719e42dea54a7e38119a |
| a4c-function-states-first-contracts | 111 | 455f0f45c640495aed5216a7fadaa559929db532d7eeda4668c7c0bf159848b7 |
| a4c-function-states-first-state | 114 | c7f8ff542547c1ab130a78335e0aad938a9e51a62043266a86ff3053322fd06d |
| a4c-function-states-final-moves | 195 | 9c9d79bfd8f024360c1f421616632cae68b53d5d69c607b55f9984f37532c093 |
| a4c-function-states-final-flow | 1,171 | 35d71a2b86724465a567b4b90a49139fd5fe4c0fe95ddc544519061597d5201c |

六项核心、40 项契约 / 七探针、30 项原移动 / 容量边界和 owner 控制通过。最终能力流入口通过 40 项 / 六探针 / 17 重叠，以及 20 项检查后消费者、33 项局部 union、32 项新建输出、40 项标签构造 / 一探针、48 项精化 / 两探针、34 项标签能力 / 一探针、44 项原身份输出 / 一宽探针、46 项条件输入 / 一宽探针。无 union 的原 300 函数场景也实际通过，保留 39,000 个普通状态。源码裁决和原身份 / 授权错误的精确诊断继续核对，不把只检查参考预期新鲜度视为双端等价。

五份报告使用相同 528 项输入快照；1,601 条命令退出码 / 日志和 1,380 项 C / 二进制 / 输入 / 观察输出哈希已审计，生成的规模源码与预先冻结的 Source / 预期一致。验证期间没有修改输入；随后仅更新本文的当前基线说明并追加证据。Stage 0 的 bootstrap tree 与本分支相同，复用工具 SHA-256 为 `14e400991d0b511acab8e087d30e9c6f3afa1d2a49556526ba85584092bb386b`，没有 Rust 源码改动或重新构建。

本轮未发生生产裁决或冻结预期失败。结果属于实际执行的检查消费者，不是用户资源程序的 C11 执行。各项边界仍保留：当前头 Full、最新 main 基线、增量非作者复审、共享求值计划 / 清理执行、未实现的匹配和完整自托管继续待完成。


## 共用计划与变体状态对接

本轮在父分支 `3b9eedd` 上重放原 17 个 A4c 单元。原 15 份变体清单、`resource_path_state.cappu` 与各静态裁决保持原字节内容；资源层只读转发和共用计划来自父分支，文档与验收接线合并保留两侧功能。具体 Core / Action、返回预留、覆盖、标签定位和目标位宽规则见[Checked 消费接口](resource-checked-interface.md#共用求值计划)。重基后的检验须实际执行，旧 `26a05fa` 报告只保留其原范围。

[新增计划清单](../../compiler/fixtures/variants/evaluation-plan.json)引用既有 18 份 Source，单独冻结完整的动作顺序和真实字段路径。覆盖标量 / affine union、void 成员、带票载荷移出 / 核销 / 重建、循环覆盖、嵌套 union 的无关兄弟、原身份返回、新建条件返回、当前标签分支和检查期不可达成员读取。运行时分支仍由 Core 条件与标签执行，不能因该分支在检查器里不可达而复制错误成员。

[专项](../../compiler/verify_variant_plan.py)构建两个独立消费者：第一个读取共用步骤 / Action 并核对手写顺序；第二个从 `resource_plan::Program.checked` 共享借用读取原成员状态及条件输出观察，同时检查原 Boundary 的 Action 身份、函数及 Source 锚点。原有状态预期来自此前冻结的 union / 输出清单，不根据计划生成结果改写。新入口还须保留原 union / 输出拒绝诊断。两个消费者均须通过 VM 和空 PATH 原生核对；这是清理输入接口，资源清理及用户资源 C11 仍由 B 实现。

专项由既有 `verify_resource_flow.accept` 调用，因此沿原 Full 资源门槛执行；父分支的普通共用计划、目标元数据与 handoff 也继续运行。新单元不增加核心工具依赖，不把缺工具、超时或未执行的 Full 当作通过。

```powershell
python compiler/verify_variant_plan.py --cappu <stage0-cappu.exe>
python compiler/verify_resource_flow.py --cappu <stage0-cappu.exe>
```


## 共用计划对接验收

本轮基线为父 #46 的 `3b9eedd`，A4c 的 17 个既有提交已重放为至 `a275e66` 的历史。range-diff 与逐文件核对确认原 15 份变体清单及路径状态算法保持原字节，资源生产文件仅合入父分支新增的只读 link / target / target_bits 转发。新增本单元没有再写一套变体 AST lowering，也没有根据实际输出修订手写计划预期。

| 报告 | 结果 | 命令 | SHA-256 |
|---|---|---|---|
| a4c-shared-plan-core | 六项核心通过 | 10 | 8dbef406175e10f458828a58b76344781d5a16f9e041b51a16aca6a1996d8937 |
| a4c-shared-plan-first | 18 顺序 / 16 同 owner 状态桥接 / 34 原拒绝 / 54 变异通过 | 159 | ee9748a17f9a4f038015cfa62006e6323778dde4508aaece26ae348d26171af2 |
| a4c-shared-plan-flow | 原能力流、handoff / target、普通共用计划及全部变体与新计划的集成入口通过 | 1,528 | 93059cae13352fb0b7573ff813a3a47ab8f5b5af828815faa96963f7bf050d5c |
| a4c-shared-plan-moves | 原移动、45 状态 / 四探针 / 三 union 规模通过 | 195 | 9aae81b8d758b4144d2c7a44e161b77f881b653f76b0b8752c1a4beba0bf6a47 |
| a4c-shared-plan-c11 | 187 输入、33 移动及 13 控制；144 个用户本机程序实际 C11 / O2 编译执行通过 | 980 | f4b76dc4016b0e68f78f870d3a9cb94f8d299d1566d388e322e8cc2d3f313815 |

最终 flow 实际依次执行 40 普通场景 / 六探针 / 17 重叠、20 handoff 与 20 目标查询、普通计划 30 / 22 原拒绝 / 三规模，以及 union 33、新建输出 32、构造 40 / 一探针、精化 48 / 两探针、能力 34 / 一探针、原身份输出 44 / 一宽探针、条件输入 46 / 一宽探针和新增计划 18 / 16 状态桥接 / 34 原拒绝。普通及 union 的 300 函数输入均沿用原 Source 哈希和 fuel，原规模预期未放宽。目标查询仍明确只支持 64 位，非 64 位保留原上游拒绝。

五份报告的 536 项输入快照完全一致；2,872 条命令退出码 / 日志及 2,136 项输入 / C / 二进制 / 查询输出哈希已审计。旧聚合验收的 187 份 Source 与父分支相同，其中全部 144 份生成 C 哈希不变，原生程序与解释器对照仍通过。Stage 0 沿用 SHA `14e400991d0b511acab8e087d30e9c6f3afa1d2a49556526ba85584092bb386b`，bootstrap tree 不变；未重建 Rust 或改 Coq。本次专项和集成没有生产裁决 / 固定预期失败。验证期间冻结全部输入，本节在运行完成后追加，随后再做核心和文档检查。

这里的成员候选、存在性和选择是检查后的静态见证，不是给裸 union 增加隐藏运行期标签。有限标签变体的清理仍须按对象的实际标签分派，能够静态确定的成员沿原证明处理；没有足够运行期信息的裸 union 条件清理边界另行验收，不能把全部候选都作为已活跃成员处理。新接口没有实现资源清理、用户资源 C11、Option / match 或翻译保持性证明；当前提交的非作者复审、最新 main 基线与 Full 仍待完成。原按输入叶分组的归宿查询也保留为下一接口工作，不冒称由本次计划对接覆盖。


## 按输入叶分组的归宿消费

原归宿表次序及 ID 保持不变，新增 `leaf_routes` 返回到原 Route ID 索引表的可选范围。合法输入的空组与输出 / 非法 Leaf 的 None 区分；组内保留原表顺序。`Leaf.destination` 继续作为旧单归宿视图，新的消费者不依赖它判断已核销或多归宿。接口及专项见[输入叶分组查询](resource-checked-interface.md#输入叶分组查询验收)。本补充没有改变有限标签、原身份或条件能力的语言裁决。


本接口单元的核心、40 契约 / 七探针、44 原身份 / 70 输出探针、46 条件输入 / 70 输入探针，以及新增十组查询 / 60 变异 / 四类 owner 反例均通过。新增专项由原 routes 入口实际执行，沿已有 flow / Full 链调用；参考 Source 的九接受 / 一 E0002 差异单列保留。报告哈希、原 Route ID 和范围说明见[运行证据](resource-checked-interface.md#分组接口的运行证据)。536 项旧计划提交的证据不冒充本头 Full；本轮 538 项输入快照单独记录。裸 union 缺运行期信息的条件清理仍是下一边界项，Option / match 与用户资源执行继续待做。


## 裸 union 清理边界回归证据

2026-12-06，父提交 `a848fc1` 加本单元快照通过新增专项与原 variant-flow 集成入口；两份报告的 540 份输入快照相同，208 条命令的退出码和日志逐项核对，132 项消费 / 参考产物哈希复核通过。

| 报告编号 | 命令数 | SHA-256 |
| --- | --- | --- |
| a4c-union-witness-corrected | 54 | 7a14e0fdccda043e00bcb1970a76053df6edf2e63e78e0f337de781de9d09c2e |
| a4c-union-witness-flow-corrected | 154 | df5391c1f141b840d7857fd435b01895f054f0e3ddd2b6364f2b8ee21d6360ef |

每次运行均通过 13 项同 owner 静态观察、208 项实际输出变异控制和 4 项清理参考；集成运行还通过原 33 项 Checked union 场景。参考含 10 项接受、3 项空 class 构造 E1003 范围、2 项裸 union 清理 E0002 范围，以及两个真正生成并在空 PATH 执行的 Stage 0 用户二进制：当前标签为 good 时返回 7，当前标签为 bad 时在析构器内按原源码位置触发 E4010。F0 的清理 / 用户代码生成标志始终为 false。Stage 0 复用同一 bootstrap tree 的 release，SHA-256 为 `14e400991d0b511acab8e087d30e9c6f3afa1d2a49556526ba85584092bb386b`。

失败与修正记录保留：首次查询误用变量名位置，按原 Storage 的 Statement.byte_offset 改为 let 起点；空 class 的参考构造在 M0 和项目入口均为 E1003，单列范围差异，未改原十份静态源码；有字段类的三个新增对照在首次 F0 观察前固定。四份尚未运行的清理参考也在首次预检前改用实际数据字段，避免把无字段宿主 class 当作普通构造器。C2709 / C2716 原预期将成员移出误当成整个 union 移出；依据已有消费约定和 set / propagate 的定义，将仅该存储存在性预期由 1 改为 2，源码、初始化、选择状态及其他字段保持。未修改 Cappu 状态算法或语言规则，没有将失败输出反写为新的语言裁决。早期通过的核心及参考预检仅保留其原快照范围；上述为专项证据，不是当前提交的 Full 或 F0 清理完成证据。


## match 表达式 AST 回归证据

2026-12-06，父提交 `c006214` 加本单元快照完成表达式语法回归。尚未提交的语句原型曾通过其原范围验证，但已在用户提醒后替换为表达式节点，没有作为独立语言裁决提交。最终清单原有 24 份 Source 逐字节保留；六份表达式位置输入及公开表 / 两个 70 匹配规模输入分别在首次运行前固定。

| 报告编号 | 命令数 | SHA-256 |
| --- | --- | --- |
| a4c-match-expression-extended | 118 | 44301914e1b85521673767b585317039b83ca89cd00af17379f4cd2edbaf4155 |
| a4c-match-expression-resource-parser | 395 | cdb30c203dbc52e73da63fc8cd49c90c3c32a85336819c940543b1a682c29a84 |
| a4c-match-expression-ownership-parser | 116 | 11ad34c65bf90944add5e3408933c0ffc7c20be31b2504bee32afbe2a071f4ee |

三份报告同一 542 输入，629 条命令的日志及退出码已核对。直接与集成的新增专项各通过 33 场景、23 组普通 / 签名 / Checked 入口关闭检查、32 项实际输出变异；两组 70 匹配输入均保持首次运行前固定的一亿 fuel，其余输入五千万。原资源语法 22 项、标签语法 30 项及其旧格式探针、拥有摘要语法 24 项及其错误边界均通过。两次新增消费专项的 120 项 Source / AST / 观察器 C 与二进制哈希逐一复核；实际观察器在 VM 与隔离空 PATH 本机重建相同语法树。它们不证明用户 match 已完成类型检查、资源流或 C11 执行。

阶段性 `a4c-match-expression-core` 六核心通过；专项完成并整理本节证据后再运行最终核心。最终快照中的语法实现未修改 Stage 0 或 Coq。Stage 0 复用相同 bootstrap tree 的 release，SHA-256 为 `14e400991d0b511acab8e087d30e9c6f3afa1d2a49556526ba85584092bb386b`。上述仅为核心和本次解析改动的专项，不是当前头 Full，也不扩大已有语义 / 执行证据的范围。

失败记录保留：语句原型的两次编译分别遇到可变借用参数读取冲突和局部 keyword 遮蔽函数名，修正后原范围通过。切换表达式表示后的首轮独立树在嵌套 while 的匹配处失败，原因是先验转换器漏包普通表达式语句，按新的 AST 表示修正该预期，Source 未变。原 `=> return;` 错误输入在允许表达式臂后按既有 atom 规则以 expected_expression 拒绝；这是语法边界诊断变化，不表示已定义 return 表达式。嵌套上限检查的编译借用冲突修正后，同一表达式输入及扩展后的最终专项全部通过。没有从 F0 输出反写源码或新增语义禁令。

## 具名 match 普通检查的验收证据

2026-12-07，父提交 `dcd55f8` 加本单元快照完成普通静态检查。45 项清单 SHA-256 为 `1acf49833fe253fe5e3456f424debe7547382828edb4e1980c26cd38d1aaa8dc`。19 项接受观察核对实际类型、公开成员的真实字段、原操作数、臂绑定来源、完整载荷类型、首个覆盖、局部推断及投影路径；其余 26 项检查普通错误或明确未支持边界。对 C2900 实际输出的 21 项变异覆盖成员、绑定、类型、函数来源、可达性、缺行、重复行及布尔伪装整数。

| 报告编号 | 命令数 | SHA-256 |
| --- | --- | --- |
| a4c-named-match-binding-regression | 74 | 913cd5f274bf881ea037a8bd2ca78a59fa63d73b891373c357ff1be03637cc23 |
| a4c-named-match-parser-regression | 118 | 1cbe990c4a5de69848af004b789fd69338ca2ec68217cdec353aa3e5d1601cec |
| a4c-named-match-typing-integrated-resumed | 272 | 191007163c8f26fe93797a4f3bf5ed401462001021bb47f5e13c5b42ee0b433c |

三报告各记录 544 个输入；464 条命令的日志与退出码逐一核对。前两份报告之后仅新增类型观察器改动：纠正普通入口的原范围诊断位置，并追加 Match / Expr / 操作数身份的一致性断言；生产源码、原语法清单及两个旧专项本身未变，最后的类型集成报告覆盖该观察器最终版本。集成入口通过原 33 项资源类型、32 项聚合重叠、26 项原类型输出变异及三个类型 owner 拒绝控制，再强制运行新增 45 项和 19 组普通 / 签名 / 存储准备 / 最终 Checked 入口观察。原绑定的 30 项、34 项输出变异、三个 owner 控制及 101 函数顺序规模输入通过；原语法的 33 项、23 组关闭检查及 32 项输出变异通过。新增类型消费者的 68 项 Source / 输出 / C / 本机二进制哈希复核一致，19 份正常类型输出在 VM 和隔离空 PATH 本机逐字节一致。

原语法清单的全部 Source / AST 预期保留，仅追加已经推进的语义入口预期。新增清单首轮 40 份 Source 亦逐字节保留；失败反例没有删改源码：C2912 的末尾嵌套匹配实际上是块结果，保留为 phase2/code10，并追加显式分号的 C2917 正常对照；C2918 的裸 `concept` 不在 F0 当前语法内，保留 phase0/code2，追加 `linear concept` 对照；C2950 的有字段类能力仍受原 phase2/code10 范围约束，保留并追加不透明空类 C2951，后者的载荷完整能力类型通过。普通旧入口在 `invariant` 处拒绝资源语法，初始 guard 预期误指 union 名称，按既有解析器的 resource_start 定义修正。四份早期未完成 / 失败报告保留，不能当作通过；首个集成进程会话及进程均消失且无最终报告，保留日志后重新运行，只有表中重跑的终态计为通过。

存储准备对全部 19 项在实际 match 处以 phase6/code10 关闭；最终 Checked 同样不产生，其中线性输入的 C2951 先受原条件归宿摘要的 phase7/code10 边界约束。普通类型观察不代表该载荷可以被丢弃或义务已经核销。Stage 0 release SHA-256 仍为 `14e400991d0b511acab8e087d30e9c6f3afa1d2a49556526ba85584092bb386b`，bootstrap tree 未变。未运行当前头 Full，未修改 Rust / Coq 或执行后端，也没有用户 match 的 F0 原生执行声明。

## match 存储准备的验收证据

2026-12-07，父提交 `d15aa7a` 加本单元快照完成匹配存储准备。19 项 C3000–C3018 清单 SHA-256 为 `6d53df7c7d817dde5f59a520fbd48ad87c592be881106dcdae7069718047e827`。它们逐字节复用原类型专项的成功输入；原 45 项类型清单整体及其类型预期保持 SHA-256 `1acf49833fe253fe5e3456f424debe7547382828edb4e1980c26cd38d1aaa8dc`。

| 报告编号 | 命令数 | SHA-256 |
| --- | --- | --- |
| a4c-named-match-storage-corrected | 43 | ea3efdd5ea94fdc6eb6941f45b58120945c2ed80d35c2a91f5ce0e749b66d950 |
| a4c-named-match-storage-integrated | 166 | 47062f0f84f3ca44a6ee92663854023f0eea007578e37fa230c93162244432ff |
| a4c-named-match-storage-types-wired | 134 | 9467b3efe48b93d2dca9becb365c536ac0c89ea164f923ddba92fead631bf26d |
| a4c-named-match-storage-flow-regression | 154 | 99e3522594af9b6424a35b686b3f553d756ed8634287264784498a00cc0ff962 |

497 条命令的退出码和日志逐一核对，四报告均记录相同 546 个输入路径。两份存储报告同一输入快照，完成 19 项实际存储查询和 24 项实际输出变异；集成入口还完成原 21 项存储、33 项类型重叠、2,366 项原输出变异、观察器容量对照及五项私有 owner / 后端拒绝控制。新增消费者的 80 项 Source / 输出 / C / 本机二进制哈希已复核，实际 VM / 隔离空 PATH 本机输出逐字节一致，包括 70 个匹配及载荷身份、原参数 / 局部 / 调用 / 投影 / 嵌套载荷输入、真实成员路径和 scope 成员次序。

存储之后的两份报告覆盖最终诊断接线：45 项类型与 19 组四工厂观察、21 项类型输出变异通过，Prepared 对 19 项成功，最终 Checked 仍明确拒绝；原变体流的 33 项、1,693 项输出变异、13 项 union 状态见证及已有清理参考通过。其 scope 与先前验收相同，不扩大为用户 match 执行。前两份存储报告与最终接线快照只差 `resource_contracts` 的只读计数转发、`resource_flow` 的路径错误转交及本页对应说明；存储生产者、其输入与专项未变，后两报告验证这些后续改动。证据段追加之后再运行最终核心；当前未运行 Full。

两项失败保留而未算作通过。首轮 C3008 的预期生成器把 `match w` 错指第一个参数 `v`；实际存储输出正确指向第二个参数。按源码中的参数声明修正唯一该项预期，19 份 Source 全部保持；原先验 SHA-256 `edfe813a0b24d1df846c2ebbfa76d836e09af92fe5db16d9d2be3bcbe37a6fbf` 保留。随后类型回归发现最终能力入口在非线性输入上忽略了 path-state 的明确 phase8/code10，继续走旧 Node14 遍历而产生 phase9/code9；保留原 phase8/code10 预期并修复生产者的诊断转交。普通无 match 输入的能力优先与条件输入的授权优先仍按原分支执行，原变体流回归通过。

该单元只接通真实存储、作用域和锚点，逐臂初始化 / 移动、原身份 / 能力义务、锚点执行和清理仍待后续工作。Stage 0 release / bootstrap tree 未变，未修改 Rust、Coq、语言规范或执行后端；Prepared 不能作为检查后 IR 或最终 Checked 传给后端。

## match 初始化与移动的验收证据

2026-12-07，父提交 `3bbe372` 加本单元快照完成逐成员初始化与移动。36 项独立清单 SHA-256 为 `7950f92d450e0d3b6fd832715535c252b783134f930179f2c4277f4008144f89`，26 项接受、10 项拒绝；17 份 Source 复用原类型成功输入。先验在首次运行前冻结，实际运行未修改任何 Source 或状态 / 诊断预期。

| 报告编号 | 命令数 | SHA-256 |
| --- | --- | --- |
| a4c-named-match-moves | 77 | 4a4f85fc67c97a0d2171973c38ac24214879cd17583062142aecbc04d10d80fd |
| a4c-named-match-moves-integrated | 268 | 09c8ef441a070239e15fa079612aadc04b7c476a360e731de88ac675fdf65480 |
| a4c-named-match-moves-factory-regression | 134 | 57f4d21819a65affedac58c13ee74b16de6231b7d7710297f6085ec33e5b4a8c |
| a4c-named-match-moves-flow-regression | 154 | 2c0eea8aaa16ee20174dde6d3079428cd5ba0f2e50f3672ba1bf55a392bf4552 |

四份报告同一 548 输入快照，633 条命令的日志和退出码逐一核对。直接 / 集成专项各通过 36 项与 20 项实际输出变异，128 项 Source / 状态输出 / 消费者 C / 本机二进制哈希已复核；26 份成功状态在 VM 与隔离空 PATH 本机逐字节一致。逐项观察匹配入口的原值已消费 / 判别存储完整、载荷转交后的余项、臂局部退出、正常汇合、真实成员到首个覆盖臂的映射及可达性；额外检查所有可达臂体及其子作用域的普通边界中，判别存储均已退休。

专项覆盖非 Copy 载荷单次移动、部分移出后剩余状态、已知成员排除仅移动层不合法的死臂、返回分支不加入正常状态合流、条件移动、来自同一 / 另一对象的标签、回边重复读取拒绝和补回后的循环重检。70 个函数分组验证高 Match / Arm / case 身份以及边界归属，保持首次运行前固定的两亿 fuel；其他新移动输入五千万。未把普通类型 / 语法中可重复出现的名字视作可重复消费的拥有值：原类型 C2916 的 70 次 `match v` 保留 Source，在第二次消费同一非 Copy `v` 时精确以 phase8/code1 拒绝，原类型结果不变。

原移动门槛通过 30 项、一个状态容量探针、815 项输出变异、九项 owner / 后端拒绝控制及 45 项 union 状态场景，再强制运行新增专项。旧变体流的 33 项、1,693 项输出变异、13 项 union 见证及原清理参考通过，原根 / Cell / 函数组 / 候选成员观察保持；不扩大原清理参考的执行范围。45 项普通类型与 19 组工厂边界回归通过：Prepared 成功，合法移动范围可进入 Moves，但最终能力匹配仍明确 phase9/code10，错误移动转交原 phase8 诊断，条件线性契约范围保持原拒绝。

原 45 项类型清单及预期整体逐字节不变；本次文档追加验收证据后再运行最终核心。首次编译遇到一处嵌套 match 的分隔括号错误，随后遇到可变借用参数与同参数列表读取的冲突，分别补齐语法并预先保存合流位置；这些均在首次场景运行之前修正。实际 36 项首轮通过，没有从观察结果反写语义预期。未运行当前头 Full，未修改 Stage 0、Rust、Coq、语言规范或执行后端。

Moves 仍只证明初始化和移动，不能证明分支的原身份 / 能力守恒、线性载荷可被丢弃或清理已执行。最终 Checked、用户 match C11、一般借用匹配和未采纳的完整产值规则继续保持各自边界。

## match 未绑定载荷清理视图的修复证据

2026-12-07，父提交 `f360d9d` 加本修复快照完成 B11 / B12 余项视图修复。此前 `take_cell` 对绑定与未绑定载荷一律提前执行，导致 `_` 的实际载荷从 B12 消失。现在仅绑定载荷在 B11 前转交；未绑定载荷连同其当前成员事实保留到 B12，再随判别余项在进入臂体前退休。该修复落实本页的清理消费接口，不增加当前最终 Checked 的支持范围。

C3180–C3193 的 14 项先验在首次执行前冻结，清单 SHA-256 为 `234eb5cb880afd863907255872b65f12ffcd396feb759a814f68a32d68286330`；Source 及所有预期从首次运行起保持不变。两次实际 VM / 隔离空 PATH 本机查询均逐字节一致，并拒绝 24 项错成员、错状态、布尔伪装整数、缺失 / 重复及错序的输出变异。

| 报告编号 | 命令数 | SHA-256 |
| --- | --- | --- |
| a4c-match-cleanup-views-first | 33 | f527b404f7836d59eed8f5cc1f21ccb4d463170d13aadb7e8663e633738ad6c6 |
| a4c-match-cleanup-views-moves-resumed | 297 | 9211ac47f8cb59898d5fef50a5710317c28ef8d51c2c7a312a8a64fcca4989eb |

两报告记录同一 550 项输入，330 条命令的日志及退出码和 60 项新增消费者 C / 二进制 / Source / 输出哈希已逐项核对。集成入口同时通过原 30 项移动、一个容量探针、815 项原输出变异、九项 owner / 后端拒绝控制、45 项 union 状态，以及原 36 项具名 match / 20 项变异。旧 36 份 Source 全部不变；旧清单 SHA-256 `7950f92d450e0d3b6fd832715535c252b783134f930179f2c4277f4008144f89` 保留用于比对，仅将可达无绑定臂 B12 的 155 个根状态预期由 partial=1 改为完整待清理=2。其余诊断、身份、可达性、绑定及状态预期逐项保持，变更在首次新观察前按上述规则固定。

同一 C3180 输入也实际运行了已核对哈希的修复前 `f360d9d` 本机 Moves 观察器，两个 `_` 臂的 B12 根状态均为 1；修复后的两个状态均为 2。旧观察器二进制 SHA-256 为 `f38ad93b91820d1e53447ebdb7a2936ec0fbdb68baf54615201f436350d8e351`，输入 SHA-256 为 `2d387df4cda48b6983fddcdfe3a731fc62815067809b956b70f253ffcdfb1d4d`。该对照复现了初始化视图缺口，不是用户程序的析构轨迹对照。

用户暂停时首次集成运行 `a4c-match-cleanup-views-moves-integrated` 被中止，没有最终报告，未计为通过；用户恢复后以新目录重跑，只有表中的终态通过报告有效。专项结束后仅追加本证据段，再运行最终核心。Stage 0 工具及 bootstrap tree 未变，未修改 Rust、Coq、规范、清理计划或执行后端；未运行当前头 Full。共用 match Action 流、可观察析构 / Trap 顺序、能力来源 / 义务和用户 match C11 仍分别待实现与验收。


## match 原身份与逐能力检查的验收证据

2026-12-07，父提交 `f65b3e0` 加本单元快照完成独立按值、无尾值匹配的能力流。C3200–C3228 共 29 项先验在首次观察前固定，15 项接受、14 项拒绝；清单 SHA-256 `7fe1e943bdecb6a93ad68aaab6d8c9177af6fbb507d90856eae9370442145656`。全部 Source、授权映射、fuel 和语义预期从首次执行起保持不变。

| 报告编号 | 命令数 | SHA-256 |
| --- | --- | --- |
| a4c-named-match-capabilities-observer-fixed | 63 | ccf6e7f895423c5afe2a61026df6b1cf2c1f1dbc693e00f195101b874d309241 |
| a4c-named-match-capabilities-flow-isolated | 1826 | 9121352419819b8b511fb206cac08895a9e0795b572d0b5fb5ffb776e6931cbc |
| a4c-named-match-capabilities-types-regression | 134 | 858f2094657ea6716900e19fd7f43c8e301b1459e16722b55df816920ad53dde |

三报告均记录 552 项输入，2,023 条命令的日志及退出码逐一核对。直接 / 集成的新专项各完成 29 项和 12 项实际输出变异，150 项新增消费者 C / 二进制 / Source / 授权输入 / 输出哈希已复核；15 份正常状态的 VM 与隔离空 PATH 本机输出逐字节一致，其余 14 项精确核对 phase / code / 原 Source 位置，并确认没有成功输出。观察器检查同 owner 的根 / 成员表一致性、真实载荷叶路径和完整能力、rigid / 新建来源数与调用可达性，再实际消费 Checked，要求共用计划在原 match token 以 phase10/code10 拒绝。没有 F0 用户 match 的代码生成或执行声明。

新增对照包含同值 A / B 能力、核销 A 后保留 B、刚性入口的原身份返回和条件核销、同型错误入口替换、聚合载荷的逐叶义务、空成员 / 已知成员、条件赋值、循环消费后补回与未补回拒绝、不可达调用、私有函数体不提供成员承诺，以及未使用 extern 的缺失 / 错误授权。12 个函数独立保留 24 个入口来源，固定两亿 fuel；其余新输入五千万。当前成员候选与路径层跨循环可达性分开保存，不能因首次循环从 Empty 开始而漏查后来出现的带票成员。

资源流综合专项同时通过原 40 项、6 探针、17 重叠、2,342 项原输出变异和五项 owner / 后端拒绝控制；公开消费 20 项、普通共用计划 30 项、union 33 项、条件输出 32 项、标签构造 40 项、标签精化 48 项、标签能力 34 项、原身份输出 44 项、条件输入 46 项及变体计划 18 项也均通过，保留各自原有参考 / 控制的范围。四次清理见证分别位于所属 union / 输出 / 归宿 / 输入专项的子目录，均实际运行；没有靠目录存在来跳过重复检查。

原类型专项的 45 项、19 组四工厂观察与 21 项变异通过。17 项合法无能力匹配可进入最终 Checked；C2916 的重复消费仍为 phase8/code1，C2951 的未支持线性接口仍为原契约边界。原 45 项清单整体（SHA-256 `1acf49833fe253fe5e3456f424debe7547382828edb4e1980c26cd38d1aaa8dc`）逐字节保持，仅更新工厂接线的默认预期。

两次失败保留而未计通过：首轮新观察器将 Call 的 Node.start（左括号）误作函数名位置，改用同 owner 的 Value.origin；C3200 的 Source 和先验未变。首次综合运行完成 644 条命令后，第二个变体专项重复创建顶层 union-cleanup-witness 目录而触发 WinError 183，没有完成后续验收。随后只修正见证消费者的目录参数及所属专项下的命名空间，以新目录从头重跑得到表中综合终态。新直接专项后仅改接线、原工厂预期、这两处验收目录和本页说明；Cappu 生产源码未再修改。各报告保留实际输入快照，没有将不同快照称为完全相同。

专项后仅更新本页状态和证据，再运行最终核心。Stage 0 release 仍为 `14e400991d0b511acab8e087d30e9c6f3afa1d2a49556526ba85584092bb386b`，bootstrap tree 未变；本单元未修改 Rust、Coq、语言规范或用户执行后端，未运行当前头 Full。最终 Checked 已不再统一关闭匹配能力流；匹配 Actions、可观察析构 / Trap、用户 match C11、借用匹配及未采纳的产值规则仍分别待实现与验收。


## 匹配共用计划输入的验收证据

2026-12-07，父提交 `a65d458` 加本单元快照接通 `evaluation_input::from_checked` 的匹配归一化。C3300–C3319 共 20 项：前 15 份 Source 逐字节复用能力专项成功输入，另复用嵌套 C2917 与 70 函数 C3128，新增无 match、负标签 / 反序臂及通配共用 / 遮蔽臂对照。先验分别在各自首次观察前固定；最初 17 项的全部 Source 和预期从首次运行起保持，仅在末尾追加三项。扩展清单首次运行 SHA-256 `a3efee5a955b052f2e12bae538516e5140fecd49631e0186c40dea5ed3ee8feb`，原 17 项 SHA `bc7b32c4eb0f9077c3170fad7622ae11cead0b5eb6cc67ed0949bba68b2addcd` 留存用于逐项比对。

| 报告编号 | 命令数 | SHA-256 |
| --- | --- | --- |
| a4c-match-evaluation-input-extended-integrated | 112 | 1474af94e419512601fb87bfa1d2be80a9b98db79bf832c2e1a6f6db9f15e7e5 |
| a4c-match-evaluation-input-plan-regression | 165 | 6de62ea60d1f0ab886d6242e9bc6409108cab1342539473abb1de143b220e917 |
| a4c-match-evaluation-input-lf | 53 | 1cefdcb25792fa6ee13089d5ecdebb3ba77f8b1963c94c5df57c1169cd25df71 |

三报告各记录 554 项输入，330 条命令日志 / 退出码逐项核对。集成入口同时完成原 29 项能力判定 / 12 项变异、新 20 项输入观察 / 13 项变异及四组实际 check / build owner 拒绝控制。新增消费者的 C / 复制二进制及 20 份 Source / 授权输入 / 输出两次共 124 项哈希复核；所有成功观察的 VM 与空 PATH 本机文件逐字节相同。输入记录保留原 Expression、Value、Match、Arm、Case、Scope、Place 和 Boundary 身份；每个完整 SourcePlace 路径逐步对照同 owner 的原 `place_step`，不连接已经完整的 parent 前缀，也不混读投影 / 能力 / union 路径。

先验核对真实 tag 字段、载荷完整能力、成员到首个覆盖臂的映射、实际可达性和正常后继；负标签保留绝对值 7 / negative=true，42 标签及源码反序臂保持其原映射。通配的两个 case 指向同一臂，后面的具名臂仍保留普通元数据但不可达。70 函数使用原 Source 与两亿 fuel，逐项查询所有匹配、臂、成员、位置及边界，没有用小观察表截断高编号。每次实际查询还检查旧 from_moves 的新增计数为零且原计划成功，以及无 match 的 Checked 仍可进入原资源计划。

旧计划回归完成 30 份手写序列、150 项输出变异、22 项原拒绝、十项 owner 控制及 1 / 120 / 300 函数的固定 fuel 对照；300 函数仍为 7,200 Actions、4,200 Core Steps、3,000 Boundary、39,000 状态。它在追加三份新输入前运行；此后只改清单和对应观察器，不改 Cappu 生产者、旧计划器或旧回归。最终集成报告与该回归的输入快照仅有这两个文件不同，没有把它们称作同一快照。旧完整能力专项清单 SHA `7fe1e943bdecb6a93ad68aaab6d8c9177af6fbb507d90856eae9370442145656` 也保持。

首轮失败保留：观察器要求旧共用计划器在源码第一个 match 处拒绝；C3310 对应的两个 match 在字节 420 / 499，而物理边界表先遇到 499，故实际 code9 的位置是 499。经独立原结果查询确认后，观察器按旧算法实际遍历的首个新边界核对 code9；20 份 Source 和已有语义先验没有为此改写。资源 Program 的明确 phase10/code10 关闭仍独立要求源码第一个 match 的位置。修正后的 17 项先通过，再补旧 from_moves 和三项覆盖，最终按表中扩展集成终态计为通过。

本单元仅扩展不可变计划输入和只读转发，没有修改 `evaluation_plan`、`resource_plan` 的关闭分支、Stage 0、Rust、Coq 或规范。匹配共用 Actions、可观察清理 / Trap 及用户 match C11 未实现；计划输入不能升级为 Checked 或资源 Program。专项结束后仅补本文及消费接口说明，再运行最终核心；未运行当前头 Full。

提交准备时 Git 的 LF 规范化提示暴露出清单原为 CRLF。最终统一为 LF，SHA-256 `851dbd2544fe9abb25a94b7d1e02d208fadb9c9534698bc67f626133526effb1`；逐项确认 JSON 值、全部 Source、授权、fuel 及语义预期完全不变。随后用最终 LF 清单重新运行 20 项 / 13 变异 / 四组 owner，表中的 `a4c-match-evaluation-input-lf` 通过；20 份观察输出与扩展前一轮逐字节相同。此后仅补本证据说明，再跑最终核心并核对提交 Git blob。旧报告的清单哈希仍保留原字节范围，不替换成新哈希。


## 合入 A4a 后的 A4c 重基复核

2026-12-07，A4b 先重基到已合入 A4a 的 main `e874b52`，新父为 `a7b5462`；本 A4c 随后从旧父 `3b9eedd` 顺序重基。整个 `compiler/` tree 与已交付 `2255278` 逐字节相同，保留全部清单与最终 LF 字节。冲突仅为工作计划的 A3 / A4 状态行，以及两段独立文档追加；保留当前已合入状态及双方证据，没有选择性丢掉源码或历史验收。

| 报告编号 | 命令数 | SHA-256 |
| --- | --- | --- |
| a4c-maine874-core | 10 | 432e85f1e4719c07430bd7cca2d5ad8c1a5670b8db272edcf6f3497a34aca62c |
| a4c-maine874-matching | 112 | 21edca1c54d70b225787f577648637aef5706e83357fb1e29fd3d0ddb9481dcc |

两报告各记录 555 项输入。核心六项及原 29 能力 / 12 变异、新 20 输入 / 13 变异 / 四组 owner 通过，日志 / 退出码与当前输入哈希逐一核对；20 份 VM / 空 PATH 实际本机观察也与 `2255278` 的最终 LF 运行逐字节相同。使用父工作树实际构建的 B8 Stage 0，SHA-256 `a492deb8c50ddf83599460de8364495e8067260cb324e186676b2ecc004d0ffc`；父与本分支的 bootstrap tree 相同（`67439a69d527080c27a51142f2df8030ecf391f2`），不是借用未合入 B10 的工具。本页此前 `14e400...` 证据仍保留其旧基线范围。

专项后只补本段再运行最终核心。当前头的完整 Full 和 B / C 精确头复审仍分别待完成；父 #46 的 Full 也不能代表本 A4c 已通过。没有修改匹配检查算法、计划输入实现、清理 / 执行或语言规范。

## 外层票据的匹配分支回归

2026-12-07，父提交 `aefe376` 加本单元快照，把 [B 车道复验提出的五个探针](https://github.com/akemimadoka/Cappu/pull/66#issuecomment-7477253170) 固定为 C3229–C3233。每份源码、授权、fuel、正常状态或错误位置均在本轮编译器观察前固定；原 C3200–C3228 的全部 Source、授权、fuel 和预期逐项保持不变。新清单 SHA-256 `69896558bb0c6369f1227899dfa0a4f5c3b5d6fcb77cf1a26d97d5f82216c90d`。

五例均在函数 `f(b: bool)` 中创建外层 `t=issue()`，再按未知条件令判别值为 Empty 或含独立新票据的 Ticket。Ticket 臂均先 `clear(x)` 处理自身载荷，其他行为如下：

| 场景 | 对外层票据的处理 | 固定裁决 |
| --- | --- | --- |
| C3229 | 只有 Ticket 臂 `clear(t)` | phase9/code2，在函数正常出口的原函数名 `f`（字节 363）拒绝 |
| C3230 | 两个正常臂均 `clear(t)` | 接受；保留两次 issue 的独立新建来源及五个调用身份 |
| C3231 | 只有 Ticket 臂 `clear(t)`，match 之后再 `clear(t)` | phase8/code1，在后一次调用读取 `t`（字节 525）拒绝 |
| C3232 | Ticket 臂直接 return，Empty 臂 `clear(t)` | phase9/code2，在原 return（字节 498）拒绝 |
| C3233 | Ticket 臂先 `clear(t)` 再 return，Empty 臂 `clear(t)` | 接受；返回边和继续边各自履行外层义务 |

正常出口的第一项当前在函数名处报告，尚不在 match 汇合点报告。这里固定现有定位；今后改善定位时须显式更新回归与理由，不能悄悄把拒绝位置迁移。三项拒绝均不产生成功观察文件；两项接受均继续要求共用计划在原 match token 以 phase10/code10 关闭。

专项报告 `a4c-outer-ticket-matching`：**passed**，122 条命令、555 项输入，SHA-256 `5ce4fc4e8cdab224eef249ec868f86c8d01d4cc36e2b48036a93b50491d32d39`。34 项能力检查 / 12 项输出变异，以及集成的 20 项匹配计划输入 / 13 项变异 / 四组 owner 拒绝控制全部完成；实际编译的检查程序在 VM 与复制后空 PATH 本机程序上一致。输入快照、全部命令日志 / 退出码及 Source / 授权输入 / 成功输出哈希已核对。本单元只扩充夹具、对应编号检查和本页说明，Cappu 生产算法不变；专项后只追加文档，提交前另运行核心检查。本报告不是 Full，也不证明用户 match 的 Actions、清理或代码生成已完成。

## 双端有限变体的原身份路由

本单元沿用 §3.5 及 D022 的条件身份规则，把条件输入到条件输出的显式逐叶归宿接入同一 Contracts / Checked。每个剩余输入仍须有合法归宿；同一个输入的多个输出只能位于同一个有限标签关系的互斥成员，多个输入共用一个输出仍须证明它们来自同一参数、同一实际子对象的不同互斥成员。共同存在的字段或不同参数不能合并。全类型及逐能力核销检查保持，不从函数私有体推断路由。裸 union 与嵌套多重选择保留既有范围边界；只有真正位于多成员 union 下的输出才是条件输出。普通输出（包括聚合内的叶和单成员包装）在输入缺席时也可由授权来源新建，但每个正常出口仍须存在该输出；输入存在时必须保留原身份及剩余能力。

**入口为空不承诺返回为空。** 路由只承诺入口存在时保持原身份；入口成员没有该资源时，实现可以授权签发新值并选择返回的非空成员。签名按公开输入 / 输出成员及剩余资源的互斥归宿判断哪些输出可能来自新建来源，为这些调用点另设 generative Origin；不把空输入或目前只返回空的私有函数体当作结果标签契约。确定存在且尚须转交的输入，如果全部公开归宿都位于返回值的同一个 union 中，则完整返回值只能选择其中某个有归宿的成员。

定义处仅在可能混合原身份 / 新建来源时枚举相关有限入口成员，分别检查正常出口。原 Leaf / Origin / Route 身份不随枚举重编号，调用 / 出口记录汇总其实际可达性。多个独立入口选择取有限组合，首版乘积上限 1,024，超过上限在原函数名处报告 phase9/code10 的范围边界。每个入口分支将未选成员标记为已证不存在；后来的移动、覆盖或核销不能建立这一事实。返回的新建来源只有在对应入口来源已证不存在时才可进入有原路由的叶，存在的入口仍须交还原身份和剩余能力。全部成员都须保留原资源、因而没有新建分支的完整变体，不增加入口枚举。

普通输出沿用相同的入口分情况和新建摘要：`return <- v.payload.live` 可在 live 入口返回原值，在 empty 入口返回授权 `issue()` 的新值。调用者根据摘要保留原来源或新建候选，不窥视被调函数体；已知非空实参仍只有原来源。`output_may_be_fresh` 从 Contracts 经 Moves 只读转发到 Checked，表示有路由的输出是否存在新建分支；无路由的普通输出仍使用原有无条件新建规则。两个独立可选输入分别选择来源，组合上限仍为 1,024。隐式条件路由继续不推断。

[条件输入与普通新输出夹具 C4500–C4519](../../compiler/fixtures/variants/conditional-fresh-output.json)分别验证直接分支、match 结果、普通聚合叶、已知 / 未知实参、不透明调用、完整覆盖及部分核销；拒绝替换存在的原身份、将移动当作缺席、借用另一份输入冒充归宿和核销应保留的能力；缺席入口也不能授权未获授权的新建来源。`python -m compiler.verify_conditional_fresh_output --cappu <Stage0> --output <隔离目录>` 对正常源码入口和显式分层入口运行同一组 VM / 本机查询，并接入资源流专项。这是静态 Contracts / Checked 验证，用户清理与执行仍按资源计划的范围限制单独验收。旧 C2627 / C3416 / C3422 保留原 Source 和 Stage 0 分类，普通输出的新建归宿预期随本次实现开放。

入口组合的规模回归 C3434–C3436 同时包含五个独立二成员入口（32 种组合）及八个未知布尔分支，每例固定一亿 fuel。正例保留全部五份原身份，反例只在全部入口均非空的最后一种组合替换第五份原身份或交换首尾身份，必须在原 return 以 phase9/code4 拒绝；不能只检查早期入口组合。该范围已由 `a4c-entry-scale-transfers` 专项通过 VM / 实际编译后空 PATH 本机对照，生产实现未变。

调用处组合原来源和摘要允许的新建候选，完整实参已证存在的资源不能被新来源替代；未知返回标签保持未知。`TagPredicate` 只描述同一物理对象的标签比较，保留真实字段 ID，不是闭合 union 或载荷初始化见证。部分载荷移出可以使初始化失效，但不能改变独立受保护的标签；能力层保留这项标签事实，Moves 的初始化 / 移动证明要求仍保持。Checked 对普通入口先运行能力流，条件入口则先要求成功的路径见证；因此载荷重读可能先以 phase9/code1 拒绝，并不保证总是先报告 Moves 的 phase8 诊断。它不从空槽反推空标签，也不给复制的旧标签或其他对象的标签额外权限。

[C3400–C3433](../../compiler/fixtures/variants/two-tagged-routes.json)固定 34 项，当前 19 项接受、15 项拒绝。覆盖原样返回、成员置换、不透明调用转发、pack / relay / unpack 的原身份回路、已知成员、空 / 非空可选成员、部分核销、原标签在部分移动后的保留，以及新票替换、重复 / 缺失路由、共存来源 / 归宿、单成员输出覆盖和未授权宿主。70 成员场景查询首项、第 36 项及第 70 项的独立原路由。额外反例要求“目前返回空”和“会新建资源”的两份同签名函数产生相同的调用者义务，且输入为空仍不能丢弃未知返回值；正例允许在空入口生成新资源，拒绝遗漏其他入口成员。11 个独立可选入口验证组合超限分类。

Source / 授权 / fuel 和各次新增 F0 观察的先验在观察前固定，Stage 0 的独立分类另记；原 C3418 的正常裁决未因首次失败而改成拒绝，另以 C3433 去掉未使用声明验证标签精度不依赖它。旧 C2522 / C2626 原 Source 保留，只开放其原 7/10 边界预期。Stage 0 的 E0002 或部分移动后 E3003 参考差异不被改写为规范禁止。

[专项](../../compiler/verify_variant_transfers.py)复用真实 Checked 观察器，核对正常状态、完整类型及归宿身份或原错误位置，并运行实际输出变异；解释器和复制后空 PATH 本机程序须一致。它经原条件输入专项接入资源流门槛，不重复注册 Full 门槛。私有新建来源表和结构标签记录不能伪造 Checked。验收证据见下节；不把静态通过当作用户变体的 Actions、清理或 C11 执行完成。

## 双端变体路由单元验收证据

2026-12-07，父提交 `22ab297` 加本实现快照完成双端有限变体的显式身份转交。C3400–C3433 共 34 项，17 接受 / 17 拒绝，最终清单 SHA-256 `251e691e72b6681355e04b2046c0c3cc6c5493c13c2a2068f795900be8c44d09`。全部最终 Source / 授权 / fuel 和裁决在本轮执行中保持，旧 C2522 / C2626 只开放双端路由的原范围拒绝，原 Source 不变。

| 报告 | 范围与结果 | SHA-256 |
| --- | --- | --- |
| a4c-two-tagged-indexed-inputs | 原 46 条件输入 / 70 来源探针及新 34 场景通过，357 命令 | d3b0584293f98e3bd2aa184209205b5dfbe761dcd52b25f61be6e23442b0d7c4 |
| a4c-two-tagged-indexed-routes | 原 44 输出路由 / 高编号探针及 10 组叶路由索引通过，233 命令 | 099c701b83185a3ee8b1202c8d2bc3e9dd4ed0a23c876acb27337fe0c3154949 |
| a4c-two-tagged-final-flow | 当前最终源码的完整 resource-flow 组件回归通过，2,042 命令 / 558 输入 | bc304f56df91ad2bd699be1777bcd9290a8de2811638a8d6afdbeb6cca804265 |

前两份报告对应成员状态启用范围收窄前的快照，保留原范围，不冒称与最后一份字节相同。最后一份从头重跑实际入口，包含原能力 / 移动和宿主控制、20 handoff、目标位宽双入口、30 共用计划 / 150 变异 / 10 owner 及 1 / 120 / 300 函数规模；还包含 33 局部 union、32 变体输出、40 构造 / 一探针、48 精化 / 两探针、34 标签能力 / 一探针、44 输出路由 / 一探针、46 条件输入 / 一探针、18 变体计划、34 匹配能力及 20 匹配计划输入。新双端单元的 1,734 项字段变异、68 项严格协议控制和两类实际 check / build owner 拒绝均通过；原有变异与 owner 控制保持。每组实际编译的 Cappu 查询程序在 VM 和复制后空 PATH 本机对照中一致，JSON 按严格协议比较类型和值，产物各自保留文件哈希。

最终报告的 558 项记录输入（557 项源码 / 配置及一项调试产生的 gmon.out）、2,042 条命令日志 / 预期退出码已逐项核对；4,919 个留存文件实际求哈希，报告 1,946 处摘要均能对应实际仓库输入、工具或产物。本轮复用已合入 B10 的 Stage 0，SHA-256 `cd309ea7d6cb7ed95b6335ac334dc973aa64e4af38e48a63030254f7432475fd`；没有把它写成旧 B8 工作树的重新构建。专项之后只追加本证据，调试产物 gmon.out 归档到 build 中并从交付输入移除；它不参与 Cappu 模块加载或语义先验，原报告保留该项实际哈希。提交前另跑不含该产物的核心，并逐项对照实际 Git blob。

**失败与修正。** 初始 18 份原型曾通过其先验，但原型把入口为空推成出口为空，违反 §3.5 / D022，未提交即撤回这项推断。最终实现允许入口缺席时从授权来源产生新值；新增同签名 / 不同私有体对照、空输入仍不能丢弃未知结果、在空分支新建而在非空分支保持原身份等固定先验。C3418 的部分移动标签读取首次被过度保守地拒绝，保留原 Source / 正常裁决并接通原始物理标签谓词；C3433 另去掉未使用声明，防止支持精度依赖它。旧 C2522 / C2626 的范围控制与对应 Python 断言按本次开放更新。

两项燃料回归均保留原预算修复，没有反写为源码拒绝或提高预算：

- 新 C3426（70 个双端成员）在 `a4c-two-tagged-corrected-inputs` 耗尽原 5,000 万预算。GDB 在真实生成的本机程序中记录 72 次 `may_fresh` 调用的燃料差额：43,609,322 → 2,544,248；Contracts 整体为 45,688,104 → 4,623,030，路径和能力流对照分别保持 499,527 / 2,669,206。修复按真实输入成员一次分组，避免为每个成员重复扫描全部输入。调试使用宽预算测量完整函数，验收始终保持原 5,000 万；这些是本机燃料计数，不是 CPU 时间采样。gprof 未得到有效采样，未用作证据。
- `a4c-two-tagged-indexed-flow` 在原 seventy-case-composition 的 1 亿预算失败：所有闭合标签比较都启用额外成员快照，产生不必要的保存开销。最终只在匹配 / 双端路由或部分载荷后的原始标签比较需要时启用，闭合比较复用原路径见证。最终综合报告重新验证该原 Source / 预算及三份部分移动标签对照，均通过。

所有报告仍为组件专项，`complete_acceptance=false`，不代替整仓 Full、非作者复审或后续基线整合。匹配 Actions、用户资源清理与 C11 执行仍由 B 车道接续；本单元没有相应完成声明。

### 重基到 A4b `7bb1cd6` 后的范围确认

本单元从 `8c6e40c` 顺序重基到父 #46 的 `7bb1cd6`（main `6569ff4`），无冲突，得到验证快照 `8a8038e`。12 份资源 / 共用求值实现及双端路由的夹具、专项逐字节保持；父分支带入已合入的 B7 前端、A5.1 与所有权解析验收路径修复。使用实际构建的 B10 工具，SHA-256 仍为 `cd309ea7d6cb7ed95b6335ac334dc973aa64e4af38e48a63030254f7432475fd`，其 bootstrap tree `085c2c51599060c936cfd0b5448fd0acaa203c51` 与新父 / 本分支一致。

| 报告 | 新基线上的范围与结果 | SHA-256 |
| --- | --- | --- |
| a4c-parent7bb-core | 六项核心通过，10 命令 | 0482c435a303633445531037722c89097b3208024f399bf0cd65db263a5bf539 |
| a4c-parent7bb-inputs | 46 条件输入 / 一高编号探针、34 双端路由及两组变异 / 协议 / owner 控制通过，357 命令 | cdd458e205167f2daf803ea867c27ea1773819ac555bced4dd473cf5ff97d1c2 |
| a4c-parent7bb-matching | 34 匹配能力 / 12 变异及 20 匹配计划输入 / 13 变异 / 四组 owner 通过，122 命令 | e57cd772e6177e521bfad6c155fca9b82301cfb3a1604bc7e66b715fd0166d20 |

三份报告各记录 568 项输入，与该快照的实际 Git blob 及工作树逐项一致；全部命令日志 / 预期退出码、产物与摘要已核对。两项专项均实际编译并执行查询程序，对照 VM 与复制后空 PATH 本机结果。此前 2,042 命令的完整 resource-flow 组件报告保留重基前范围；本轮重基后没有重跑该整个组件或整仓 Full。专项之后只补本文并另跑最终核心，当前头 Full 及 B / C 新算法复审仍待完成。

## 资源与有限标签中的字节字面量

资源前端沿 L92 将 `b'…'` 固定为 `u8`，不再将其拼写送入十进制范围检查；普通整数仍按原上下文推断和检查上界。参数、返回、字段及未调用函数中的字节值均不能被改写为 `i32` / `u32` / `usize`；一元负号也不能把无符号字节变成负整数。节点种类和原始位置保持，通过同一 owner 的只读 `byte_literal` 使用公共词法解码器。

有限关系中的字节标签同样要求判别字段为 `u8`。原字符与十六进制 / 转义拼写按解码后的值检查标签唯一性、构造成员和分支精化；十进制 `65` 与 `b'A'` 表示相同标签值，但字节字面量的固定类型不能被其他判别类型隐式放宽。部分载荷移动后的原标签比较仍只精化同一物理存储，不恢复载荷读取权限。

[C3500–C3533](../../compiler/fixtures/variants/byte-literals.json) 在生产修复前冻结 34 份源码、授权、预算和独立预期（20 接受 / 14 拒绝）。[专项](../../compiler/verify_resource_bytes.py) 核对完整字节 token 跨度、固定类型、原种类、解码值、关系标签的值 / 符号 / 真实成员及错误位置，另含资源字段、兄弟字段移动、对称比较、补集分支、错误成员及部分载荷移动后的标签。它由原资源类型门槛调用；不新增语言规则，也不把编译检查程序的本机对照当作用户资源 C11 已实现。

首轮 C3530 的拒绝先验把位置误写为成员名 `b`（字节 202）。现有 C2307 及 `require_access(..., Value.origin)` 都在完整投影起点 `v` 报错，因此仅将该坐标改为 192，保留源码、phase8/code11、授权及预算，未修改生产定位规则。初始报告及清单摘要保留。观察器另一次失败来自 Python 变异控制给字符串加整数，修复观察器后未改 Cappu 源码或场景裁决。

2026-12-07，基于 `96ff14a` 的本单元快照完成以下专项。最终清单 SHA-256 `1a7580758c8bf2c6719054a1def6878a2dda01c126929716dde70074418e48a2`；原所有已跟踪夹具逐字节保持。

| 报告 | 范围与结果 | SHA-256 |
| --- | --- | --- |
| a4c-resource-bytes-integrated-typing | 原 33 资源类型 / 32 普通重叠及 26 变异 / 三协议 / 三 owner，加新 34 字节场景 / 1,652 变异通过，341 命令 | 29deda6806423a1fd265b8d47b05a70ef49cf7a4ed63c270fae251d00842c7da |
| a4c-resource-bytes-constructor-regression | 40 构造 / 一高编号探针、2,199 变异 / 82 协议 / 两 owner 通过，132 命令 | 257e051ac7db5057d716060df32b2253b4e65cc6ce27922dce0cbf6d7e0e3b19 |
| a4c-resource-bytes-refinement-regression | 48 精化 / 两探针、200 协议 / 一 owner 通过，259 命令 | 21e35098f0eeffd6e1be6ef93e07397866dea830b1312ef0f0510d0a2f93c298 |

三份报告各 571 项输入与实际工作树 / 暂存 Git blob 逐项一致；命令日志、预期退出码及共 670 处摘要已核对实际输入、工具或留存产物。查询程序实际经 C 编译器构建，VM 与复制后空 PATH 本机结果一致。使用已合入 B10 的同一工具（SHA-256 `cd309ea7d6cb7ed95b6335ac334dc973aa64e4af38e48a63030254f7432475fd`）。专项后只追加本证据并另跑最终核心；这些仍是组件验证，不是本 A4c 头的整仓 Full、用户资源执行或源语言翻译证明。
