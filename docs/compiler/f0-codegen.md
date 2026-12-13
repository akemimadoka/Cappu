# B03 标量 C11 后端

[Cappu 生成器](../../compiler/src/c11.cappu)已接通 B02 的标量 IR：生成实际 C 函数、临时值、短路分支及检查算术，随后由宿主调用 C 编译器。A1（[issue #19](https://github.com/akemimadoka/Cappu/issues/19)，PR #31）仍基于 A0 PR #6，合入前须重基、独立复审和全量验收。当前选定 64 位宿主和单文件、无环直接调用子集；[A3](f0-control-flow.md)已扩展 let / 赋值 / if / while；资源 / 聚合、多文件接口和自托管仍在后续阶段。

## 构建与运行

独立入口位于 [c11-driver/cappu.toml](../../compiler/c11-driver/cappu.toml)。原 [compiler/cappu.toml](../../compiler/cappu.toml) 的 main 仍是 AST 文件驱动。

```powershell
New-Item -ItemType Directory -Force build/f0-c11
build/stage0/release/cappu build compiler/c11-driver/cappu.toml -o build/f0-c11/cappu-c11.exe --cc gcc
build/f0-c11/cappu-c11.exe --input build/f0-c11/input.cappu --output build/f0-c11/program.c --fuel 50000000
gcc -std=c11 -O0 build/f0-c11/program.c -o build/f0-c11/program.exe
build/f0-c11/program.exe
```

输入例如 `fn main()->i32{return 2+3*4;}`，最后一个程序返回 JSON 中的整数 14。C 输出路径须尚不存在。Cappu 入口负责读入、UTF-8、B01 / B02 检查和 C 生成；宿主只调度工具链，不分析用户源码、不生成用户程序的 C。自动化验收命令如下：

```powershell
python tools/quick_check.py --gate f0-c11
python -m compiler.verify_c11 --cappu build/stage0/release/cappu.exe
python compiler/tools/pack_c11_templates.py --check
```

`f0-c11` 只进入全量注册表，依赖本次 release 编译器和 C 工具链。独立命令支持 `--cc` / `--timeout`，报告为 scoped；普通核心只运行 Python 协议与模板同步控制。缺工具或超时标记 incomplete，不计作通过。完整合入门槛仍是 `python verify.py --full`。

## 生成规则

`c11::emit(&typed::Program)` 借用同一份拥有 Source、绑定及 IR 的 Program，返回拥有输出字节的 Buffer 或诊断。调用方不能把另一份源码与 IR 拼接。仅接受 target_bits=64；生成 C 的静态断言核对八位字节和 64 位 size_t。该内部调用约定不构成公开互操作 ABI，也不扩大 B02 的已定义子集。

生成器按稳定数字身份命名函数、值槽及标签，先声明原型，再按显式指令写出赋值、调用、goto 和返回。所有实参和二元操作数按 IR 的左到右顺序先求值，C 实参中只读取已求出的值。短路 guard 复制左值并跳过右侧指令，未跳过的路径在汇合前完成右值；返回后的无执行指令节点不生成运行代码。产物不解释 IR 表，也不调用 stage 0。

一次线性计划建立表达式到局部槽、指令范围、参数压缩位置和最大实参区。非 void 临时值、独立局部槽及一个可复用实参区放在堆帧中，避免每次调用在 C 栈建立与整个程序规模成正比的数组。调用只接收一个内部参数区指针，非 void 返回使用实际标量类型；void 形参和结果无存储，但其实际参数的求值和 Trap 保留。每个返回先保存结果，再释放当前帧。参数区在被调函数返回前由父帧保有，不会被子调用覆盖。

i32 加、减、乘先在 int64_t 中运算并核对值域；除法 / 余数先拒绝零除数和最小值与 -1 的组合。无符号加、减、乘在操作前检查上界、下界或商界，除法 / 余数先检查零。字面量沿用已定型的原始十进制词素，去除前导零，使用相应的 C 整数常量宏，不经宿主整数或浮点中转。

[运行时模板](../../compiler/templates/c11/runtime.c.inc)提供检查算术、帧、执行边界及标量 JSON；[固定短语](../../compiler/templates/c11/tokens.json)保持可读。这些固定 ASCII 在开发时由[打包工具](../../compiler/tools/pack_c11_templates.py)转成 u32 字块，生成 [c11_text.cappu](../../compiler/src/c11_text.cappu)。工具不读取用户源码或 IR；实际编译时，选择操作、组织指令和写出 C 均由 Cappu 完成。核心检查拒绝模板与打包结果不同步。

## 来源与运行边界

B02 的 `Node.start/end` 保留原 token：二元节点指向运算符，调用节点指向左括号。`typed::origin(program,index)` 则在 O(1) 时间返回表达式起始 token 字节，用于运行诊断。例如 `1/0` 指向 `1`，`(1)/0` 和 `((1/0))` 指向最外层左括号，`1+(2/0)` 指向内层分组。分组只更新其根节点的来源，不替换原 token，也不改变 AST 文件格式。

生成 C 内嵌同一 Source 的原始字节，只在发生 Trap 时扫描前缀，按 UTF-8 字符计算列、按 LF 计算行，保留 CRLF 的既有语义；不会在生成每条指令时重复扫描整个源码。执行时不再读取原文件。整数域错误打印一个 E4010 及原行列，退出 3。

生成程序在解析参数前把 stdout / stderr 设为二进制模式（仅 Windows），与 Stage 0 原生运行时一致，LF 不会被改写为 CRLF。默认燃料为 100000，可用 `--fuel N` 指定；燃料计量按本后端的指令执行，不保证与种子逐 tick 相同。当前 C 调用深度上限为 128，帧申请失败、大小界限、深度或燃料耗尽统一为 E4004，和语言整数域错误分开。Trap 迭代释放已建立的堆帧。参数错误退出 2，运行 Trap 退出 3；成功输出完整的空资源效果和标量值 / null，不把这些实现边界报告为静态语言拒绝。

## 生成入口状态

stdout 的正常结果仍为 `returned` 观察，其中 value 是 `{stage,code,position}`。成功退出 0，正常失败退出 `10 + stage`，避免与种子 / 本机执行器的诊断状态重叠。位置是原 UTF-8 的字节、行、列，或者 None。

| stage | 退出码 | 含义 |
| --- | --- | --- |
| 0 | 0 | 成功生成 C |
| 1 | 11 | 输入 I/O，code 沿用文件端点 |
| 2 | 12 | 无效 UTF-8，code 1 |
| 3 | 13 | B01，含以 32 加解析错误码转交的语法诊断 |
| 4 | 14 | B02 类型检查 |
| 5 | 15 | 后端接口或内部生成诊断 |
| 6 | 16 | 输出 I/O，已有输出保持 |

后端 code 1 表示缺少 main，位置为字节 0；code 2 表示 main 有参数，位置为名字。它们是合法源码的入口接口边界。code 3 为生成存储申请失败，4 为检查后 IR 不符合前置条件，5 为未支持的目标宽度，6 表示 main 返回共享引用、位置为名字（入口结果没有可打印形式；Stage 0 的解释器与原生后端在执行 / 生成前同样以 E4001 拒绝，见 [原生后端](../bootstrap/native.md#命令契约)）。前端或后端错误均不写目标文件；失败的字节 Buffer 也不能写出截断的 C。

## 固定验收

[来源场景 C159–C168](../../compiler/fixtures/source-origins/cases.json)在元数据实现前冻结，覆盖括号、运算符 / 起点、调用、void、参数及 UTF-8 / CRLF。为避开 A2 的 C134–C158，旧 C134–C143 仅迁移编号，清单保留映射，源码及预期未变。`f0-origins` 分别在 VM / 本机执行真实 Cappu 查询及原程序参考，严格核对全部来源、补零槽、完整 JSON 类型 / 空效果和单一诊断。

[后端场景 C169–C253](../../compiler/fixtures/scalar-backend/cases.json)的 85 项在生成器实现前冻结，激活时保持全部源码、结果与诊断记录逐项相等：31 N01 正例、22 N02 反例、30 N03 Trap、两个入口边界。N02 复用原 C23 / C24 / C27 / C28 及已有类型化反例，`frozen_from` 保留来源；种子的诊断坐标单独固定，不强行与 B02 的诊断位置合并。冻结块之后只允许追加 `verify_scalar_reference.EXTENSIONS` 登记的扩展用例，每项标明所属任务，并按同组规则检查；冻结块的 85 项及组计数不变。当前扩展为 B7 的 C1120（`b'z'+1` 返回 123）和 C1121（`b'\xff'+1` 在左操作数起点触发 E4010）：生成器对字节字面量输出 `lexer::byte_value_at` 的解码值，不复制原拼写。B38 追加 C1195–C1199 与 C1404：两项 N01（计数、子切片、空字节串与解引用组合返回 2；转义字节经形参和局部取得 9）、两项 N03（括号内越界下标与反向子范围的 E4006）和 main 返回 `&[u8]` 的入口边界 code 6，以及 C1404（死分支中的形参返回不影响静态字节串返回，结果 2）；聚合 C11 门槛不导入这些仅标量流水线支持的用例。

**B38 共享切片。** `&[u8]` 生成为 `cap_slice`（字节指针与 64 位长度），`&u8` 生成为 `const uint8_t *`，二者加入标量值槽联合体。每个被求值的字节串在块作用域生成解码后的 `static const` 数组（末尾补 0，空串也有存储），因此不可达的字节串不产生未使用的常量，返回的切片在函数退出后仍有效。`slice_len` 直接读长度，`slice_get` / `slice_subslice` 调用仅在使用时输出的 `cap_slice_get` / `cap_slice_sub` 检查界限，越界以 E4006 和 Stage 0 相同的消息在调用来源处 Trap；运行时把 Trap 输出整理为带消息的 `cap_fail`，原有 E4010 / E4004 文本不变。

[生产验收器](../../compiler/verify_c11.py)构建真实 Cappu 生成器，再分别以 VM 和复制后的独立本机执行读取每项真实输入。成功生成的两份 C 必须逐字节一致，随后实际编译其 C，复制用户二进制、在独立目录和空 PATH 运行，并与固定预期及种子解释器核对。错误阶段、code、位置及文件不存在也须精确符合预期，不能把执行器 Trap 当作静态拒绝。另覆盖输入缺失、无效 UTF-8、语法错误、读入申请失败、已有输出保持、生成程序燃料 / 参数错误，以及字节输出申请失败时不创建部分 C 文件。

[种子参考验证器](../../compiler/verify_scalar_reference.py)继续可单独运行，它即使处理 active 清单也只标记 `seed-only` / `cappu_c11_producer_verified=false`。完整观察协议由 [verify_protocol.py](../../compiler/verify_protocol.py)共用：拒绝 bool / int / float 混同、缺字段、隐藏资源效果、重复键、非有限数值和额外诊断。核心控制还检查模板同步及资源错误类别。

## 验收证据与范围

首个实际生产报告 `a1-c11-first-producer` 通过 85 项、五项 I/O 和两项执行控制，共 394 命令；344 个输入及 270 次 C / 本机 / 源码哈希核对通过。报告 SHA-256 为 `1851f96335f31ad6121d2ffb66213b63b195a6872a567b92fbb0cc65866068ee`，种子 SHA-256 为 `43f409b9d2946615073b78ce0ec2dd6f7a8e484c745d6285ca3b8731d5c6d608`。该报告在清单激活前、基于 `752bbbe` 加生成器工作区快照执行；使用冻结清单 SHA-256 `d1867231120983b0cf4f9e55566e4a6ef09ab2980119615464b9cf64713f5cb1`，随后只激活元数据、加入注册表及输出缓冲失败控制，未更改 85 项预期。

最终注册表专项 `a1-c11-registered-scope` 的 release、规模、AST 驱动、来源和 C11 五门槛通过：规模 10、原 AST 驱动 23、来源 10、C11 85 场景及额外控制，共 538 命令。345 个输入与 400 次输入 / C / 本机哈希检查通过，报告 SHA-256 为 `07cd73d7d5d48eeaa2a777c4e88cba4ae8a29868afaa729c5b85899c35d4cd09`，active 清单 SHA-256 为 `f42e96672f53ca7e48a8666554ec6d20ab372695558de00fbbad1d950a5f844d`。基线仍为 `752bbbe` 加最终实现工作区快照，之后仅整理状态与本文；核心五门槛及 27 项编译器 Python 控制通过。独立复审和合入前全量另在 PR #31 跟踪。

上述报告只覆盖所选门槛，`complete_acceptance=false`；未运行当前最终提交的全量之前，不作为合入通过。标量 C11 已能独立运行用户程序，但资源 / 聚合 / 清理计划、多文件、构建驱动与完整 F0 / 自托管仍待后续工作；控制流扩展见 [A3](f0-control-flow.md)。Coq 证明没有因该后端的执行回归而扩大到 C11 翻译保持性。

### A0 合入后的重基验收

2026-12-05，#6 按用户授权合入后，将 A1 的八个提交从旧 A0 头 `f2726ed` 重基到 main `31809775c34f4d95bbfdbb81d168e281894f4756`。重基头 `abf69d5` 的 `compiler/` 与原 A1 头 `9f4ed38` 逐字节相同，八份编译器补丁的 range-diff 全等；冲突只在工作计划及验收说明。保留 main 新 workplan 和六项核心，新增的来源 / C11 门槛仍仅进入 Full。

`a1-main318-core` 的六项核心通过（388 输入 / 10 命令，报告 SHA-256 `9fca217e8324e796e46e6c37c164702f1f03bc19022b85e2a2d58f26cfe0059f`）。`a1-main318-native` 重新构建 release，10 来源场景、85 后端场景及 I/O / 执行控制通过，包含实际生成、编译和空 PATH 独立运行的用户程序及解释器对照（388 输入 / 450 命令，SHA `f9af961f34f42f655bd40771222edafa5d9865e9e3a6aa1431a232b896533544`）。两份报告的输入、全部日志与预期退出码复核一致，另核对 318 项源码 / C / 二进制哈希。报告之后仅补本节，未改变生产实现或验收代码。

本轮核心和专项不替代重基最终头的 C6 独立复审及 Full；两项合入前证据仍在 PR #31 跟踪。main 每次 push 的不跳过 Full 兜底也有独立运行，不挪用为 A1 的通过结果。
