# M0 原生代码生成

2026-11-30，M0 已完成可行性验证链路：Cappu 源码 → 解析与名称解析 → 类型 / 线性所有权检查 → 带类型的检查后 IR → C11 → 本机可执行文件。后端直接生成函数、局部值、调用及分支；产物不包含源码解析器或字节码解释器。

## 构建与运行

需要 Rust 工具链及支持 C11 的 GCC 或兼容编译器。Rust 部分只有标准库依赖。Windows 默认使用 PATH 上的 gcc，其他平台默认 cc；可用 CC 环境变量或 --cc 指定编译器的可执行文件路径，路径与额外参数分开传递。当前实际验证平台为 Windows x86-64 / MinGW GCC 16.2.0；其他平台仍需各自运行验收。

在仓库根目录运行以下 PowerShell 命令。

```powershell
cargo build --release --offline
& ./build/stage0/release/cappu.exe build bootstrap/examples/native_pipeline.cappu -o build/native/native_pipeline.exe --bind acquire=issue --bind release=consume --bind open_session=issue --bind close_session=consume
& ./build/native/native_pipeline.exe --choices 11
```

示例先签发 Session，再独立获取两张带 Live / Reserved 能力的 Ticket；第一张在源码辅助函数中核销，Session 随后关闭，第二张由 main 返回。11 轨迹输出如下，资源身份 2 由返回值持有。

```json
{"status":"returned","value":{"Some":{"resource":2}},"issued":[{"id":0,"type":"Session","capabilities":["Live"]},{"id":1,"type":"Ticket","capabilities":["Live","Reserved"]},{"id":2,"type":"Ticket","capabilities":["Live","Reserved"]}],"consumed":[1, 0],"capabilities_consumed":[{"resource":1,"capability":"Live"},{"resource":1,"capability":"Reserved"},{"resource":0,"capability":"Live"}],"choices_used":2}
```

00 / 01 / 10 / 11 四条轨迹均已与解释器逐项对照。构建会同时保留 build/native/native_pipeline.c，便于审阅、调试和交给 C 工具链处理。也可仅导出 C：

```powershell
& ./build/stage0/release/cappu.exe emit-c bootstrap/examples/p1_cleanup.cappu --bind acquire=issue --bind release=consume
```

emit-c 的标准输出仅含生成代码。需要保存时应使用 UTF-8 文本写入方式。生成文件只依赖标准 C11 头文件及 C 运行库。Windows 产物是 PE 可执行文件，复制后不需要 Cappu 编译器、C 编译器、源码或生成 C 文件即可运行；操作系统的标准 C 运行库依赖仍由宿主工具链决定。

## 命令契约

- build <source> -o <executable>：检查完整源码后构建，旁路输出为可执行文件路径替换扩展名所得的 .c 文件。既有产物会在成功构建时替换；不会覆盖输入源码。
- emit-c <source>：完成同样的前端检查后输出一个完整 C11 翻译单元。
- 两者均接受 --entry（默认 main）及重复 --bind；所有 extern 都须绑定且签名匹配。入口不得有参数，允许有返回值，返回结果输出为 JSON。结果类型含引用（包括 `@static` 字节串视图）时没有可输出的 JSON 形式，解释器与原生后端在执行 / 生成前同样报告 E4001。
- build 额外接受 --cc <path>、--opt-level 0|1|2|3|s 和重复 --cc-arg <argument>。默认 C 编译参数为 -std=c11 -O2 -Wall -Wextra -Werror -pedantic；--opt-level 替换其中的 -O2，额外参数排在其后。F0 验收的查询驱动用 --opt-level 1 缩短 C 编译时间，用户程序与 Stage 0 参考程序仍按各自参数编译。参数经进程 API 传递，不拼接 shell 命令。相对编译器路径相对于调用目录解析，编译器参数中的相对文件路径相对于产物目录解析。
- 原生程序接受 --choices 01... 和 --fuel N，与解释器的测试宿主选择及默认 100000 步预算一致。静态检查和宿主绑定在构建时完成。

