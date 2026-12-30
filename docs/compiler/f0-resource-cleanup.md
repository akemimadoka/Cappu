# A4b 资源、部分移动与清理

状态：F0 已接通资源签名 / 绑定、完整及普通函数体类型、固定拥有契约、逐路径初始化 / 移动，以及当前单文件范围的原身份 / 逐能力流和显式宿主绑定检查，基于 [A4a](f0-aggregate-layout.md) 的普通聚合接口。检查入口产生私有 `resource_flow::Checked`，保留消费侧只读视图；清理 IR、资源布局和实际资源用户 C11 生成仍待接通。本文落实 [B04 / N04](f0-backend.md)，不代表整个 A4b 已冻结或实现。

## 规则与范围

裁决沿用 [M1](../bootstrap/m1.md)、[拥有摘要](../bootstrap/ownership.md)和[确定性清理](../bootstrap/destruction.md)，不新增语法。首批先验覆盖单一线性能力、拥有参数的核销 / 原身份保持、普通结构部分移动、单态 class 的自定义析构、正常退出与 Trap；第二批补充多能力跃迁、显式聚合路径摘要及分支 / 回边的输入义务。后续静态专项已补字段回填、逐字段状态与刚性入口身份合流；更完整清理交错仍需实际执行验收，不能把任一批局部通过当作 A4b 的最终退出条件。

Option / union 的活跃成员选择及清理属于 A4c；一般借用、多文件权限与公开接口按既有任务推进。自定义析构体的 `&mut self` 是 A4b 所需的最小接收者路径，不从中推定已支持一般引用返回。主线已有的堆 / 容器功能也不能直接算作 F0 已实现。

必须保留的实现约束：

- 同一资源的原身份及每项能力分别对应输入、核销或返回位置；资源总数相同不足以证明履约。调用者只用检查后的公开签名 / 摘要，未被调用的函数也必须检查。
- 普通结构按真实字段路径记录初始化状态；提升字段与显式嵌入路径指向同一位置。移出一叶不抹掉兄弟义务，部分对象不能被整体读取；分支和循环按实际位置汇合。
- 声明自定义析构的类型禁止非 Copy 字段部分移出，定义期须证明字段可清理；不能借析构体掩盖线性字段。移动状态和清理标记不改变源对象布局。
- 返回先把结果移交独立位置，再清理当前帧；局部与参数分别逆序，局部先于参数。零存储类型的析构效果仍执行。Trap 无展开，不开始后续清理。
- 在 Cappu 中构造检查后的能力 / 清理 IR，后端不得回看源码或调用 Rust 检查器代作裁决。未支持的范围须明确报告，不当作有效程序通过，也不当作语言静态拒绝。

## 首批固定场景

[C572–C595](../../compiler/fixtures/resource-cleanup/cases.json)在 F0 实现前固定源码、绑定、完整结果 / 资源账本或静态拒绝，以及独立事件预期。12 项正常返回、10 项静态拒绝、2 项算术 Trap。

| 场景 | 预期覆盖 |
| --- | --- |
| C572–C577 | 签发 / 核销、原身份转发、经转发核销；拒绝保留契约换票、遗漏义务和重复核销 |
| C578–C583 | 部分移动后保留兄弟身份与 Copy 叶；拒绝重读、整体移动、隐藏兄弟义务与提升 / 显式路径重复核销 |
| C584–C586 | 每轮局部资源各自核销、消费参数履约、未调用函数的遗漏义务 |
| C587–C589 | 局部逆序、遮蔽保留两个清理 owner、返回先移交再清理剩余字段 |
| C590–C592 | 自定义析构禁止部分移动、不能隐式丢弃线性字段、零存储本体仍执行 |
| C593–C595 | 表达式 Trap 不启动清理、本体 Trap 不继续清理、局部先于逆序参数 |

## 参考预检

    python compiler/verify_resource_reference.py --cappu <stage-0-executable> --output build/verification/a4b-reference

预检逐项检查固定 oracle，并对接受源码使用真实 C11 编译器生成、复制和在空 PATH 下执行 Stage 0 二进制。正常输出比对完整 JSON，包括资源身份、已核销能力与选择计数；stderr 的 `observe` 事件须严格同序、同次数，Trap 另核对诊断类别和源位置。拒绝项须在 check / build 都拒绝且无输出 C / 二进制。超时、工具缺失和资源限额不能替代静态拒绝。

报告始终标记 `mode=seed-only`、`f0_resource_verified=false`、`complete_acceptance=false`。它验证预期与参考实现的关系，不验证 F0，也不是 A4b 的生产门槛。真正的 F0 门槛还需实际 Cappu emitter 生成用户程序及其原生执行、检查后清理计划的独立核对、负控制和 owner 边界。

2026-12-04，首轮 `a4b-seed-final` 通过 24 项：12 正常返回、10 静态拒绝、2 算术 Trap；14 个生成的参考用户程序实际编译并在空 PATH 下执行。66 条命令、431 份仓库输入及每项源码 / C / 二进制哈希核对无差异，报告 SHA-256 为 `646bde02fe7fe48b74dec3aa1b78c3ded29f60d1826127f53cf79abf8802eb13`。`a4b-seed-core` 五项核心通过（含 8 项新损坏输出控制），SHA-256 为 `1a4638e79e8ccd9605d309fec5eabaa1b5098599a388eff21f559193c19e662a`。两份报告对应基于 A4a `400109b` 的未提交输入快照，之后仅追加本证据段。非作者复审仍待完成；没有运行本分支 Full，也未验证 F0 资源生成。

随后自查补强 C594：原场景没有待清理成员或更早局部，不能充分验证 Trap 后停止清理；现在 Bomb 拥有 Note(1)，同时保留更早的 Note(2)，本体输出 9 后 Trap，固定预期仍仅 `[9]`。`a4b-pending-cleanup` 重新通过 24 项参考预检，报告 SHA-256 为 `0e02541533f3af02b241fc98ba1e89772598b19dea54bec9536a7cc0e303bb65`；`a4b-pending-core` 五项核心通过，SHA-256 为 `3d698b9324ed9bfce82d008dfe96afe4539567d5b685682a86752f6d14143784`。本次仍是提交前输入快照，之后只补本文证据；旧报告保留其原有覆盖范围。

## 逐能力与公开归宿先验

[C708–C723](../../compiler/fixtures/resource-cleanup/flow.json) 在 F0 能力流实现前补充 16 个固定源码、完整结果 / 身份 / 逐能力日志和静态拒绝：8 正常返回、8 拒绝。覆盖部分核销后返回原对象、无能力空壳、遗漏剩余能力、重复使用、同总数换票、死路径无能力效果、公开摘要的两叶精确路由及交换反例、两臂核销、遗漏分支、循环输入回边与每轮新局部，另用反序声明的 70 项能力核对全部日志。Option 和一般借用不在本批范围。

    python compiler/verify_resource_reference.py --suite flow --cappu <stage-0-executable> --output build/verification/a4b-flow-reference

默认 `--suite seed` 仍只运行原 C572–C595；报告记录所选 suite 及对应清单 SHA。两套预检都保持 `mode=seed-only`、`f0_resource_verified=false`、`complete_acceptance=false`，不接通 F0 类型 / 能力裁决。五项新增 Python 控制拒绝以整体核销冒充部分核销、交换叶核销顺序、丢失 / 重复第 70 项能力、跨迭代重复身份，以及把静态类型 / 汇合拒绝冒充范围不支持。

2026-12-04，`a4b-flow-reference-final` 的 16 项及 8 个实际生成、复制并在空 PATH 执行的参考二进制通过；44 命令、443 输入、32 项源码 / C / 二进制哈希一致，报告 SHA-256 `2d9d819c20f8ab7c5b18496df8fd9851b996c311e987dd7eea5efda0a7323e98`。默认 24 项由 `a4b-flow-reference-seed-regression` 重跑通过（14 个实际参考二进制、66 命令、52 产物哈希一致），SHA `5ace99c2e35c84aa34abfe2c3d166149ac3b7c4ed61f090499eae8b71e868370`；核心五项 / 编译器 104 控制通过，`a4b-flow-reference-final-core` SHA `f82ad167b9eac3b9d6888b004013f9f43b26563c021bff540e86cb94d0aef12a`。上述报告对应提交前输入，此后仅补本文。

初轮 C719 固定为静态拒绝，但把具体诊断预期误写为作用域出口 E3002；实际先在分支汇合报告 E3003（两臂核销义务不一致）。保留失败报告，按既有汇合裁决修正诊断代码后重新执行；没有改成接受、范围不支持或修改 Stage 0。新先验的独立复审待完成，也没有当前分支 Full 声明。

## 清理执行先验

