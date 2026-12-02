# F0 组件实现与验收

本文记录用 Cappu 编写的 F0 编译器组件：接口、固定输入、观察格式及验收证据。概览见[编译器说明](../../compiler/README.md)，后续阶段见 [F0 后端交付链路](f0-backend.md)，需求盘点见 [F0 组件需求](f0-requirements.md)。

## F0 词法组件

[项目清单](../../compiler/cappu.toml)提供 [Source](../../compiler/src/source.cappu) 和 [词法器](../../compiler/src/lexer.cappu)。Source 接收拥有的字节向量，验证 UTF-8 并从原字节计算行列。词法器借用 Source，返回拥有的 token 序列或结构化诊断。token 保存种类和原字节的半开区间，词素可由 Source 对应范围取得。行与列从一开始，按 Unicode 标量计列。CRLF 的 LF 开启下一行。词法子集支持 ASCII 标识符、整数词素、最长双字符运算符、行注释及嵌套块注释。

```powershell
build/stage0/release/cappu check compiler/cappu.toml
python verify.py --full
```

[词法固定输入](../../compiler/fixtures/lexer.json)的 C01–C04、C09–C13 和 C19–C20 由统一验收的 F0 lexer 门槛执行。验收驱动仅把输入字节填入向量，并通过普通 Cappu 调用读出 token 和诊断。它将实际拼写、位置、EOF 和诊断与固定预期核对，并对照解释器及独立 C11 程序。报告保留原输入、生成 C、二进制和实际返回结构。

统一验收（本地报告 `ba4a83a1cdc943b483dfbf9ddb223d4c`）的九项门槛全部通过。额外压力探针在解释器及独立本机程序上处理 64 层嵌套注释和 512 个 token，两端的边界、结果及分配轨迹一致。

## F0 解析组件

[解析器](../../compiler/src/parser.cappu)接收共享 Source，词法扫描后构建扁平 AST。函数、参数、块、语句、表达式和子节点链接各由动态向量保存。表达式通过显式标签区分整数、名字、二元运算及调用。子节点用索引连接，原字节跨度仍引用同一个 Source。

首轮语法支持函数、带类型注解的形参列表、可选返回类型、分号语句、return、嵌套块、括号和调用，以及按优先级结合的算术、比较和布尔二元运算。整数字面量使用无符号十进制写法，AST 保留数字 token。解析不按 i32 或宿主机器字预先限值；类型确定后的数值范围检查已接入 [B02](f0-typed-ir.md)。词法器保留的其他词素仍可能收到语法诊断。表达式和块以动态栈处理嵌套，各自在超过 1024 项栈上限时报告字节位置。

C05–C08、C14–C18、C21 和 C79–C86 进入独立解析门槛。驱动按原 AST 的索引读出浅层记录，在验收端重建结构并逐项对照固定预期。输出观察会消费表达式向量。验收检查索引范围、重复归属、不可达记录和两端一致性。

统一验收（本地报告 `4fb14f50d42b470e8e7df062478c5348`）十项门槛全部通过。独立深度探针在两种执行路径解析 1024 层括号，并对第 1025 层返回同一字节位置的诊断。

**A2 控制流语句。** 语句另支持 `let name[: type] = value;`、`let mut`、对单个名字的赋值、`if` / `else if` / `else` 及 `while`。语句记录增加 name、type_name、then_block、else_block，种类编号依次为 4 let、5 let mut、6 赋值、7 if、8 while；`else if` 存为只含一个 if 语句的 else 块。块栈记录待完成的 if / while，并与原有块共用 1024 层上限，因此不依赖递归。关键字只在语句开头起作用：语句开头的 `else`、`mut` 等关键字（含 `else = 1;`）报 expected_token；在函数名、形参和 let 名字中仍按名字解析，由 B01 以保留名称拒绝（code 8）；出现在表达式中则按普通名字查找，找不到时报 code 4。文件驱动的语句数组相应扩展为六项。C134–C143 与 C254–C256 覆盖这些形式、三分支 else-if 链后的后续语句、嵌套组合，以及缺少条件块、悬空 else、关键字赋值、缺分号和未闭合循环的字节诊断。

## F0 文件驱动

[main.cappu](../../compiler/src/main.cappu)从真实文件取得源码，调用同一份 Source 和解析器，把 AST 序列化至新建的 JSON 文件。读入、UTF-8 验证、解析和序列化都由正常返回路径释放拥有值。构建及运行示例：

```powershell
build/stage0/release/cappu build compiler/cappu.toml -o build/f0/cappu-f0.exe
build/f0/cappu-f0.exe --input build/f0/input.cappu --output build/f0/tree.json --fuel 3000000
```