编译器使用同目录临时文件，C 编译失败或成功却没有输出时不替换既有可执行文件；临时文件会清理。两个最终文件各自发布，不承诺 .c 与二进制之间的双文件事务。CLI 错误或 I/O 读取失败返回 2，源码错误返回 1，宿主配置 / 执行错误返回 3，C 工具链启动、编译或产物发布失败报告 E5001 并返回 4。源码错误在调用 C 编译器前拒绝。

## 实验性表示

本轮只定义 M0 测试宿主的后端表示，不冻结完整语言 ABI。

| M0 值 | C11 表示 |
| --- | --- |
| 调用期 &T / &mut T | const T* / T*，真实字段 / 子对象地址；能力只检查所需子集，不转移原所有权；独占引用可更新固定 Copy 存储；[范围与限制](references.md) |
| 闭合 struct | 按声明顺序的 C 结构与完整子对象；单位 / 空结构擦除存储，逻辑类型与值形状保留；size / align / offset 有 C11 静态断言 |
| bool / i32 / u8 / u32 / usize | C _Bool / int32_t / uint8_t / uint32_t / size_t。usize 宽度在编译时检查。算术和整数转换先检查定义域。 |
| void | C void；单位参数、局部值和载荷不分配存储，表达式效果仍保留 |
| 普通数据 class | 真实有序成员与完整子对象，无隐藏对象头 / 类型标签；名义实参身份由静态检查保留，零存储值按值传递时擦除 C 存储 |
| 空资源 class 签名 | 每个名义类型独立的结构体，内含 size_t 票据身份；表示测试宿主的不透明资源句柄 |
| Option<void> | 仅含 uint8_t tag 的结构体 |
| Option<T>，T 非 void | uint8_t tag 加显式 union，其中 Some 成员保存 T |
| 能力集合 | 静态类型和所有权检查信息；不加入资源值字段，测试账本另存各身份的初始 / 活跃 / 已核销能力；辅助数组不受机器字宽限制 |

Option 的 0 / 1 分别表示 None / Some。只在标签为 Some 的分支读取载荷；嵌套 Option 递归表示。当前不进行 niche 压缩。C 编译器决定该实验性表示的对齐与填充；资源票据字段并不代表语言中空 class 的最终物理布局，普通数据 class 已有真实字段，但完整类 ABI、FFI 及用户 union 构造能力仍未提供。完整库变体与语核 union 的表示正确性仍有单独义务。

每个可达的源码函数生成独立的 C 函数。可达性从入口、清理辅助函数（析构）和能力检查出发，沿生成 C 中的 `cp_fn_<id>(` 调用计算；凡被保留文本命名的函数都保留，只省略翻译单元从未引用的定义。前端仍检查全部函数，省略不改变程序行为，只缩短 C 编译时间。单位参数擦除后仍按从左到右的源码顺序计算全部实参。Copy 局部在读取时取值，后续实参、运算项或构造字段可修改原槽位。match 的标签分支、提前返回、词法作用域和静态不可达臂直接展开。后端读取前端保存的表达式类型，仅翻译已检查的可达表达式；不会重新推测所有权裁决，也不会把返回后的未检查代码翻译成可执行代码。

## 验收与边界

```powershell
cargo test --workspace --offline
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --offline -- -D warnings
python formal/verify_bootstrap.py
```