按 [#54](https://github.com/akemimadoka/Cappu/pull/54) 的分工，车道 B 在清理 IR 接口接通前，按 Stage 0 的[确定性清理](../bootstrap/destruction.md)冻结执行半部的预期。[C900–C915](../../compiler/fixtures/resource-cleanup/execution.json) 共 16 项：11 正常返回、2 Trap、3 拒绝。轨迹按规范 §2.3.1 手工推出，再与 Stage 0 解释器和原生二进制核对，不从输出反推。覆盖：

- 条件移出（单臂与两臂各移一字段）、部分移出后整值重赋值、循环每轮局部的部分移出；
- 嵌套成员逆序与嵌套部分移出、提前返回字段时先清理余项；
- `&&` 短路跳过或执行移动；
- 资源字段核销后其余成员照常清理；
- Trap 发生在条件移出之后或析构本体之中，两种情况都不再执行后续清理；
- 拒绝：自定义析构类型的字段移出（E3012）、条件移出后使用（E3001）、两臂核销不一致（E3003）。

    python compiler/verify_resource_reference.py --suite execution --cappu <stage-0-executable> --output build/verification/a4b-execution-reference

非 Copy 字段回填需要 Stage 0 的 B9（[#55](https://github.com/akemimadoka/Cappu/pull/55)），合入后在本 suite 之后续号补充。初稿把两臂核销不一致的预期写成作用域出口 E3002，与 C719 相同，实际在汇合处报 E3003；按汇合裁决修正后重新生成。

2026-12-05，`a4b-execution-reference` 的 16 项通过，其中 13 个参考二进制实际生成、复制并在空 PATH 下执行，共 49 条命令；报告 SHA-256 `0ad2baa824085efe9d736e647dc981a3fb7faeca99bb209ffd35e087765ad16d`。seed 与 flow 两套在同一构建上重跑通过，13 项验证器 Python 测试通过。报告保持 `mode=seed-only`、`f0_resource_verified=false`，不代表 F0 的清理已实现。

## 资源签名解析

[解析器](../../compiler/src/parser.cappu)接通空的 `linear concept C {}`、无泛型的 `extern fn` 声明，以及形参、返回、普通字段和局部类型注解后的有序 `+C` / `~C` 修饰。它保存每次类型出现的位置、每项修饰的运算符和名称原始 token，不把修饰折叠成字符串或丢弃。任意 concept 成员、用户析构体、摘要语义检查、一般类型应用与引用仍未在本单元接通；公开摘要的独立语法记录见下节。

带资源语法的 AST 观察格式为 `[3, old-six-arenas, declarations, fields, initializers, concepts, externals, type-uses, capabilities]`。concept 表保留 `linear` / `concept` / 名称三个 token；extern 表保留关键字位置与函数身份；类型出现表引用独立的修饰范围。extern 使用空块占位，只有 extern 表说明它是外部声明，不能将其视作有普通空函数体的定义。旧标量六表和普通聚合版本 2 的格式保持原样。

在资源语义接通之前，[类型 / 布局入口](../../compiler/src/types.cappu)于第一处资源语法报告 phase 1 / code 10，不建立可以进入绑定或后端的 Program。经绑定层编码后，标量和聚合 C11 驱动均返回 stage 3 / code 74，不创建输出。这同样覆盖只有形参、返回或局部注解含能力修饰的程序，不能因没有线性声明而漏掉修饰。

[C596–C617](../../compiler/fixtures/resource-cleanup/parser.json)固定 11 项解析接受和 11 项语法失败的源码及独立树 / 诊断位置；解析接受不表示能力、类型或名称已经合法。[专项](../../compiler/verify_resource_parser.py)比较 Cappu VM 与实际原生解析器的完整 AST，核对原始位置、extern 身份、类型出现归属、修饰顺序、范围和未引用记录；能力名称、concept 名称 / 关键字及 extern 函数名称都另有固定位置预期，不能用其他出现位置的同名 token 代替。八项实际 AST 变异与九项纯 Python 损坏控制拒绝修饰擦除或错接。另对四类资源入口逐项执行 VM / 原生标量及聚合生成器，验证拒绝发生在 C 生成之前。

    python compiler/verify_resource_parser.py --cappu <stage-0-executable> --output build/verification/a4b-parser

2026-12-04，`a4b-parser-final` 的 22 项、5 个实际 AST 变异和 8 组双端语义拒绝控制通过；67 条命令、434 份仓库输入、解析器与两个生成驱动的 C / 二进制、源码及 AST 哈希已复核，报告 SHA-256 为 `5ceb43ebd6b0d4327c4e69292fc3f30519a47a2c75f05250b748c57e022963bd`。`a4b-parser-final-core` 五项核心通过（编译器共 82 项纯 Python 控制），SHA-256 为 `a31b95f1c02aed49be6fa1b5b84b6a1bcdc093e6f7f45a73b95a12c3daec80f0`。

相同 Cappu 生产源码的普通聚合回归另通过：`a4b-parser-aggregate-regression` 的 35 项 AST / 原拒绝边界，报告 SHA-256 为 `596a17f4da9e059c9ad169a74e76946e167262cb2220b1ec7e60a6a46c3625d5`；`a4b-parser-native-regression` 的 158 项与 13 个边界控制，141 个生成用户程序实际编译并在空 PATH 执行，785 条命令及场景产物哈希复核，SHA-256 为 `45effb3c5a2e1e41477a483ac478735a37df173927ccdc27d21316cfd66a4333`。这两轮之后仅为新解析专项增加驱动产物哈希记录，未改 Cappu 源码或旧验收器；更新后的新专项及核心即上述 final 报告。报告均对应提交前输入快照，之后只追加本证据段。首批先验场景的复审已覆盖 `8b2ff05` / `34237be`，本次解析生产增量仍待非作者复审；没有本分支的 Full 通过结果，资源语义与清理仍未实现。

非作者对 `579d743` 的独立复验发现 P2 验收缺口：将 C598 中 `+Live` 的名称 token 替换为后面 `~Live` 的同名 token，旧检查只比较名称内容和运算符位置，因此仍通过。现已固定能力名称、concept 名称 / 关键字及 extern 函数名称的原始位置，并增加三项同类错接变异和一项纯 Python 回归；Cappu 生产源码未改。`a4b-parser-token-origins` 的 22 项、8 个实际变异与原 8 组双端语义拒绝控制通过，67 命令、434 份输入核对，报告 SHA-256 为 `87ceb04cf4f97cc4dd6b03f5a1a4f124d6f6612d116f2afbab2e8c096f986740`；`a4b-parser-origins-core` 五项核心通过（编译器 83 项控制），SHA-256 为 `314fe29bdfb93e35b86c3faf26351e14d18b763a0bc1b247c6e61b9bb4805a34`。本轮提交前快照之后仅追加此证据段；修复增量仍待独立复验。旧报告只保留其原控制范围，不代表这个错接反例已被拒绝。

独立复审随后在干净克隆对精确头 `cf47e44c816f3c094ae144a86ba76f4d6aa8c440` 关闭 P2，未发现剩余阻断问题：同一坏 C598 精确拒绝，原正常 AST 及 11 份成功观察保持原样；独立 22 项解析、8 个实际变异、8 组双端语义拒绝、9 项 Python 控制通过，434 输入、67 命令及产物哈希核对无差异。另 6 个实际原生探针覆盖旧六表 / v2、仅 extern、仅字段能力、多位置修饰和注释间隔，对资源探针执行两个原生后端的拒绝边界。报告 `review46-parser-cf47e44` SHA-256 为 `eade5b7ccf642ec3b85b7004cf5d5b45e0b21a985c9832cdd2846bcf22ad94e6`，复审汇总为 `7abd823ae00f8967dd1bb0a116be70be6026846e987a464f9c373993411d613e`。结论已署名发布于 [PR #46](https://github.com/akemimadoka/Cappu/pull/46)；本段仅记录这些精确快照，不把文档后的新提交写成已经独立执行过的快照。Full、资源语义及清理仍未完成。

## 公开拥有摘要语法

[解析器](../../compiler/src/parser.cappu) 已接通既有 `ensures ownership { ... }`：在普通函数体或 extern 分号之前保存显式摘要，支持 `return.path <- input.path;`、存储根目标，以及 `consume input.path ~A ~B;`。路径记录根和有序字段 token；`Some` / `payload` 在此只作为路径段保存，不由解析成功推定 Option、堆存储或一般借用已实现。路径最多 128 段，超限为 parser code 6，语法缺项为 code 3。

即使摘要为空，也输出 AST 版本 4：在版本 3 的九项外层记录后追加 summary、clause、path、step、consume-capability 五个 arena，共十四项。summary 保留函数身份、ensures / ownership 原 token 和子句范围；子句保留 kind、起始 token、输入 / 可选输出路径、可选箭头 token 和核销范围。核销项独立于类型修饰 arena，不能把 `consume p ~A` 误当成某次类型出现。重复核销 / 路由保留原样，留待契约检查拒绝；本层不通过去重改变源码承诺。没有摘要时旧六表、版本 2 / 3 的格式不变。

新摘要还不能进入资源签名 / 类型检查：`resource_types::analyze` 在解析成功后、构建签名前，以首个 ensures 的位置报告 phase 2 / code 10，后续绑定 / 模型 / 普通类型入口转发这个范围不支持诊断。旧标量 / 聚合后端仍在首处资源语法报告 stage 3 / code 74，不创建 C。由此不会把尚未检查的摘要丢掉后，产生貌似契约已验证的 owner。

[C785–C808](../../compiler/fixtures/resource-cleanup/ownership-parser.json) 在实际查询前冻结 10 项解析成功的完整新增 arena / 既有语义树，以及 14 项语法错误和位置，覆盖两叶公开摘要、extern、存储目标、Some / payload、多函数身份、重复承诺的保真、注释间隔、70 项核销和深度边界。[专项](../../compiler/verify_ownership_parser.py) 对新五表直接逐标量比较原始 token、发生位置、引用和空范围，不只比较名称；十二项实际 AST 变异和四项 Python 控制防止擦除或错接。对十项成功语法分别执行 VM / 原生的旧标量后端、聚合后端及新资源类型入口，核对三十组拒绝边界。

    python compiler/verify_ownership_parser.py --cappu <stage-0-executable> --output build/verification/a4b-ownership-parser

`a4b-ownership-parser-first` 的 24 场景 / 12 变异 / 30 组语义拒绝控制通过，VM 与实际编译、复制后空 PATH 执行的原生 AST 字节一致；116 命令、454 输入和 42 项源码 / AST / C / 二进制哈希一致，报告 SHA-256 `b65de742db9e1d68c1512a5f6016ab4f8e19b7c1dc87dea06cf55d07200ab1fc`。`a4b-ownership-parser-core` 五项核心及 123 Python 控制通过，SHA `b989c09d5b34881106510d84623e6c9c7bd8f9cad6e67ae7c8e527a6011f12f4`。旧资源解析 22 场景 / 8 变异 / 8 拒绝组回归 `a4b-ownership-resource-parser-regression` 通过（67 命令、39 产物哈希），SHA `357ce55f52220725cb08c8a91129020cb5fc9a1d6bff62cc0d16a5fe1827dcce`；普通类型 33 新 / 32 重叠、26 变异 / 3 协议 / 3 owner 的回归 `a4b-ownership-typing-regression` 通过（142 命令、69 产物哈希），SHA `f1ba43c5dabb9ebea6e878afdb8c2fda73f3ea85d05a0080cac792e6094eeea6`。

另在实际 C716 / C717 两份多叶源码上独立固定全部新增摘要 token / 范围，四次 VM / 原生解析与固定表一致，既有 AST 引用结构验证通过；资源类型入口在两端均明确 phase 2 / code 10。额外原生探针接受 128 段，C807 则在两端拒绝 129 段。这只验证摘要语法与关闭边界，不比较 C716 / C717 的资源语义；原 Stage 0-only 裁决保持其原范围。额外记录 `ownership-flow-probes-r2` SHA `dbc0e95afbf7d7f60b97410aaffbac5497353c622240bfc78a16d3289424bb41`。四份报告的输入 / 命令 / 产物及额外记录统一审计 SHA `97b5d806e3a0c762766e03a514305eda7acc2de01c8571a71fac090612321385`；报告对应最终生产 / 验收快照，此后仅补本文、索引及状态。

此单元只设置 `syntax_verified=true`，`ownership_contracts_verified`、`capability_flow_verified` 和 `complete_acceptance` 为 false。显式 / 隐式归宿解析、逐叶逐能力守恒、函数体出口和调用应用仍待实现；当前分支 Full 待完成。

非作者在干净克隆对精确语法头 `91f6dcc8f51653dcaf3a36415a75526aca9d7504` 的复审通过，未发现新增 P1 / P2。24 / 12 变异 / 30 组拒绝、核心五项及 123 Python 控制独立通过；从源码独立核对全部十份接受表的五个 arena，另有 37 场景 / 74 次 VM / 原生（9 新接受、19 拒绝和三种旧格式各三份抽样）、936 个实际新增元数据标量叶逐项变异及 24 次额外语义拒绝全部通过。两条各 128 段路径也可同时接受，路径限额没有误用为全局计数。每份报告的 454 输入逐项对照精确 Git blob / 工作区，116 / 9 命令日志及退出状态完整，52 产物哈希一致（含两端共 20 份 AST 输出），克隆干净。独立专项 SHA `97c0a1060c12801e949fab53dc43e7bf78b941a50c55b99154d0159f71c4f623`、核心 `2a3fae1367166315dc9b0aacd9d05a5e56ba24f2fc985e89020f86f0b0742edb`、统一审计 `49e0b71b165e810a636c121dfe068a48516fd717a5807ce53369a0115a7af6e0`。这仅关闭精确语法单元的复审，不扩大为类型、契约或能力流通过，也未执行 Full。

## 资源签名的声明身份检查

[resource_types.cappu](../../compiler/src/resource_types.cappu) 的 `analyze(Source)` 产生私有的 `Signatures` owner，同时保留源文本和 AST。它不是布局 / 类型 / 函数体均已检查的 `Program`，不能交给标量或聚合后端。显式类型出现包括字段、参数、返回以及局部注解；省略返回仍表示 void，但观察表保留“省略”与“显式 void”的源码区别。

该阶段在单文件范围内建立统一类型层名称空间，拒绝 struct / class / 线性 concept 之间的重名、保留类型名和保留关键字；函数 / 值名称另行解析，可与 concept 同拼写。函数、参数和字段分别去重。先收集全部类型层声明再解析使用，允许前向引用；类型位置不能使用裸线性 concept，能力位置不能使用具体类型。struct / class 引用保留同一 owner 的声明索引，本阶段不完成透明形状等价、布局、字段可见性或初始化检查。

每次 `+C` / `~C` 出现都解析到该 owner 的 concept 身份，保留运算符、名称、原位置及源码顺序。重复项即使一项为保持、一项为核销也拒绝；`~C` 只允许拥有参数。消费标记描述待验证的函数契约，不证明本体已经核销，也不签发任何能力。本单元首先支持空名义资源类上的能力；带字段类或结构别名上的能力项、尚未支持的标量值类型报告 code 10 的范围边界，不将它们定义成全语言非法。

检查后的函数表保留参数类型出现索引、显式返回位置、原始 body 身份及 extern 标记；外部声明不提供函数体，也不因函数名称获得签发 / 核销权限。宿主绑定真实性及模块原语授权仍需各自的后续阶段。现有 `types::Program` 和 C11 入口对资源语法的拒绝保持原样，避免把这个声明检查结果当成函数体或资源守恒证明。

诊断 phase 0 复用解析错误；phase 1 是声明名称，phase 2 是显式类型出现。code 1 为重复项，2 为未知名称，3 为类别错误，4 为保留名称，6 为参数以外的核销修饰，7 为存储不足，10 为当前范围不支持；行列始终来自该 owner 的 Source。

[C647–C677](../../compiler/fixtures/resource-cleanup/signatures.json)固定 8 份完整表和 23 份诊断。预期在实际观察之前明确类型 / concept 声明身份、参数 / 字段 / 局部类型出现、能力保留 / 核销标记、extern 与原 token 位置。[专项](../../compiler/verify_resource_signatures.py)实际编译查询程序，在 VM 与空 PATH 原生环境中分别核对相同表；观察容量仅限制查询返回数据，不限制生产存储。六项实际表变异、七项 Python 控制验证身份、位置、核销、未引用行和观察容量边界。三个额外 owner 反例经真实 check / build 拒绝，防止 `Signatures` 进入任一后端或由 `parser::Ast` 冒充。

    python compiler/verify_resource_signatures.py --cappu <stage-0-executable> --output build/verification/a4b-signatures

`a4b-signatures-final` 的 31 场景 / 6 变异 / 3 组 owner 边界，以及固定 50000000 fuel 下的 70 个 concept、139 项能力出现宽表通过；宽表另用紧凑查询避免小观察容量截断，核对两端末项身份 69 与仅一项核销。76 条命令、438 输入、查询程序 / 宽表程序的 C 和二进制以及固定源码哈希复核无差异；报告 SHA-256 为 `de95050fb023824bdecc7e1d101f00c37364243551232182b2f33926ccb68c45`。`a4b-signatures-core` 五项核心通过，SHA-256 为 `b9e1abb97d466379704a291a7275debe015779faab5c88104f798314c1a3283e`。原 22 项资源解析、8 变异及两端语义拒绝控制也经 `a4b-signatures-parser-regression` 通过。报告对应提交前输入，之后只追加本文与索引 / 状态说明。

初次查询驱动的括号错误、以及将 Vec 直接作为入口结果返回导致的私有堆所有者拒绝，保留在失败报告中；改用有容量检查的固定观察表后通过。它们是新观察驱动问题，没有据此改动生产语言裁决。独立复审和当前分支 Full 尚未完成。报告仅设置 `signature_names_verified=true`、`function_bodies_verified=false`，不表示资源函数体、布局、清理 IR、用户程序生成或翻译保持性完成。

非作者对 `92dfd99` 的独立复审随后发现一项 P2 协议验收缺口：成功路径把 `error` 的 None 标签用普通 Python 字典相等比较，导致整数 `1` 被当成布尔 `true`。现改用严格 `protocol.exact`；同一实际 C648 输出的 `error.None=1` 变异必须拒绝，并新增有效对照及错误标签类型的 Python 回归。Cappu 生产源码未改。`a4b-signatures-strict-protocol` 重跑31场景、6表变异、1协议变异、3组owner边界及宽能力表通过，76命令、438输入、源码 / C / 二进制哈希复核无差异，报告SHA `c402aed95f0a21aee5197c0add595a72d87ea07b3ccef00ea720c0430e3a83af`；`a4b-signatures-strict-core` 五项核心通过（编译器91项控制），SHA `0d8eacd9e406008e73c8e50f6017beaaa74398c8542d9abf51227a03c52ab397`。提交前快照之后仅追加本证据段，修复增量待独立复验；旧报告不代表此协议坏输出已经被拒绝。

非作者随后在干净克隆对精确头 `7c663623ff00ad44f23987aa92d91d87b2ee20f4` 关闭 P2：同一旧有效输出通过，旧坏输出被精确拒绝为 `wrong signature result protocol`，8 项新 Python 控制通过；生产源码、清单和场景与 `92dfd99` 相同。修复复验报告SHA `33626475a11a5947259c03b7db004806ad79870e0219a7939eba68913394e49e`。原生产增量的独立31场景 / 6变异 / owner边界 / 宽表摘要及核心全部通过，438输入对照Git blob、76专项命令和36产物哈希一致，报告SHA `f6225c65f336c0fc08c6d2853c4d38bbd2c2e85658a1ed39ac08e8e4a96156a1`，核心 `6f36d6ca53d763a698620394342f9140569bcfb1258468e6110756d640063c1c`。额外扩大观察容量，逐项核对全部70个concept和139项能力的ID / 核销标记 / 原token位置，报告SHA `1dd3a5abc1f6016c61b51a78ec9e11145dd084330a6e80ef4cb5368e846f2cf3`；私有 source / ast / data 的6条真实check/build权限反例均拒绝且无输出，报告SHA `a74dc04feefb1b9d1091dbe8861991df06a0fc7a19eda812b1c9b5dae4b76b2e`。未发现剩余阻断问题，结论仅覆盖这两份精确快照，不包括本段之后的文档提交、函数体、布局或清理；没有本分支Full通过声明。

## 资源函数体名称绑定

[resource_bind.cappu](../../compiler/src/resource_bind.cappu) 的 `bind(Signatures)` / `analyze(Source)` 产生私有 `Bound` owner。它持有原签名、源文本、浅表达式表及绑定结果；签名 owner 新增的语法查询都是只读，表达式索引仍指向原 AST 出现位置。`Bound` 与现有标量 / 聚合 `Program` 分开，不能传入两个后端；单独的 `Signatures` 也不能冒充 `Bound`。

当前绑定规则沿用普通前端：

- 名称按布尔字面量、最内层局部、当前参数、全局函数解析；函数值名称空间与类型名称空间分开。局部初始化器先于新绑定，退出块时恢复外层；所有普通函数体均检查，包括未调用函数、死分支及短路右侧。extern 是没有待检查函数体的调用叶。
- 调用必须绑定到直接函数；对局部、参数或布尔值调用报错。每个静态 Name 表达式只绑定一次，重复调用分别记录依赖边。Kahn 遍历按旧升序扫描的轮次 / 声明序稳定输出，被调用者先于调用者；递归仍为当前范围不支持。
- 普通赋值与字段赋值都要求可变局部根，记录真实局部声明，不把参数或不可变绑定当作可写位置。投影目前只绑定根；字段类型、提升路径和移动是否合法须由下一阶段判定。
- 聚合构造记录真实声明索引、直接字段索引与原初始化表达式，要求字段完整、已知且不重复，保持源码初始化顺序。显式嵌入字段属于真实字段。这里的声明索引不是布局 ID；空 `Ticket{}` 只完成名称绑定，不构成签发线性能力的证明。

签名诊断保留原 phase 0 / 1 / 2；绑定诊断 phase 3 沿用 code 3（未知构造类型）、4（未绑定名称）、5（非函数调用）、6（调用环，范围不支持）、7（存储失败）、8（保留局部名）、9（不可写根）、12（当前未支持表达式）和 13（构造字段错误）。此阶段不裁决参数类型、返回路径、能力来源或履约，不生成资源用户程序。

[C678–C707](../../compiler/fixtures/resource-cleanup/binding.json) 预先固定 14 份绑定表与 16 份诊断，覆盖上述作用域、调用、赋值和构造身份边界。[专项](../../compiler/verify_resource_binding.py) 在 VM 与实际编译并复制到空 PATH 环境的原生查询程序中核对：名称 / 所属函数 / 声明位置、extern 与函数体身份、依赖排列、可写局部根、构造字段归属和参数源码顺序。固定观察表有显式容量拒绝，容量不是生产限制。12 项实际表变异、两项整数 None 标签变异与 8 项 Python 控制检查观察协议；三个 owner 反例都在真实 check / build 中以 E2001 拒绝且无 C / 二进制输出。

    python compiler/verify_resource_binding.py --cappu <stage-0-executable> --output build/verification/a4b-binding

2026-12-04，`a4b-binding-final` 的 30 场景、12 表变异、2 协议变异、3 组 owner 边界通过；另用紧凑查询在固定 50000000 fuel 下逐项核对 101 函数 / 100 调用的全部依赖顺序，VM / 原生均通过。74 命令、442 输入、固定源码与两套查询程序的 C / 二进制共 35 个产物哈希复核一致，报告 SHA-256 `23aeeef5946be8c787c1f35a8b09bdca168b57f830d9cb3994615cef619e5331`。`a4b-binding-signatures-regression` 重跑 31 签名场景、6 表变异、1 协议控制、3 组 owner 及 70 concept / 139 能力宽表通过，报告 SHA `873e1e353ba63827c201b6d3acaec638405493be6bdc3522fbee8e69ea443219`。`a4b-binding-core` 五项核心通过，含编译器 99 项 Python 控制，SHA `e77a30a31e5da511c286c604621193c993f64f82db95acffdb2cfa8bac213c2c`。报告对应提交前生产 / 验收输入，之后仅补本文、索引及状态行。

初轮查询将语法字段的零值误写成类型阶段字段形状，留下 `nonzero unused binding row` 失败报告；修正观察驱动后重验通过，没有据此改动生产裁决。当前报告仅标记 `body_names_bound=true`、`capability_flow_verified=false`、`complete_acceptance=false`；原生查询通过不代表 F0 已生成资源用户程序。独立复审与当前分支 Full 尚未完成。

非作者随后对精确头 `313770bbd0aa303002864a1cd7ef9c6051ca3b39` 的干净克隆复审发现一项 P2 验收缺口：真实 C679 输出的参数 `type_use` 或函数 `result_use` 改成 999、真实 C680 的整数 token 换成函数名后，旧查询核对仍会接受。生产绑定逻辑未发现新问题，但观察结果没有覆盖签名索引与非名称表达式，不能据旧报告宣称这些元数据已经保留。

现按源码与已说明的 arena 顺序独立补齐全部 14 个接受场景的函数名末位置、参数范围、参数 / 返回类型出现索引，以及每个浅表达式的 kind、token、子节点、参数范围和 origin；不从实际查询反向生成预期。核对保留严格整数 / 布尔区分，并新增真实 C679 / C680 / C695 表变异与 4 项 Python 回归。原两份有效输出仍接受，三份原坏输出均已拒绝；生产 Cappu 源码与清单未改。

`a4b-binding-metadata-final` 重跑 30 场景、34 表变异、3 协议控制、3 组 owner 边界与 101 函数依赖规模通过；74 命令、443 输入、35 项源码 / C / 二进制哈希复核一致，报告 SHA-256 `9a48b8f8b23ff906128e7fa7280a2c7cfbc2b0778a6564265d6dde3a0a89d676`。核心五项及编译器 108 项 Python 控制通过，`a4b-binding-metadata-core` SHA `e3d4cca30ac4459dce47a692ad3de74d7c511067e85df3e8efe37f5669c815e1`。报告对应提交前生产 / 验收输入，之后仅补本文；修复增量的非作者复验待完成，当前分支仍未通过 Full。

原 `313770b` 的其余独立复审通过 30 绑定场景、核心五项、31 签名 / 宽能力表回归，442 输入对照 Git blob、74 / 76 命令及 35 / 36 产物哈希一致；另有 14 组作用域 / 可写根双端探针、12 个固定随机 DAG 与独立稳定扫描顺序对照，以及私有 `Bound.signatures` / `data` 的四条真实 check / build 反例。绑定报告 SHA `b676c1e614c48d1280a7ec5597a61ce72c63fbd98c00cd32e4e57752746b5807`，核心 `935150173c93917a95453efaa04724edf602370419aeffd70599d5cc122d5705`，签名 `39d4ab7b2b4c60b2c4ae9e4c03222e53bfebb11e09a6beba4809fff145157899`；作用域 `1d2f75f23a6cac195da72271242ac4293633c3ee665c41a900aa140fc3100b53`，DAG `c91b2134a034e8d05e23d4b389f6e31df2a255c48b618218d710f5adba36da9b`。这些结果不关闭上段验收缺口，也不覆盖能力流、清理或用户资源程序生成。

非作者随后在新的干净克隆对精确头 `5b0de35bc39c1071559b86b8bca706d8d6c010c6` 关闭此 P2：原两份有效输出通过、原三份坏输出均拒绝；独立核对 14 份接受 fixture 的源码 token、签名 / 类型出现顺序与浅 arena，并对实际原生输出的函数 / 参数 / 表达式全部标量叶逐项施加 871 项变异，全部拒绝。30 绑定场景 / 34 表变异 / 3 协议 / 3 owner / 101 函数规模、核心五项 / 108 Python 控制，以及新增 16 项 flow 先验全部独立通过。三份报告各自 443 输入对照精确 Git blob 和工作区、74 / 9 / 44 命令及 35 / 0 / 32 产物哈希一致，克隆干净。绑定报告 SHA `5f677154eea89ea70ebe0895b87e3ddd46d4d180ac181de715d06920da1fae16`，核心 `5e98549b89cdceae44b01bca6102da2e12162f067f7905d050d54d9e7668a824`，flow `dcb060f6113894579bfa65e930bf98cb8b7c8826755f01432d25ee34b6ad5d49`；独立元数据审计 `ff5fc96edec15bcf1a1502e6a015531a57c15798a80a5ab9c05894f82bd2c2cd`。未发现该修复新增的 P1 / P2；结论只覆盖精确修复快照，未执行 Full，也未扩展到能力流、清理或 F0 用户资源程序生成。

## 完整资源类型身份图

[resource_model.cappu](../../compiler/src/resource_model.cappu) 消费 `Bound`，产生私有 `Types` owner，保留原绑定 / 签名 / 源码。它先沿声明字段依赖处理有限类型图，再为每个显式类型出现解析完整类型 ID；不检查函数体表达式，也不具有可执行 IR。所有 ID 只在该 owner 中有效，不能用声明序号、其他 owner 的 ID 或 `Types` 冒充任一旧后端的 `Program`。

- 透明结构以字段名称、完整字段类型、顺序与嵌入标记确定身份；字段的能力集合不同就不能合并。名义 class 按声明身份分开，空结构不等于 `void`。函数值名称继续与类型名称分离。
- 能力集合以同一 owner 中的 concept 声明 ID 排序并驻留，没有机器字位掩码；源修饰顺序、原 token 与参数核销标记仍保留在原签名中。`Ticket ~A +B` 的入口完整类型与 `Ticket +A +B` 相同，`~A` 是调用义务而不是“已经核销”的存储类型。排序不签发、核销或复制能力。
- 在当前没有自定义析构的声明范围，struct 的 `copyable` / `discardable` 分别按全部成员组合；名义 class 默认不可复制，但无未决能力且成员均可清理时可丢弃。带线性能力的完整类型不能复制或隐式丢弃；核销后的无能力空壳仍是不可复制的同一名义基底。这些标记不代替逐值初始化 / 移动和清理计划。
- 真实字段和提升投影保留路径；不把普通嵌套字段自动提升，提升冲突拒绝。递归拥有声明报 phase 4 / code 3，非法嵌入报 code 4，提升冲突报 code 6；存储失败报 code 7。嵌入名义类及带字段 class 上的能力仍明确报告当前范围不支持，前者为 phase 4 / code 10，后者沿用签名阶段 phase 2 / code 10。其他解析 / 签名 / 绑定诊断保持原阶段。

空资源 class 标记 `opaque=true`，不从空字段推定其运行时票据表示为零字节。此图不输出大小、对齐或偏移，普通数据布局仍沿 A4a，资源执行表示、布局溢出检查与清理须后续接通。图中有限的共享声明可以在此阶段接受而在后续物理布局阶段因目标大小溢出被拒绝；图解析成功不代表目标存储布局合法。自定义 drop、公开拥有摘要、引用 / 容器和 Option 尚未由此模块扩展。A4c 后续已接通 [union 完整成员模型](f0-variants.md#含完整成员能力的-union-类型图)、普通 BodyTypes / Prepared 及独立成员状态分析；普通 / 局部 union 和新建条件输出已能进入原身份 / 能力检查后 Checked，公开原身份 union 归宿仍为明确范围边界，清理 / 用户资源代码生成未由此接通。

[C724–C751](../../compiler/fixtures/resource-cleanup/model.json) 在实际查询之前独立写出 20 份完整类型图与 8 份阶段 / code / 位置预期，包含名义 / 透明身份、能力集合次序与差异、可复制 / 可丢弃资格、真实投影、前向 / 重复依赖、循环、显式不支持以及 70 项能力。[专项](../../compiler/verify_resource_model.py) 严格逐字段核对完整表，不做会擦掉元数据的归一化；固定查询容量不足会显式拒绝，不限制生产类型图。九项实际表变异、一项协议变异、五项 Python 控制及三个真实 check / build owner 反例核对验收边界。

    python compiler/verify_resource_model.py --cappu <stage-0-executable> --output build/verification/a4b-model

`a4b-model-final` 的 28 项在 VM 与实际编译、复制后空 PATH 的原生查询程序中通过；另以紧凑查询在固定 50000000 fuel 下逐项核对 100 层共享 DAG（107 类型、199 字段 / 类型出现），保持图结构，不展开成值的全部叶子。70 命令、447 输入与 33 项固定源码 / C / 二进制哈希一致，报告 SHA-256 `623fcaedbe90fb79241bf1eb989b4456cedbc114b645771829db6421196aad82`。`a4b-model-final-core` 五项核心及编译器 113 项控制通过，SHA `6071b7c706b8a8e1ddae9e884e6e65a3b109b0c3aad4ad24bef1470ad449876b`。报告对应提交前生产 / 验收输入，此后只补本文、索引与状态。

`a4b-model-binding-regression` 对相同生产源码重跑 30 绑定 / 34 变异 / 3 协议 / 3 owner / 101 函数规模通过，SHA `2ce4c6969362742392d59fd683a835bffd63596c57997644db23ae7ae6dc6034`；它发生在 C749 预期和新 DAG 观察驱动调整之前，不覆盖这两项验收输入的最终版本。初轮 C749 已固定为拒绝，但误写成类型图阶段；实际解析器更早因 struct 不接受字段访问修饰而在相同字节报 phase 0 / code 3。保留失败报告，修正阶段 / code 后全专项重跑，没有修改生产裁决或将拒绝改为接受。

当前报告仅设置 `complete_type_identities=true`，`function_bodies_verified`、`capability_flow_verified`、`physical_layout_verified` 与 `complete_acceptance` 均为 false。原生查询不是 F0 生成的资源用户程序。

非作者在干净克隆对精确模型提交 `40a7da529d41f0d7064d4c58300d6c0c2d095ae2` 的复审通过，未发现新增 P1 / P2：独立核对 20 份完整类型图及全部 70 项能力，额外 18 项接受 / 3 项拒绝在 VM 和原生中一致，四次私有字段 check / build 访问均拒绝且没有 C / 二进制。28 模型 / 9 变异 / 1 协议 / 3 owner / 100 层 DAG、核心五项及 113 Python 控制通过，447 输入逐项对照 Git blob 与工作区、70 / 9 命令日志与 33 产物哈希一致。模型报告 SHA `3b9ee7164f7128aca90f5a7b83f930c79edf578261d74f4a3a2e4d18ea446052`、核心 `f1e4a8750b26b25bd7cae21d9122296ba37a73acb391ad66ae6eb428c55c3d04`，独立审计 `872adce3b12734d8bd12024fa5a5c4e55943511326f1c43b9dc0a729daa5c31d`。这只关闭模型快照的复审，不覆盖下述新增类型检查源码，也没有当前分支 Full 声明。

## 普通函数体类型

[resource_typed.cappu](../../compiler/src/resource_typed.cappu) 消费完整 `Types` 并产生独立私有 `BodyTypes` owner，保留类型图、绑定、签名与源码。它按完整类型 ID 检查参数 / 返回 / 调用、局部注解、构造字段与真实投影，沿用普通整数、运算符、局部固定类型和控制流返回规则；extern 没有源码函数体，不要求它具有普通函数的返回语句。只支持当前 64 位目标，32 位查询明确拒绝。

`Ticket ~A +B` 参数的完整入口类型仍是 `Ticket +A +B`，不能因为核销标记把入口参数提前变成 `Ticket +B`；少能力、多能力、名义类不同或用普通构造冒充带能力值都在类型层拒绝。构造器初始器把透明别名的源字段映射到规范字段身份，提升投影保留真实路径。`let` 的类型在声明处固定，后面的 `u8` 参数不能反向把已固定为 `i32` 的局部改型。未调用函数、死分支、短路右侧及返回后的源码仍检查普通类型；返回可达性只使用已有的语法布尔知识。

本层不证明资源身份保持、能力核销、路径初始化 / 移动、清理、摘要或物理布局，也不产生可执行步骤。C763 特意保留“拥有参数未返回、另发新票返回”的类型正确程序：它可以得到 `BodyTypes`，后续能力 / 身份检查必须拒绝，不能把本阶段成功算作用户程序语义通过。`BodyTypes` 不能传给任一旧 C11 后端，不能从 `Types` 直接转换；以后仍须增加能力检查后的独立 owner / IR。

[C752–C784](../../compiler/fixtures/resource-cleanup/typing.json) 固定 13 份完整表和 20 份阶段 / code / 位置拒绝预期，包括部分核销签名的完整入口、70 项能力、别名字段、提升路径和上述身份反例。[专项](../../compiler/verify_resource_typing.py) 对节点、局部、投影、构造器、初始器、路径、源 origin 和目标位宽逐字段比较，包含节点的绑定 ID、scope、范围和参数区间；容量不足显式报错，未用会丢元数据的归一化比较新表。另重跑 C481–C512 的 32 个既有普通聚合语义预期，只按原专项约定把投影按节点排序，并对应新的诊断阶段，不改旧 fixture。

    python compiler/verify_resource_typing.py --cappu <stage-0-executable> --output build/verification/a4b-typing

`a4b-typing-final` 的 33 新场景 / 32 重叠场景在 VM 与实际编译、复制后空 PATH 执行的原生查询中一致，26 项实际表变异、3 项协议与 3 组真实 check / build owner 反例通过。142 命令、451 输入和 69 项源码 / C / 二进制哈希一致，报告 SHA-256 `7430fee804710dd2ba3282b7a76e2fdc5a4fce8411f5c0b00e7133d5e48ab7b8`。`a4b-typing-core` 核心五项、119 项 Python 控制通过，SHA `ac093407acde625c06e5f021d62294405775945e40992b760e6a27d8cc5f6928`；`a4b-typing-model-regression` 对同一源码快照重跑 28 模型 / 9 变异 / 1 协议 / 3 owner / 100 层 DAG 通过，SHA `acc6368a735f78d16128331048a3d346e8326ea773f5de0a3a2df643dba80636`。三份报告均为提交前最终生产 / 验收输入，之后只补本文、索引与状态，统一哈希审计 `c6b6fdcecfd74bbf785b2dd247a7bd146a0ef14e77eff89e0d37ba1a2c9c4bcd`。

初轮固定表把调用节点的被调函数 ID 全写成 0；C752 实际 release 调用解析为函数 1，专项按完整元数据正确失败。按已定义的直接调用绑定规则修正先验表并保留失败报告，没有改变生产裁决。旧 C508 的投影就绪顺序与源码顺序不同，重叠比较沿用旧专项按节点排序的语义约定，新场景仍严格比较原始表顺序。

此专项只设置 `ordinary_body_types_verified=true`，`capability_flow_verified`、`cleanup_verified`、`physical_layout_verified` 和 `complete_acceptance` 都为 false。查询原生通过不代表 F0 已生成资源用户程序，当前分支 Full 待完成。

非作者在干净克隆对精确普通类型提交 `2882cc9eb194ba837072cfda8798b129c1d4a27d` 的复审通过，未发现新增 P1 / P2：33 新场景 / 32 重叠 / 26 变异 / 3 协议 / 3 owner、核心五项及 119 Python 控制全部独立通过。额外 27 正反探针共 54 次 VM / 原生裁决一致，其中 17 项另与 Stage 0 check 对照；覆盖多字段别名规范字段 `[1,0]`、深层提升 / 赋值、能力错集、局部固定、死路径、TypeID 76 和 extern。13 份实际接受输出的全部 738 个元数据叶逐项变异均拒绝，三个私有字段的六次 check / build 访问均 E1012 拒绝且无 C / 二进制。每份报告的 451 输入对照精确 Git blob / 工作区、142 / 9 命令与 69 产物哈希一致，克隆干净。独立专项 SHA `8ced00a41d23522412f4e1a7d894456f1380922ae5fd65cbcfc7fd63d579693d`、核心 `048057bafa2e3ff0bc0a443965e4cf87f386beb654356097f8f11d5844dd9925`、统一审计 `84426a4024bfcb84ee2288b00a862592a7391da6654d6adbc1e609ba89f4fbf7`。C755 的 opaque 空 class 构造在 Stage 0 为 E1003、本层为普通类型成功的既定边界也保留了对照日志；后续构造可执行性、能力和移动检查仍须继续裁决。此结论只覆盖 `2882cc9`，不覆盖后续源码，也未执行 Full。

## 存储身份、词法作用域与清理边界准备

[resource_storage.cappu](../../compiler/src/resource_storage.cappu) 消费 `BodyTypes`，产生私有 `Prepared` owner，保留原类型 / 绑定 / 源码。它为后续逐路径检查和 Claude 的清理消费者准备身份与锚点；**尚不产生能力 / 移动检查后 owner 或可执行清理 IR**。仅有本节接口，仍未完成 workplan 要求的检查后生产者交付。

- `Value` 与普通类型节点一一对应，记录完整类型、源 origin、所属函数与词法作用域。参数 / 局部读取及投影指向实际来源位置，其他值表达式有独立的概念临时根；调用目标与负整数字面量的 magnitude token 没有存储位置。`Value` ID 仍区分同一 Copy 位置的不同读取，来源位置不规定表达式结果必须共用物理存储。
- `Place.kind` 为参数 1、局部 2、临时 3；`root` 分别是全局参数 ID、局部声明 ID、表达式节点 ID。根的数值相同但 kind 不同，或者两个根的完整类型相同，均不使它们成为同一位置。全部 ID 仅在所属 owner 内有效，不是链接身份或目标地址。
- 投影保存此前的父 Place 和原类型图中真实字段路径；`path` 是相对父对象的区间。`place_depth` / `place_step` 展开完整路径，越过深度的步查询返回 None。提升路径 `p.x` 与显式 `p.Base.x` 驻留为同一个 Place，保留先遇到的表示；消费者不能仅比较原始 `path` 区间。此阶段没有偏移、大小或对齐，也不声称投影驻留或整个前端渐进线性。
- Scope ID 沿用 AST 块 ID，`parent` 指向词法父作用域；`members` 只含本块直接声明的非 `_` 局部，保持声明顺序，不混入形参或子块。`function` / `scope_statements` / `link` / `statement` 提供原控制流结构，消费者不必回读源码解析块。extern 保留空体作用域身份，但没有正常退出锚点。

`Boundary` 的数字与含义如下。所有锚点携带函数、词法作用域、原 statement / Value / 目标 Place 及来源字节位置，不携带“已经初始化”或“已经清理”的结论。

| kind | 边界 | 后续消费者必须保持的关系 |
| --- | --- | --- |
| 1 | 完整表达式结束（含条件的一次求值） | 先完成目的位置存储，再处理剩余临时；return 单独使用 3 |
| 2 | 正常作用域退出 | 按实际可达性选取；其中可能含不可达候选，不能盲目发射清理 |
| 3 | return 转移 / 退出 | 先转移返回值，再处理剩余临时、退出的作用域及形参 |
| 4 | 覆盖旧目的值之前 | RHS 求值完成以后、清理旧目的值及写入之前；与 5 使用同一真实目的位置 |
| 5 | 初始化 / 存储 | 关联局部声明或赋值的目标与 RHS，不据此推定任一路径均已初始化 |
| 6 | if 汇合 | 后续逐路径检查的汇合锚点，不是已计算的状态 |
| 7 / 8 / 9 | 循环头 / 回边 / 退出 | 后续建立可达边和不动点；不枚举运行时迭代 |

边界向量按准备遍历追加，**不是执行顺序或 CFG 的边序**；例如 C812 的 else 子块先于 then 子块访问。消费者须按所属语句 / 作用域与原控制流连接锚点，不能反向遍历整个向量实现析构。所有普通源码仍保留，包括静态死分支、未调用函数及 return 后的语句。Trap 不沿正常退出清理边；本准备层尚未生成或验证该执行行为。

准备诊断使用 phase 6：code 7 为存储失败，code 9 为内部结构不一致；上游诊断保持原 phase / code / 位置。32 位仍由普通类型阶段明确报告范围不支持。`Prepared` 的 body / data 均私有，不能把 `BodyTypes` 直接当作它，也不能把它传给两个旧 C11 后端。C820 特意保持“原参数未返回、另发新票返回”的准备成功；后续能力 / 身份检查仍必须拒绝它。

[C809–C828](../../compiler/fixtures/resource-cleanup/storage.json) 在实际查询前写定 12 份完整表与 8 份上游诊断，覆盖实路径别名、同型不同根、影子局部、字段覆盖、extern / 线性参数、void / `_`、词法块、分支、循环、return 及死源码。[专项](../../compiler/verify_resource_storage.py) 的独立 Cappu 查询消费者逐字段核对 Place / Value / Scope / 成员 / 边界；固定表及路径深度的观察容量不足时明确报错。80 局部变量的同一合法输入由紧凑查询接受、固定查询报观察容量错误，生产实现没有这些固定容量。

    python compiler/verify_resource_storage.py --cappu <stage-0-executable> --output build/verification/a4b-storage

专项同时将既有 C752–C784 普通类型预期应用到准备入口：诊断保持不变，接受项保留完整节点类型 / origin、局部声明归属及全部真实投影。此处没有修改旧 fixture 或把类型正确误记为资源流正确；2366 项接受表标量变异针对严格比较器，实际输出的 12 项整数 None 标签变异针对输出协议。五组真实 check / build 反例核对后端拒绝、类型 owner 区别及私有字段边界。以上是接口查询消费者的验证，不是 Claude 清理消费者或 F0 资源用户程序的执行验收。

初轮 `a4b-storage-first` 按严格 origin 比较失败：两份先验表的 `Base{x:...}` 文本查找误匹配了类型声明，而不是嵌套构造表达式。按源码位置修正 C810 / C814 的两项预期并保留旧报告，未修改生产裁决。

`a4b-storage-commit-final` 的 20 场景、80 局部宽表 / 观察容量控制、33 既有类型场景均在 VM 与空 PATH 的实际原生查询中通过；2366 项表标量变异、12 项协议控制与五组真实 check / build owner 反例通过。458 输入哈希、127 命令的日志 / 退出状态和三份查询源码 / C / 二进制均核对一致，报告 SHA-256 `66d7693d8147ae33744cb5658ea60c49a0dd60881f4637fdcf6d22ad7fff9f89`。`a4b-storage-commit-core` 的本分支五项核心及 131 项编译器 Python 控制通过，458 输入、9 命令，SHA `b9b6fdac6b0c22ac4500e2231a15ce03f0d8c418bf2a33cfa224ee50e0fe0c3e`。两报告的冻结清单已规范化为与 Git blob 一致的 LF；它们对应更新本证据段之前的输入快照，之后仅补本文记录。

使用最新 main 的文档检查器（工具 SHA `b7751573844ca7f2c7feaacdc1a055e9dad4e23bea5e80515e0bf7b9c831b1d5`）复核本次两份文档的 70 条本地引用通过。该检查器尚未进入此历史依赖分支；对整个分支运行时发现两处已有锚点错误，位于 `docs/evidence-log.md` 与 `docs/reviews/project-review-r3-antigravity.md`。错误两端的四份文件与提交前 `aa38de8` 逐字节相同，本次没有修改；不能把整分支文档检查记为通过。本单元的真实跨车道复审、当前分支 Full 及能力流 / 逐路径移动 / 物理布局 / 清理执行均仍待完成。

## 固定拥有签名契约

[resource_contracts.cappu](../../compiler/src/resource_contracts.cappu) 将公开摘要从语法表接到固定拥有叶的签名检查。新入口 `analyze(Source, 64)` / `resolve(Types, 64)` 返回私有 `Contracts`，其中同时持有规范化契约、普通函数体类型和存储准备数据；仍不是逐路径移动 / 能力流已检查的 owner，不能进入任何旧后端。

`resource_types::parse_contract_source` 专门保留原 AST 中的显式摘要，只产生名称 / 类型出现已解析的 `Signatures`；它不声称摘要或函数体已经合法。旧 `resource_types::analyze`、`resource_typed::analyze` 和存储准备的普通入口继续对显式摘要报 phase 2 / code 10，新入口没有静默删除旧拒绝。公开记录和名称 owner 都不能冒充 `Contracts`。

- 每函数先按形参及真实字段声明顺序枚举输入线性叶，再枚举返回线性叶。`Function.inputs` / `outputs` 是同一叶表的区间；`Leaf.parameter` 为全局形参 ID，返回叶使用形参总数作哨兵。路径保存所属类型图的真实字段 ID，提升别名和透明结构别名沿同一个规范路径判重，不依据字段拼写或源码声明序号猜身份。ID 只在本 owner 中有效。
- `~C` 简写与显式 `consume p.path ~C` 合并到同一叶 / 同一 concept ID 的核销表。能力必须在入口已有，重复子句、同一子句的重复项、与 `~C` 简写重复均拒绝；保留原运算符位置，按 concept ID 排序，不用位掩码。路由子句可以出现在核销子句之前，最终按完整剩余集合校验。
- 显式路由的每个输入与输出都必须指称一个线性资源叶；同一输入不能多次路由，两个输入不能占用同一输出。目的名义基底必须相同，能力集合必须逐项等于入口减去本次承诺核销的集合。完全核销的输入不得同时声明路由；额外返回叶本身不需要对应输入，但必须由后续函数体 / 授权检查证明合法来源。
- 无显式摘要时，仅为每个仍有剩余能力的输入选择唯一、完整类型相符的返回叶；候选多于一个、没有候选或两个输入争用输出均拒绝，不从私有函数体推导。显式空摘要不启用此推导，仍须交代每个实际输入义务。
- 先裁剪没有线性叶的可丢弃类型子图，再迭代展开线性路径。每函数输入 / 返回各最多 256 叶，真实路径最多 128 步；超限是明确范围不支持，不是语言非法。共享 Copy DAG 不因展开值的全部叶而耗尽存储。当前类型图没有自定义析构，此处的可丢弃资格用于剪枝不等于“没有清理效果”。

契约诊断为 phase 7；上游解析、名称、完整类型、普通类型或准备错误保持原阶段和位置。

| code | 诊断边界 |
| --- | --- |
| 1 | 重复函数摘要的内部读取边界 |
| 2 / 3 / 4 | 非法路径根或输出存储 / 未知成员 / 不是已追踪线性叶 |
| 5 / 6 | 输入或输出的归宿冲突 / 未知、不持有或重复核销的能力 |
| 7 / 9 | 存储失败 / 内部结构不一致 |
| 8 | 归宿缺失、隐式归宿歧义、名义基底或剩余能力不匹配、完全核销又路由 |
| 10 | 叶数或路径深度超出当前实现范围 |

本单元仍只覆盖当前单文件、无泛型的固定拥有路径。借用输出、Option / union 条件路径、动态容器、自定义析构与能力原语授权没有在这里扩展；之前的范围拒绝保持。尤其是源程序中的 extern 声明在这里仅具有签名语义，并不因此成为已授权、已绑定的运行原语。后续阶段还须检查逐路径初始化 / 移动、每条可达出口的原身份与逐能力履约，以及调用的授权条件，才可产生供清理消费者使用的检查后 owner。

[C829–C868](../../compiler/fixtures/resource-cleanup/contracts.json) 在查询前固定 20 份完整表与 20 份拒绝，覆盖单一隐式归宿、部分 / 全部核销、显式双输入与聚合重组、提升与透明别名、70 项能力、未知 / 重复 / 冲突 / 歧义 / 类型不匹配及普通类型拒绝。[专项](../../compiler/verify_resource_contracts.py) 的独立 Cappu 查询消费者严格比较函数 / 叶 / 路径 / 核销及源位置，观察容量单独报错，不约束生产叶表；另有 256 / 257 叶、128 / 129 路径、100 层共享 Copy DAG 和 32 位目标的固定边界。

    python compiler/verify_resource_contracts.py --cappu <stage-0-executable> --output build/verification/a4b-contracts

`wrong-body-identity` 探针的显式签名承诺 `return <- t`，函数体却 `return issue()`。它在本阶段成功，**后续能力 / 身份检查必须拒绝**，不能把 `signature_contracts_verified` 或 `ordinary_body_types_verified` 当作函数体履约。专项也实际检查后端拒绝与私有 owner 边界。

初轮 `a4b-contracts-first` 在 C848 的完整路径编号上正确失败：先验表把透明别名的规范字段预设为 Pair 原字段 0 / 1，但既有类型图的依赖就绪顺序先处理 Alias，规范字段应为 2 / 3。按类型图已定义的规范身份规则修正表，保留原报告；没有按实际输出改动资源裁决或放松比较。

`a4b-contracts-final` 的 40 场景 / 7 探针在 VM 与空 PATH 实际原生查询中通过，包含上述限额两侧、共享 DAG、32 位明确拒绝及错误换票仍非本阶段裁决的对照。850 项接受表标量变异、20 项实际输出协议变异和五组真实 check / build owner 反例通过。462 输入、111 命令的哈希 / 日志 / 退出状态与三套查询源码 / C / 二进制核对一致，报告 SHA-256 `d432d5b5bc60ff3ff1dc48749e0aac9141e471d3288438701f6505feb9423134`。`a4b-contracts-core` 本分支五项核心与 140 项编译器 Python 控制通过（462 输入 / 9 命令，SHA `11ead3db937e135f4a35a335cde05a35a2924a77c0457bc353c5b6397f2df20c`）。

同一最终生产源码的 `a4b-contracts-parser-regression` 通过 24 场景、12 实际表变异、30 组旧入口拒绝及路径 / 宽能力控制（462 输入 / 116 命令，SHA `93153e09d5b5276597a204b5582a4656df63a432287cd53ab5cd1a6296aff77c`）。复用 Stage 0 工具 SHA `8c872023e78244a7cdc2bb105473debf235cedba402267045f0e32257622a2ef`；这些专项不代表本分支重新构建了它。三报告对应追加本证据段之前的最终输入快照，之后只补本文；当前单元跨车道独立复审、函数体资源履约与本分支 Full 仍待完成。

## 函数体的逐路径初始化与移动

[resource_moves.cappu](../../compiler/src/resource_moves.cappu) 的 `check(Contracts)` / `analyze(Source,64)` 产生私有 `Moves`，保留同一契约、Place、词法作用域和边界身份。它实际拒绝重复移动、移动后读取、部分移出后整体读取，以及可能在分支或循环前驱上已移走的值。读取 Copy 值不移走来源；读字段只要求该真实子路径完整，允许读取已部分移出对象的其他字段。普通类型仍先检查所有源码，移动只检查可达路径。

存储树按源码实际投影稀疏拆分：初始每个参数、局部与临时根只有一个 Cell；沿真实字段路径投影时拆出全部直接兄弟。未使用的子树保持原子，因此无投影的共享 Copy DAG 不展开；`p.x` 和 `p.Base.x` 保持同一 Cell。整体移动将整棵子树置空。字段赋值要求目标的每一级宿主在所有到达路径上仍存在，检查时机在右侧求值后。移走整个宿主后只能先整体重新赋值。部分移动允许写入兄弟字段或补回移出的字段，即使逐个移走了全部字段，宿主也仍在，补齐后可整体读取。赋值按先求目标位置、再求 RHS、记录旧目标状态、存入新值的顺序检查；`p=Pair{a:p.a,b:p.b}` 不会提前擦除 RHS 所需的来源。

[#371](https://github.com/akemimadoka/Cappu/issues/371) 修正 C876 的旧预期，第一次向已整体移走的 `p` 写入 `p.a` 即报 8/1。旧源码的空 class 在 Stage 0 更早报 E1003。MH-01–MH-23 另用可构造的类对照 Stage 0、VM 和独立本机查询，含中间宿主、析构、分支汇合、循环回边和右侧移走宿主。MH-11 和 MH-13 的回填语句相同，前者整体移动，后者逐字段移动。没有 union 时，在现有工作状态与快照字节内区分宿主仍在的空状态和部分状态，合流时各前驱都保留宿主才允许向字段写入。有 union 时沿用独立的存在标志。两种路径都允许带括号的整体重新赋值。

每个 Cell 对外保留三态。`0` 表示所有前驱都无已初始化部分，`2` 表示所有前驱都完整初始化，`1` 表示条件初始化或部分初始化。只有 `2` 能按值读取。分支合流保留条件标记，返回的分支不参与正常合流；语法布尔知识处理死分支和短路。循环把入口与可达回边合流，直到状态不再下降，然后核对下一轮条件与函数体；每轮局部退出时清空其存储状态。

对原 Boundary 逐项记录 `reachable` 和所属函数的 Cell 状态范围。覆盖锚点位于 RHS 求值后、旧值处理前，存入锚点在重新初始化后；表达式末和作用域末记录残留临时 / 局部的状态，随后在检查状态中退出它们；返回锚点先移交结果，保留尚待清理的其他位置。已知不返回的循环没有正常出口，死语句的边界仍保留但不可达。查询入口为 `cell*`、`function_cells`、`place_cell/place_info`、`boundary*`、`anchor`、`state_count/state_at` 和 `boundary_state`。Cell 的 `children` 为同一 owner 中按真实字段声明顺序排列的直接孩子范围；根的 `place` 指向原存储根，子节点的 `field` 使用原规范字段 ID。每个函数的 Cell 连续分组，快照中的索引须减去该函数范围的 start；推荐通过检查归属的 `boundary_state` 查询，不能继续用快照 start 加全局 Cell ID。

这是清理的静态输入之一，不是已获准执行的清理计划。内部 Cell 的 `1` 还可能表示不同字段部分初始化；消费者不能据此无条件析构整个对象。后续能力检查仍须验证残留位置能否丢弃、原身份及逐能力归宿、extern 原语授权，并产生最终检查后 owner，再由清理端安排运行期条件标记与动作。C897 故意保留“原票仍在参数、返回新票”的移动合法程序，后续身份阶段必须拒绝。`Moves` 不能交给旧标量 / 聚合后端，不能从 `Contracts` 直接强制转换，也不公开内部数据。

显式实现上限为 1,048,576 个边界状态单元（各函数 Cell 数 × 本函数 Boundary 数之和）；超限返回 phase 8 / code 10，而不是截断或声称语言非法。旧的全程序矩阵在不足 10 KB / 120 函数时即触发上限，已由函数内范围替代；其他函数的 Cell 不再进入边界快照或分支状态合并。内存分配失败为 code 7，内部一致性错误为 code 9，未完整初始化的读取为 code 1，位置沿用表达式原始起点；上游诊断保留原 phase / code。

[C869–C898](../../compiler/fixtures/resource-cleanup/moves.json) 在查询前固定 20 个接受、10 个拒绝及 38 条语义边界查询，覆盖部分移出与完整回填、条件标记、短路、循环不动点、字段提升别名、临时残留、Copy DAG 和身份未检查的反例。[专项](../../compiler/verify_resource_moves.py) 用同一生产入口在 VM 与实际 C11 二进制查询，原生复制后在空 PATH 执行；查询头只传观察点，不计算源码裁决。另有状态表超限探针、观察标量变异、严格结果协议及 5 组真实 owner 的 check/build 拒绝。

    python compiler/verify_resource_moves.py --cappu <stage-0-executable> --output build/verification/a4b-moves

本单元不把这些查询当作用户资源程序的执行验收，也不声称完成 A4b 或 Full。仍须接上逐身份 / 逐能力流与原语授权，再交付 Claude 消费的最终检查后接口。

`a4b-moves-final` 的 30 场景、41 条边界查询及状态表超限探针通过，815 项观察标量变异和 5 组真实 owner 拒绝通过；466 输入 / 77 命令及查询 C / 二进制哈希已逐项核对，报告 SHA-256 `87ca34c429f49f514ae052ac30e55b3f9e6349e1af7a52b3853cbdc9fd12fb1a`。`a4b-moves-core` 本分支五项核心及 148 项编译器 Python 控制通过（466 输入 / 9 命令，SHA `59cae38ffab42eb886268a724419967287c7d1793707bcafbf2d047815270f9a`）。同一最终生产源码的 `a4b-moves-contracts-regression` 通过原 40 契约场景 / 7 探针及全部控制（466 输入 / 111 命令，SHA `097e553addd9aae23015f85fb741b49d46a0e4ed3d839cdad6ab57e902d55ec9`）；三套契约查询 C / 二进制亦核对。工具复用前述 SHA `8c872023e78244a7cdc2bb105473debf235cedba402267045f0e32257622a2ef`。

另在 `a4b-moves-independent-reference-source` 抽取 19 个重叠源码，与 Stage 0 单文件 check 裁决一致，新增拒绝对应 E3001；这不是全部场景的 Stage 0 差分。最初用项目入口探测时，三个无能力变化 extern 被 Stage 0 的项目 FFI 范围以 E0002 拒绝，改用既有单文件检查入口后才作上述比较，原报告保留。8 项新 Python 控制最初揭示观察预期对象共享的问题，已通过独立复制修正；运行中改验收器的 `a4b-moves-expanded` 被输入哈希门槛正确标为 incomplete，最终报告重新执行后通过。上列三报告对应追加本证据段之前的最终快照，之后只补本文；本次两份文档 76 条本地链接检查通过。跨车道独立复审、当前分支 Full 与最新 main 重基仍待完成。

## 单文件资源身份与逐能力流检查

初始化 / 移动工作栈现由 [resource_path_state.cappu](../../compiler/src/resource_path_state.cappu) 共享实现，借用 `Prepared` 并返回私有字段的 Data；原 Moves 仍持有同一 Contracts，通过其内部适配器对同一 Prepared 求状态再封装。Data 单独不绑定可执行源码，不能当作 Moves / Checked / IR；外部不能为 Moves 提供另一份 Data。提取保留原 Cell / Boundary 编号、稀疏分区、状态、回边和诊断顺序，为后续 union 活跃成员分析复用这一套实现。此提取本身不开放 union 或证明成员状态。

[resource_flow.cappu](../../compiler/src/resource_flow.cappu) 的 `analyze(Source,64,&grants)` / `check(Contracts,&grants)` 实际验证函数体出口并返回私有 `Checked`。它先核对外部绑定和资源流，再消费同一 `Contracts` 进入 `resource_moves::check`，把通过的 `Moves` 与流数据一起封装；失败不产生 Checked，不能用公开标记或结构构造绕过。旧标量 / 聚合后端仍拒绝这个新 owner；这里没有完成清理或用户资源程序生成。

资源根分为参数（1）、局部（2）和每个表达式的逻辑结果（3）。非线性子树先裁剪，仅展开线性叶，每根最多 256 叶、路径最多 128 步。读参数 / 局部 / 字段时把相应真实路径的资源身份移入表达式结果，表达式结果与源存储不是同一个拥有位置；调用按左到右求实参，再同时依据已验证的公开契约应用逐叶核销与返回路由。构造器按声明字段身份装入各结果，覆盖先完成 RHS 的转移，再检查旧目标残余义务，最后存入。

`Origin.kind=1` 是函数入口叶的刚性身份，`kind=2` 是无输入路由的调用返回叶的生成位置。后者只表示签发站点，不表示不同迭代 / 调用产生同一运行期对象。每个位置保存可能来源集合和三态初始化；分支与回边对刚性入口身份要求相同位置映射，不能因最后总会核销就把交换后的两张入口票据合并。新签发的私有来源可取并集形成存在身份，旧票仍须先合法移走 / 核销。后续读取必须在所有前驱完整初始化，普通非线性部分再由 Moves 统一检查。

每次核销逐个核对 concept 身份及当前来源的公开消费许可，不能核销承诺保持的项。普通源函数的所有输入、未调用的定义和每个可达正常出口都检查；返回路径须携带公开契约指定的同一个入口身份及其剩余能力。无入口路由的结果只能来自新生成来源，不能装入另一份入口票据。忽略表达式结果、覆盖旧值、退出局部作用域和正常返回时，任何残留线性叶都拒绝。短路 / 死分支不导出核销效果；已知不返回的循环没有正常出口。未知分支、循环和短路的刚性来源失配为 code 6，不能仅比较票据总数。

`Grant { function, operation }` 是调用方显式提供的单文件测试宿主配置，不从源码函数名推断权限；operation 为 issue（1）、consume（2）、unit（3）或 observe（4）。每个 extern 必须恰有一个匹配绑定，未知函数、非 extern、重复、多余、缺失和操作 / 签名不符都拒绝。issue 要求零参数且直接返回带能力的空名义资源类；consume 要求一个直接资源参数、至少一项核销，返回 void 或原基底的精确剩余能力类型（全核销后可返回无义务空壳）；unit 是零参数 void；observe 是 usize 参数到 void。这与 Stage 0 当前单文件宿主操作范围对齐，不开放普通 FFI。已验证绑定保留在私有 Checked 的只读 Primitive 表中，执行端必须消费这张表。

本单元不代替项目模式的 `unsafe extern`、定义模块授权和 unsafe 调用上下文检查。多文件 A5 接入时必须结合已解析模块身份增加这些裁决；也不能把单文件显式宿主配置当作任意模块可授予能力。借用、Option / union、动态容器、泛型和自定义析构仍保持上游明确范围边界。

Checked 提供 Root / Slot / 真实路径、Origin、Primitive、Call 的可达性和成功 Exit 表，以及保留的签名契约、类型 / 节点 / 构造字段、源码位置、作用域 / 语句 / link 和 Moves 的 Cell / Boundary 状态查询。清理端从 function.body → scope_statements → link → statement 取得控制流，再以原 Boundary / Cell 身份读取状态；它不应重解析源码来猜移动或核销。表中的 Origin 不作为运行期票据编号，Call.primitive 指向本 owner 已核验的 Primitive。

清理端的详细只读入口、三种路径 arena 的区别、边界状态 / 操作及最小查询消费者见 [Checked 消费接口](resource-checked-interface.md)。Place 的真实路径使用 `place_depth/place_step/same_place`，不能误用资源叶的 `path_at`。原能力流专项同时运行这个独立 Cappu 消费者，保持静态检查与清理执行的证明边界。

phase 9 的 code：1 为资源位置未完整初始化，2 为未转交 / 核销的残余义务，3 为核销超出公开输入许可，4 为返回原身份不符，5 为宿主绑定不符，6 为刚性身份合流不符，7 为分配失败，9 为内部一致性，10 为实现限额，14 为经共享引用移出非 Copy 值（仅[引用程序](f0-reference-execution.md)）。核销错误指向调用表达式原起点，其他上游类型 / 移动诊断保留原 phase / code。Slot × Origin 布尔矩阵最多 1,048,576 单元；分支快照另限制累计状态单元，均明确报告 code 10，不静默截断。

[C1200–C1239](../../compiler/fixtures/resource-cleanup/checked-flow.json) 固定 20 接受 / 20 拒绝及 22 个消费查询，覆盖逐能力保持 / 核销、换票 / 叶交换、字段提升、回填与覆盖、分支 / 短路 / 回边、未调用定义、显式宿主配置，以及 70 个反序声明 concept。另有矩阵超限、fresh 循环持有值、刚性循环转发、新票分支替换、双实参公开路由和条件残留六个探针。专项在 VM 与复制后空 PATH 的实际 C11 查询程序中核对，逐标量变异、实际协议变异和 5 组真实 owner check/build 拒绝另行检查。

    python compiler/verify_resource_flow.py --cappu <stage-0-executable> --output build/verification/a4b-checked-flow

旧 C708–C723 的重叠检查逐项核对原源码与精确诊断。C721 原先使用 `0usize`，当前 F0 解析器仍在后缀处拒绝，报告为 `upstream-parser-boundary`，不算函数体流成功；另以明确标记的 `let mut i:usize=0` 对照检查同一循环协议，不冒充原字节输入已支持。该源码后缀支持属于后续前端工作。

`a4b-checked-flow-final` 的 40 场景 / 6 探针、15 个原源码语义重叠、C721 原解析边界和一个显式注解对照在 VM / 空 PATH 实际原生查询中通过。2342 项标量变异、46 项实际输出协议变异和 5 组真实 check/build owner 拒绝通过；470 输入 / 141 命令、各输入及查询 C / 二进制哈希核对一致，报告 SHA-256 `3f537f36a028343013fe898cf1d8d03d9c040014b38476dc12d76ae769c9dda1`。`a4b-checked-flow-core` 本历史分支五项核心及 161 项编译器 Python 控制通过（470 输入 / 9 命令，SHA `76a0ec3ef0c1d042a85527e0205034c1085314ea594380f8cbbc2f49510b70b5`）。`a4b-checked-flow-moves-regression` 原 30 移动场景、41 查询、1 上限探针、815 变异 / 5 owner 控制通过（470 输入 / 77 命令，SHA `1e445b931bf02c03b7df0638c2a669ecc089834612d6ae7acce9df7d72f97185`）。复用 Stage 0 工具 SHA `8c872023e78244a7cdc2bb105473debf235cedba402267045f0e32257622a2ef`，未声称在本分支重新构建它。

`a4b-checked-flow-source-reference-final` 另以 Stage 0 单文件 check 对照 35 个源码场景（宿主配置反例不属于 check 模式的源码裁决），34 项裁决一致；C1218 字段回填在该工具快照报 E0002，作为旧工具的范围差异保留，不报告双端同裁决。最初 C1210 将交换两份入口身份后的合流预设为接受；查阅规范 §5.1 的刚性身份规则及 Stage 0 E3003 后补充 compatible 检查，并将先验改为拒绝，没有把所有入口来源泛化成新票。生成站点的私有身份仍可在分支 / 循环合流，六个额外探针分别核对该区别。

前四次失败报告保留：首轮核销诊断误指左括号，已改为表达式原起点；第二轮 observer 先验使用当前解析器不支持的 `7usize`，改为普通参数上下文可定型的 `7`；第三轮发现原 C721 的同类后缀边界，现明确单列；第四轮旧普通类型失败位置先验误写为返回表达式，按既有类型检查的 return 语句锚点修正，未改普通类型裁决。三份最终报告对应追加本证据段前的同一生产 / 验收快照，之后只补本文。两份文档 78 条本地链接检查通过；当前头的非作者复审、最新 main 重基与 Full 仍待完成，不据此宣称清理 / 用户资源生成通过。

## 统一资源静态验收与主线整合（2026-12-05）

将 22 个资源前端提交从旧 A4a `51846b8` 重基到 `5d9d91a0af2cfee37ac3c8e491d975601e53bb71`，包含 A3 `43436fe` 及 main `7af3dc4` / B9；重基实现头为 `7c2f63dc15cc635961c317852cb9781a7d43f43c`。资源生产源码、场景和编译器 Python 控制与原 `7fda8ad` 完全相同；22 对 compiler 补丁的稳定 patch-id 相同。保留现行 workplan 职责；旧聚合验收器的 C561 调整来自 A4a 基线。

统一注册表新增 Full-only `f0-resource-checks`，依赖 release 与实际 C 编译器。它依次执行十个既有专项：资源语法、拥有摘要语法、签名、绑定、完整类型、普通类型、存储、契约、移动、能力流。每项保留原清单摘要、独立结果及 Recorder 日志；任一专项未完成便拒绝组合通过，已有作用域与诊断预期不变。核心仍为六项，无新增外部工具依赖。

```powershell
python tools/quick_check.py --gate f0-resource-frontend --gate f0-resource-analysis --gate f0-resource-flow
```

此命令为注册入口的 scoped 检查。资源子报告的 `source_frontend_verified=true` 与 `user_resource_codegen_verified=false` 区分静态前端和资源用户程序生成；本机产物是实际 Cappu 检查查询，不把它扩大为清理 IR / 资源 C11 已接通。真正的 Full 仍需单独运行完整入口及当前提交合入门槛。

`a4b-a4a5d9-core` 六项核心通过，476 输入 / 10 命令，报告 SHA-256 `4535b24b3956655f2b26d09f5f050b5fe6e67ebf1bd31eb77c1e4ef5d7df3644`。`a4b-a4a5d9-resource-checks` 的 release / f0-resource-checks 通过，十个专项共 299 个主清单记录、82 个重叠记录、14 个补充探针及各自的结构 / 观察 / owner 控制，476 输入 / 967 命令，SHA `6fb015049559b664c9465cd0736a04a63ecc3e067b97354fe9129d5b2f95e540`。重叠记录中的 C721 仍单列为旧解析器的整数后缀边界，未记为资源能力流支持。实际 VM / 本机查询、可用目标位宽、宽能力 / 共享 DAG / 规模边界、严格标量变异与真实 check/build owner 反例均按原专项执行。

两份报告的全部输入与运行快照、命令日志 / 预期退出码，以及 465 项来源 / 生成 C / 本机 / 协议输出哈希已核对；报告记录重基头加统一注册及控制的工作区快照，之后仅补验收说明和 workplan 状态，生产 / 注册 / 控制未改。新增轻量控制明确十项覆盖、Full 缺失门槛拒绝、任一阶段未完成拒绝，以及静态成功不声明资源用户代码生成。

额外报告 `a4b-b9-flow-source-reference` 对 35 个单文件源码的 Stage 0 check 裁决全部一致；五个运行期宿主配置反例不属于 check 模式，明确排除。C1218 的原样字段回填现在也由本分支重建的 B9 工具接受，旧工具 34/35 的范围差异保留其历史范围。本轮工具 SHA `4c9ecb059e8f1622f33fb89ff502034df0f6be914ca57960a021e5343d759fb1`，参考报告 SHA `b9189f1b51a0f9905611490430e9585404620bd74d0b4a3e74e0468657a7c062`；该粗粒度源码裁决对照不代替 F0 专项中的精确阶段 / code / 位置与私有 owner 检查。

当前为 core / scoped，`complete_acceptance=false`。PR #46 仍依赖 #36 / #33；实际非作者复审、最新 main 基线与最终当前提交 Full 分别完成。后续清理 / 资源执行的负责人和范围继续沿 workplan，不因本门槛通过而缩减。

## 实现顺序与退出条件

### 类型层保留名的前置修正

准备资源声明名称解析时复现普通聚合入口的遗漏：`class i64{x:i32}fn main()->i32{return i64{x:1}.x;}` 在 Stage 0 被保留类型名规则拒绝（E1001），旧 F0 却生成 C。现在类型声明检查除了当前已实现整数，还保留 `char`、`str`、`u16`、`u64`、`u128`、`i8`、`i16`、`i64`、`i128`、`isize`、`f32`、`f64` 和 `HeapSlot`，与现有 Stage 0 规则对齐；该规则只检查类型声明，不把同名字字段或近似名称当成保留名。

[C618–C646](../../compiler/fixtures/aggregate-layout/c11.json)固定 13 个新增保留名在 struct / class 中的 26 个拒绝反例，以及 `i640`、`HeapSlots`、字段名 `i64` 的三个运行正例。`a4b-reserved-type-c11` 的 187 项 / 13 控制通过，144 个实际用户程序编译并空 PATH 执行；26 项新增拒绝同时核对 Stage 0 和 F0 精确阶段 / code / 源位置，F0 不创建 C。878 命令、434 输入及场景源码 / C / 二进制哈希核对无差异，报告 SHA-256 为 `b602ef4914143182ff640a52663edf120b6957c88a7a40d8a8fd40901222d798`。`a4b-reserved-type-core` 五项核心通过，SHA-256 为 `4ef88997f5f079c18728c18e83cede704003fed92ddc923625ccf1343ec1c2e5`。报告对应提交前输入快照，之后仅追加本段。该修复不开放资源语义，也未运行当前分支 Full；非作者复审待完成。

独立干净克隆对精确修复提交 `38213c1` 的复审随后通过：解码全部名称与 Stage 0 对照，独立30项（新增29项与C571）/13控制、核心五项通过；另把全部13个拼写用于字段 / 局部名和加X的近似类型名，两端返回182。434输入对照Git blob、127专项命令及40产物哈希核对一致。专项报告SHA `bca90af5e47f3c6450d7432dc334e8de8eec398f2b58f400d916b5cce8f810f4`，核心 `37b6debffed652c67c74d824e8910a4efb2c45744ab901c20c6aad268addcbeb`，额外探针 `2402ab7fc6de6e46a6bb19171bf57e7ed79d5742487ea991fe581c088037af57`；未发现该增量阻断问题，结论已署名发布PR #46。后续新增签名模块不由这份复审覆盖。

### 后续实现与验收

1. 补齐多能力、摘要路径、控制流和清理交错的先验场景，明确参考实现范围差异。新语法在解析 / 绑定未接通时仍保持显式拒绝。
2. 线性声明、能力修饰、extern、完整类型 / 普通类型与固定拥有契约已接通；单文件显式宿主绑定已校验，项目模式的受信定义权限随 A5 接入。
3. 当前范围的逐路径移动、原身份 / 逐能力路由、分支与回边已接通；继续由消费侧复审私有 Checked 与清理所需接口。
4. 建立检查后清理 IR，覆盖临时、局部、参数、返回、赋值及实际剩余字段，接通自定义本体和 Trap 停止点。
5. 由同一 IR 生成实际 C11 用户程序，逐项对照固定结果、资源账本、事件和参考实现。资源与零存储临时继续使用受管存储，保留 A4a 大聚合返回回归。
6. 完成范围对应的专项与核心、干净克隆非作者复审和车道 C 门槛复审；最新 main 基线上的当前提交通过 Full 后才满足合入门槛。形式化范围独立记录，原生通过不代表翻译保持性已证明。

## 共享路径状态引擎提取验收

基于 `6c14c76`，将原 Moves 的工作栈 / 稀疏分区 / 初始化与回边算法移至 resource_path_state；仅把输入类型从 Contracts 换成 Prepared，signature / place 调用对应其既有转发目标 function / place_info。归一化这三处名称后，全部算法函数正文逐字节相同，SHA `bdc01e5ada75927e354c97b281265fbe3c6fb5b4d395553e8c22ec8ed64ced09`。原公开 Cell / Boundary 作为透明结构别名保留，Moves 工厂始终对其 Contracts 内的同一 Prepared 求状态再封装，不接收外部提供的 Data。

编译器项目实际检查通过（26 模块 / 1330 函数）。六项核心、原移动 30 场景 / 1 状态规模探针 / 815 变异 / 9 组 owner check-build，以及原能力流 40 主场景 / 6 探针 / 17 重叠和 Checked 消费者均通过；两个查询分别经实际 C 编译、隔离空 PATH 本机运行，与 VM 和原预期一致。新增四组 owner 控制证明 Data 不能转成 Moves / Checked 或交给 IR 后端，其私有状态字段也不能被外部读取。所有旧夹具逐字节未改。

三份报告均记录相同 494 输入；269 条命令的日志 / 预期退出码与 127 项输入 / C / 二进制 / 消费 JSON 哈希和清单摘要已复核。运行期间未改输入，结束后仅追加本段。

| 报告 | 命令数 | SHA-256 |
| --- | --- | --- |
| `a4c-path-state-core` | 10 | `69182fb8070968f6ad0c082797f9c2b3f848632f4d42ad046e5b5afb151c5b7d` |
| `a4c-path-state-moves` | 85 | `6de673b21f354bca90c42f09b1946af24b6b4b0c590c16870e608d49c7eb2881` |
| `a4c-path-state-flow` | 174 | `9f7d02843ac954aa96de0dc04ddeb1b68ca7d543ea6ec3fc73a156502dd8c7b5` |

这是后续 union 成员分析复用旧状态算法的准备单元，不新增 active-member 支持，原 BodyTypes / Contracts 的 union 边界保持。Data 仅有初始化 / 移动分析结果，不独立绑定可执行源码，也没有能力、清理或用户代码生成证明。报告均 complete_acceptance=false；非作者复审及当前头 Full 仍待完成。

## 合入 A4a 后的重基与消费复核

2026-12-07，#36 已合入 main `e874b52`；其完整 tree 与已验证的 A4a `8b582c9` 相同。A4b 从旧 A4a `1c3b055` 重基到该 main，生产 / 专项的整个 `compiler/` tree 与原 A4b `3b9eedd` 逐字节一致。保留 main 的 B8 Stage 0、A3 / A4a、原验证注册与证据说明；唯一冲突位于工作计划，保留已合入状态并合并 A4b 十项专项的记录，没有修改语言裁决或检查算法。

| 报告编号 | 命令数 | SHA-256 |
| --- | --- | --- |
| a4b-maine874-core | 10 | e46a85cbfebf61b717452f53fdd00ca9243fb5ba35b84de21c441ad56dda2612 |
| a4b-maine874-handoff | 99 | eafb252fa145546248e414bf14754e9bcef6c12621f3c90af34e290baa53191e |

两报告各记录 487 项输入，日志 / 退出码和输入哈希逐一核对。核心六项通过；消费专项完成原 20 项 Checked handoff、三类 owner 隔离，以及 20 项目标位宽查询 / 20 项伪造观察控制，VM 与实际复制后空 PATH 本机查询一致。它证明重基后消费接口的该范围，不是资源用户程序清理或 C11 的执行完成证据。旧完整类型 / 契约 / 能力 / 移动等专项仍保留其各自提交和范围，不能以本次消费复核冒充全部重新运行。

专项后只更新工作计划与本证据段，再运行最终核心；当前提交 Full 及非作者精确头复审仍待完成。未修改 Coq、Rust 源码或执行后端；上游 B8 随 main 保留。本分支的后续 A4c 草稿 #66 包含匹配与计划输入，须按新父顺序重基并单独验证，不将其未合入内容当作本 A4b 已交付行为。

## main B10 合入后的重基与消费复核

2026-12-07，#70 已合入 main `9af977b8fff9fd903812d99759e105801c1d68f8`。#46 从先前已获 B / C 批准的 `a7b5462` 无冲突重基，临时重基头 `d144afd` 的 `compiler/src` 与原头逐字节相同。保留 main 的并发 Recorder、每个任务独立状态及可达函数 C11 生成；资源前端十项门槛与消费接口未改。旧 Full `47794239643` 终态 cancelled，不计通过，也不移植为本次新头结果。

| 报告 | 范围与结果 | SHA-256 |
| --- | --- | --- |
| a4b-main9af-core | 六核心 / 10 命令通过，488 项输入 | e9d23418df466a30f5338a5ee0f3f5fa2e15e33c62b1910d11511f49193fd413 |
| a4b-main9af-handoff | 20 项 Checked 消费、三类 owner 拒绝及目标位宽双入口查询 / 负控通过，99 命令 / 488 项输入 | f3841e87947624a479dae0353885700ae13008f3bf2603b49bc0485d0165ad7f |

两报告的输入、日志及预期退出码已核对，只有随后追加本文证据。专项复用 #61 增量复审工作树实际构建的 B10 Stage 0；两树 bootstrap tree 同为 `085c2c51599060c936cfd0b5448fd0acaa203c51`，工具 SHA-256 `cd309ea7d6cb7ed95b6335ac334dc973aa64e4af38e48a63030254f7432475fd`，未借用不同 Rust 源码的工具。未将消费查询写成用户资源执行；新头 Full 和非作者基线确认另在 PR 记录。

## Linux 全量中的 ownership 观察器路径修复

托管 Full `47812872014`（头 `cdb4307`，测试合并提交 `841060b`，基线 main `9af977b`）终态 failed：24 个门槛中 23 个通过，`f0-resource-checks` 在 ownership-parser 构建语义 guard 时退出 4 / E5001。源码项目占用了 `ownership-parser/guard/`，Linux 的无后缀二进制也要求发布到同一路径，实际错误为目标已是目录；Windows 的 `guard.exe` 没有暴露这个冲突。报告 SHA-256 `383cf84f8cc5b257a741fb61a52b6874a03554f1258e6d15aca863c9c682ef54`，488 项输入已与原头 Git blob 核对，失败报告与日志保留。

修复仅把 guard 源码目录改为 `guard-source/`；二进制名、全部冻结 Source / 预期和语义 guard 检查保持。独立本机复现先向已有目录发布，确认退出 4 / E5001，再构建无扩展名的独立目标并以空 PATH 实际执行，语义 guard 通过。这是 Windows 上刻意使用无扩展名的发布对照，不冒称 Linux CI 已通过。

`a4b-unix-guard-parser` 专项通过：24 项语法、30 项普通类型 / 双后端 / 资源语义 guard、四个实际C/二进制观察器，116 命令 / 488 输入，报告 SHA-256 `7c4498372b3113afc848d539b3161978225ce9484668a31cd380f021b185a52c`。`a4b-unix-guard-core` 六核心通过。本文随后只追加失败与修复证据；需要新头 Linux Full 才能关闭托管失败，不以核心或该专项代替。

修复随后重基到 main `6569ff4`，纳入已合入的字节字面量和 A5.1 模块图；注册表冲突保留 `f0-module-graph` 与 `f0-resource-checks` 两项，11 份资源 / 求值模块与重基前逐字节相同。`a4b-main6569-guard-core` 六核心通过（498 输入 / 10 命令，SHA-256 `15b64998f2143fd6b792f46554715dd0bf68469010b7299498ffa02a8b18d0bd`），`a4b-main6569-guard-parser` 的 24 项语法 / 30 项 guard 和四个实际观察器通过（116 命令，SHA-256 `98afc832dde070e5f9b84d053c79016da314e63d1eb8ef8c74b68dae1e0fa7a3`）。该新快照的 Linux Full 将重新请求，不沿用前一轮失败结果。