先创建输入文件，例如内容为 `fn main() -> i32 { return 2 + 3 * 4; }`。首轮解析语法见上节。输出路径须尚不存在。运行产物不依赖 stage 0、编译器源码或外部 C 编译器。

进程 stdout 沿用 Stage 0 的 JSON 观察格式，其中 `value` 为 `{stage, code, position}`。进程退出码等于 stage。0 表示成功，1 表示输入 I/O 错误，2 表示无效 UTF-8，3 表示词法 / 语法错误，4 表示输出失败。I/O code 沿用[文件端点](../bootstrap/vector.md#stage-0-文件字节接口)，输出序列化申请失败使用 code 4。语法诊断 code 来自解析器，position 为从一开始的行列及从零开始的字节偏移。无源码位置时 position 为 None。缺路径、已有输出及分配失败均可观察。

目标文件保存六个数组，顺序为 functions、parameters、blocks、statements、expressions、links。token 为 `[kind,start,end]`，range 为 `[start,count]`，可选值使用 JSON null。

| 表 | 每项格式 |
| --- | --- |
| functions | `[name_token,parameter_range,result_token_or_null,body_index]` |
| parameters | `[name_token,type_token]` |
| blocks | `[statement_link_start,statement_link_count]` |
| statements | `[kind,item_index_or_null,name_token_or_null,type_token_or_null,then_block_or_null,else_block_or_null]`，kind 1–8 见上文 A2 说明；while 的循环体存于 then_block |
| expressions | `[original_index,kind,integer,token_or_null,left,right,argument_range]` |
| links | 节点索引 |

其他表按原索引排列。表达式通过末尾移出消费，文件按原索引逆序输出，并在每项保留 original_index。词素按 token 的字节区间从输入取得。此格式用于首轮组件验收，尚非稳定的编译器交换 ABI。

统一验收的 `f0-driver` 门槛用真实文件重放全部解析用例，重建并对照同一组固定 AST / 诊断；另覆盖输入缺失、已有输出、读入与序列化申请失败、无效 UTF-8。路径含空格，独立产物在 PATH 为空时运行；两端的结果、进程退出码和输出文件逐字节对照。

统一验收（本地报告 `b0df6d1f62e446e6bff5534a0eab9d1b`）十一项门槛全部通过，覆盖 402 项 Rust、72 个 bootstrap 固定用例、18 个组件输入和 14 个真实文件驱动场景。报告记录的 277 份输入哈希已逐项复核；验收后只在本文与路线图登记结果。

## F0 名称与签名绑定

[bind.cappu](../../compiler/src/bind.cappu)已接通 B01 的单文件子集。入口消费 Source，在 Cappu 中解析并建立函数 / 参数表，解析前向函数调用和参数遮蔽，保留名字与原表达式索引的对应，生成依赖在前的无环函数顺序。类型名目前解析为 void、i32、bool、u8、u32、usize；true / false 作为布尔字面量。函数 / 参数声明拒绝 stage 0 的保留名称及单独的下划线，内建整数类型名仍可在值名称空间使用。参数索引相对于所属函数，函数索引保持源码声明顺序。

Program 私有地拥有原 Source、AST 表和绑定结果，调用者不能分别传入另一份 Source 与 AST。只读查询提供签名、参数、绑定、表达式及原位置，供 B02 使用；不为名称复制源码文本。AST 的非 Copy 表达式按值移出后保存为浅层记录，原索引不变。取舍见 [D043](../design-discussions.md#d043)。

C22–C43 固定输入覆盖前向调用、内建类型、参数遮蔽与函数作用域、布尔常量、空文件、重名、未知类型 / 名称、参数不可调用、直接 / 间接递归、保留名称和绑定存储申请失败。整数、二元结果及调用结果不可作为函数调用时，诊断定位其实际 token。绑定入口错误码 1–8 分别表示函数重名、参数重名、未知类型、未知名称、不可调用、调用环、存储申请失败和保留声明名称；解析失败用 32 加解析器错误码转交。错误携带原字节偏移及行列。

**A2 局部变量。** B01 按块作用域维护局部变量栈：let 的初值先于新名字绑定，因此 `let x = x;` 中的右侧找不到新 x；内层块结束时移除其局部变量，同名局部变量可遮蔽外层局部变量及参数。局部绑定的种类为 4，索引是其 let 语句。赋值目标另存于 targets 表，只能是可变局部变量；写入不可变局部变量、参数或函数名报新错误码 9，未知名字报 4。C144–C154 与 C257–C259 覆盖嵌套块、循环与分支中的局部变量及赋值，内层不可变遮蔽、分支之间及函数之间的作用域隔离，以及上述错误，并与 stage 0 的裁决对照。B02 在 A3 接入前对 let、赋值、if、while 统一报告错误码 10，C155–C158 固定该边界；stage 0 对这些源码接受，差异属于实现进度而非语言裁决。

统一验收的 f0-binding 门槛独立对照签名、参数范围、每个名字的目标、原表达式、源码位置和依赖顺序，检查没有未观察的参数记录。输入是普通源码，宿主只装入字节和观察实际结果。B01 不检查实参数量 / 类型、运算和返回类型，也不建立资源义务；这些继续属于 B02 / B04。现有文件驱动仍输出解析 AST，尚未成为语义检查或代码生成入口。

## F0 标量类型化 IR

[typed.cappu](../../compiler/src/typed.cappu)消费 B01 的 Program，检查标量表达式、实参及返回，确定整数类型后按原词素核对目标值域，随后生成左到右求值、短路汇合及返回指令。全体节点接受类型检查，确定返回后的源码不生成执行指令。源码、绑定及 IR 由同一个私有 Program 拥有，诊断沿用原字节位置。

统一验收新增 f0-typed 门槛，C87–C133 共 47 项固定输入分别由解释器与实际本机检查器处理。验收独立核对类型、指令数据流和源码位置，并按固定结果 / 调用顺序 / Trap 重放 IR。详细接口、指令格式与证据边界见 [B02 标量类型检查与 IR](f0-typed-ir.md)。生产 C11 生成及资源检查仍属于 B03 / B04，现有文件入口仍只输出 AST。

## 修正与验收记录

R3G-L2 已统一词法空白集合为 SP、HT、LF、FF、CR，VT 报 unexpected_byte。C19 检查拒绝及位置，C20 对照五种有效空白，C21 检查词法错误经解析器和文件驱动传播。专项对照（本地报告 `review-l2-0omx5o94`）通过 11 个词法、10 个解析和 15 个真实文件驱动场景，并核对 stage 0 的对应接受 / 拒绝。

解析观察记录现保留整数 token 和调用的左括号 token，名称 / 二元节点保留原名字 / 运算符 token。解析和文件驱动验收核对这些字节区间，后续诊断与 IR 无需猜测表达式位置。

B01 统一验收（本地报告 `211b3f2e566c424a8f632d0aa9edeb33`）十二项门槛全部通过，含 417 项 Rust、18 项验收驱动测试、72 个 bootstrap 固定用例、11 个词法、10 个解析、22 个绑定及 15 个真实文件驱动场景。两套源码投影分别通过 17 / 25 与 17 / 18 项，17 个 Coq 核心模块通过无假设审计。基线 a54edf4 加工作区快照，291 份输入哈希复核一致；验收后仅在编译器 README 与路线图登记结果。本报告尚不包含 B02 类型化 IR 或 C11 代码生成。

保留声明名修正新增 C44–C78，核对 33 个保留名称、参数位置及整数类型名作为值名的对照；每项另执行 stage 0 裁决。原有 22 项（本地报告 `f0-keywords-mgitmahe`）及新增 35 项（本地报告 `f0-keyword-controls-5b7oom3t`）均通过解释器和独立 C11 验收。名称比较使用原字节的两段精确编码和长度，不以有碰撞的摘要判定。


整数 token 的调整按 [D044](../design-discussions.md#d044) 保留完整十进制拼写，不在解析时累加到有限整数中。文件驱动直接从原 Source 写出规范十进制 JSON 整数，去除多余前导零；不把大数转换为宿主整数或浮点。表达式表的整数槽仍为精确的 JSON 数字，Cappu 观察记录不再含预解析的 integer 字段。现有 C05 / C06 / C14 / C17 文件输出逐字节保持。

C16 仍是 i32 上下文的非法程序，但解析本身现应成功，最终值域错误留到 B02；stage 0 的拒绝另有固定对照。新增 C79–C86 包含 u32 / usize 上下文、超过 64 位的词素、前导零、256 位数字与非法后缀。语法 AST 接受某词素不表示整个程序已通过类型检查。B02 的后续固定输入另检查这些值域边界。

整数词素单元全量验收（本地报告 `1ea4496ef1c04b54b40f4f96a7afeed5`）十二项通过，包含 417 项 Rust、19 项验收驱动测试、72 个 bootstrap 固定用例、11 个词法、18 个解析、57 个绑定和 23 个真实文件驱动场景。两套 Coq 轮廓通过 17 / 25 与 17 / 18 项，17 个核心模块无假设审计通过。基线 878ee0e 加工作树快照，291 份输入哈希复核一致；验收后只在编译器 README 和路线图登记结果。本报告尚不包含 B02 类型化 IR 与最终值域检查。