最近一次全量验收包含 297 项 Rust 测试，其中 [11 项原生测试](../../bootstrap/tests/native.rs)实际调用 C 编译器并运行产物，缺少编译器会失败。测试覆盖 P1 成功 / 空分支、四种双获取轨迹、多个能力和名义类型、返回新资源、嵌套 Option、作用域与遮蔽、单位擦除及实参顺序、不可达代码、逐步燃料诊断、含空格和 Windows 规范化路径、失败时保留旧产物、错误源码不产生目标，以及脱离源码与工具链运行。新增 [13 项拥有调用验收](../../bootstrap/tests/owned_calls.rs)核对原输入保持、可选载荷与新旧身份；新增 [11 项结构验收](../../bootstrap/tests/records.rs)覆盖透明别名、子对象、零存储与布局不匹配；默认使用 O2，另有 O0 构建验收。新增 [11 项控制流验收](../../bootstrap/tests/control_flow.rs)覆盖赋值、分支、循环、资源回边与逐步燃料对照。新增 [8 项标量测试](../../bootstrap/tests/scalars.rs)分别构建并运行多份算术 / Trap / 短路边界源码；另有 [5 项深度回归](../../bootstrap/tests/execution_depth.rs)覆盖组合深度、作用域返回与调用图上限。

该链路达到“资源子集可检查并生成独立本机程序”的 bootstrap 可行性里程碑。它没有实现完整语言、自托管编译器或 stage 1 / stage 2；标量、闭合字段布局、部分移动和最小循环已有 M1 子集；调用期共享引用已有[首个子集](references.md)；其余借用、通用泛型、active pattern、行多态及完整拥有参数转发仍按 [M0 范围](m0.md)与[路线图](../roadmap.md)推进。

Rust 前端、C11 翻译、测试宿主运行库及外部 C 工具链均属于当前可信基。测试账本验证每个签发身份的每项初始能力恰有一个返回持有者或一次核销，可检查执行结果，但不替代翻译证明。[受限 Coq 投影](coq-projection.md)仍只证明其目标程序的裁决；它不覆盖 C11 后端或原生二进制的语义保持性。

非 Copy 字段与部分移动另有 [13 项专项验收](../../bootstrap/tests/partial_records.rs)，覆盖资源身份、内嵌路径、剩余字段义务、临时投影、分支 / 回边和燃料一致性；M1 综合程序四轨迹已接入统一入口。另有 [13 项聚合摘要验收](../../bootstrap/tests/owned_summaries.rs)验证精确归宿、条件核销与原生守卫故障注入；另有 [12 项逐能力验收](../../bootstrap/tests/partial_capabilities.rs)，覆盖部分跃迁、条件载荷、无能力空壳、70 能力和原生故障注入。

[10 项不可达类型验收](../../bootstrap/tests/unreachable_types.rs)检查死路径错误的静态拒绝、无资源 / 算术运行效果、短路与 CLI 无产物；[目录隔离回归](../../bootstrap/tests/artifact_dirs.rs)验证 PID 重用与并行运行不会混入旧产物。

[16 项共享引用验收](../../bootstrap/tests/shared_references.rs)覆盖真实子对象 / 字段重借用、能力最小要求、部分移动、实参冲突、深调用与燃料位置；均实际构建并执行原生产物。[R07 首个子集](references.md)已经通过统一验收，一般返回 / 聚合引用、动态存储归宿和共享存储源码模拟仍待完成。

调用期独占 &mut T 现生成 T*，固定 Copy 字段经真实原地址更新；[16 项专项验收](../../bootstrap/tests/exclusive_references.rs)验证独占冲突、可变 / 共享重借用、原资源义务、调用后 Copy 事实失效、部分移动与燃料对照。源码 profile 仍报告范围不支持；直接局部引用与最后使用已接通，固定返回来源已接通，固定存储交换已接通，一般 / 聚合来源及动态存储转移待做。

[18 项局部引用验收](../../bootstrap/tests/local_references.rs)验证持久命名引用、共享复制 / 独占移动、最后使用后恢复所有者访问、父子重借用、分支 / 匹配 / 循环及已求值实参锁；全部正例实际构建和执行原生二进制，并与解释器核对，另有逐步燃料位置对照。来源和活跃性只参与静态检查，原生表示仍是实际存储地址。

[17 项引用返回验收](../../bootstrap/tests/returned_references.rs)实际构建执行共享 / 独占视图、32 层返回、来源锁与两类摘要组合；固定来源由返回指针与原参数路径复核。把生成 C 的返回地址故意换成另一同类型字段，原生守卫须报 E4003。该守卫不替代 C11 翻译正确性证明。

[18 项借用存储验收](../../bootstrap/tests/borrowed_storage.rs)实际执行固定槽 / 字段交换、双借用根、可选四轨迹、转发与部分核销；C11 先快照入口身份，再核对出口固定类型和路径。原生故障注入把新槽故意写成旧票，守卫须报 E4003。replace 生成真实临时值和原位置赋值，不添加标记位或隐式资源核销；源码 / 目标存储模拟仍待完成。

本轮固定借用存储的统一报告（本地报告 `045cb998541d4eabac2026b0c8610d9c`）八项门槛全部通过，含 243 项 Rust、两份实际原生清单及 Coq 两个源码范围 / 核心审计。157 份验收输入哈希已在补充文档证据前逐项复核；报告与编译器 / 清单哈希见 [roadmap](../roadmap.md)。借用存储仍不在现有源码模拟证明范围内。

[21 项普通泛型验收](../../bootstrap/tests/generic_functions.rs)实际执行完整资源 / Option 路由、泛型交换、Copy 读取、零大小实例及逐步燃料，区分字段重排和能力集合的缓存键。名义数据模板已另行接通，析构及单态化源码模拟仍待完成，详见 [R08 子集](generics.md)。函数与透明结构阶段报告（本地报告 `46ce75571c3e4be5b80dfcb03a5d4556`）八项门槛全部通过，含 282 项 Rust、47 份固定源码的裁决验收及正例实际本机执行；泛型专项还逐步核对燃料位置。

R3-F1 的共享非 Copy 死路径访问修正已通过统一验收（本地报告 `90f1a1d18ec447f093a95741c5f1105a`）八项门槛：264 项 Rust、44 份固定源码的裁决验收及正例实际原生执行、两个源码 profile 和全部核心审计。10 项不可达专项包含共享字段 / 临时引用和五类 CLI 入口；本修正不扩大 Coq 语义覆盖。

R3-F2 新增的空状态精度对照已通过泛型专项：具体最低视图、泛型完整见证和显式存储接口的差异分别固定，实际执行自路由入口 None 补入 Some 后核销。此次仅增加回归及说明，21 项泛型专项、格式与严格 Clippy 已通过；不将旧全量报告改记为包含新增测试。

[17 项透明结构模板验收](../../bootstrap/tests/generic_records.rs)实际执行完整字段 / 部分移动、泛型交换、布局与别名、phantom / 零存储及共享图。具体实例沿用普通 C11 类型及布局断言，没有泛型运行期类型表。本单元统一验收（本地报告 `46ce75571c3e4be5b80dfcb03a5d4556`）八项门槛全部通过，含 282 项 Rust、47 份固定源码裁决与正例实际原生执行。170 份输入哈希已复核一致，详见[结构子集](generic-records.md)。

[15 项名义数据类验收](../../bootstrap/tests/nominal_data.rs)实际执行字段 / 子对象、完整泛型实参、线性路由、闭合 affine 交换和零存储按值传递。数据类不绑定宿主签发，不增加对象头，也不从 Copy 字段推出类 Copy。类型图保留 phantom 实参但不增加其拥有义务；零存储审计不生成非法的 C void 参数。本单元统一验收（本地报告 `5c4d767faefe49f7a5452c4b58bc9c24`）八项门槛全部通过，含 297 项 Rust、50 份固定源码裁决及正例实际原生执行；191 份输入哈希已复核一致。实际析构 / 分配及源码模拟仍未接通，见[实现范围](nominal-data.md)。
