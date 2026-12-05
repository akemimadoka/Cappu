# A3 控制流 IR 与 C11 验收

[A3 的类型检查与计划](../../compiler/src/typed.cappu)已接通 A2 的 let、赋值、if / else-if / else 和 while，并扩展 [C11 生成器](../../compiler/src/c11.cappu)。当前仍是单文件、64 位标量及无环直接调用子集。A0 / A1 已合入，PR #33 已重基包含 B9 的 main；合入前仍须最新基线、独立复审及当前头 Full 通过。资源 / 聚合、借用、break / continue、多文件和自托管仍在后续阶段。

## 局部与类型

B01 的 let 语句身份映射到独立 Local，记录原声明、所属函数及固定类型；遮蔽不复用外层存储。初值先在原作用域绑定，再声明新名字；赋值目标沿用 B01 的可变性检查。`local_count` / `local` 与节点、指令共同属于同一份拥有 Source 的 Program，不能跨实例拼接索引。

初值中的注解、签名及表达式关系决定类型，未确定的整数初值在定义处默认 i32。后续读取和赋值须符合该固定类型，不能从后续返回反向推断初值。例如 `fn main()->u8{let x=1;return x;}` 拒绝；把声明写为 `let x:u8=1;` 则接受。实现先合并表达式约束，再按词法定义顺序确定局部类型，并沿一次建立的使用链约束读取与赋值右侧；局部使用节点不与初值直接合并。保留 A0 的并查集和固定 fuel 规模门槛。

新增节点 kind 7 是局部读取：index 是 Local 身份，scope 是函数。既有 1–6 编号保留。参数、局部及 void 的求值顺序仍明确；void 局部无需运行期存储，但初值、赋值右侧及实参仍执行。

`let _=value;` 与带注解的 `let mut _:T=value;` 检查并执行初值，随后丢弃，不声明名称或分配 Local。注解仍约束初值，整数 Trap 与 void 调用仍执行；重复丢弃也不改变相邻局部的身份。`_` 不能作为值读取，函数和参数声明的保留名称检查继续适用。

## 路径与指令

类型检查覆盖全部源码，包括常量死分支、while false 的循环体及 return 后的语句。返回分析使用显式栈计算每个块的正常后继：顺序在没有正常后继时终止；未知 if 合并两个分支，缺 else 的路径继续；未知 while 可执行零次；while true 没有正常后继。与种子现有 known_bool 一致，当前只使用语法 bool 与短路逻辑的已知结果，不从局部读取或整数比较猜常量。没有正常出口的合法循环仍受运行燃料限制。

| op | 行为 |
| --- | --- |
| 8 store-local | node 是已求出的右侧，label 字段是 Local 身份；求值后才更新存储 |
| 9 branch-false | 读取已求出的 bool，false 跳到同函数标签 |
| 10 jump | 跳到同函数标签，可形成循环回边 |
| 4 label | 复用既有标签编号空间，包含短路汇合、分支汇合和循环头 |

旧 1–7 的行为保留。计划只删除没有正常后继之后的执行指令，不删除其他分支的普通类型检查。循环头在每次迭代重新计算条件；返回不会使兄弟分支消失。生成 C 仍是实际函数、赋值和 goto，局部槽与表达式临时槽、调用实参区分开，使用 A1 的堆帧、检查算术、Source 起点及 E4004 资源边界。

例如下列源码生成的独立程序返回 45：

```cappu
fn sum(n:i32)->i32 {
    let mut i=0; let mut total=0;
    while i<n { total=total+i; i=i+1; }
    return total;
}
fn main()->i32 { return sum(10); }
```

## 冻结输入与正式门槛

[C260–C313](../../compiler/fixtures/control-flow/cases.json)的 54 项在 IR / 后端实现前冻结：34 个正常返回、8 个 E4010、10 个静态类型拒绝、2 个合法循环的 E4004。激活清单时逐项核对源码和语义预期与提交 8359b1e 完全一致。场景覆盖初值与固定类型、赋值、遮蔽、分支、零次 / 多次 / 嵌套循环、迭代局部、回边重读、循环内返回、调用、bool / 整数 / void、短路、死路径类型检查及 UTF-8 / CRLF Trap 位置。[F0 诊断契约](../../compiler/fixtures/control-flow/diagnostics.json)单独记录 phase 2 的 code / 字节位置，不照抄种子的 E2001 编号。

```powershell
python tools/quick_check.py --gate f0-control
python compiler/verify_control.py --cappu build/stage0/release/cappu.exe
```

[正式验证器](../../compiler/verify_control.py)分别通过 VM / 独立本机 Cappu 查询检查后的 IR，再由 [独立检查器](../../compiler/verify_control_ir.py)核对结构、类型、局部身份、同函数标签、可达性及使用前定义。数据流在前驱上取交并迭代到稳定点；回边清除表达式临时事实，保留已初始化的局部存储，防止复用上一迭代的条件值。验收端重放 IR，对照冻结的结果 / Trap；它不参与生产执行。查询固定观察上限只服务本批场景，不是语言或生产 Program 的大小限制。

随后 VM / 本机生成器必须给出相同 C，实际调用 C 编译器，复制用户二进制到独立目录、空 PATH 运行，同时对照固定预期及种子解释器。静态反例精确核对正常失败阶段、code、位置及没有输出；生成器本身的 Trap 不能充当静态拒绝。另注入未初始化局部、无目标回边、布尔冒充类型编号及非零补齐记录，验证检查器确实拒绝这些错误。新门槛只进入 Full；core 仅增加快速 Python 负控制。

C155–C158 从 A2 的“尚不支持”边界升级为独立固定的成功 IR 场景，保留原源码，分别验证 let、赋值、未知条件与 false 循环的节点类型、指令数、标签、局部数和执行结果。其余旧标量场景继续验收。

[C314–C320 后续回归](../../compiler/fixtures/control-flow/regressions.json)补充七项丢弃绑定场景，不改原有 54 项冻结记录。除结果外，固定核对没有新增 Local、保留注解类型与 discard 指令；错误分别核对绑定阶段的未绑定名字和类型阶段的注解冲突。与原门槛一起通过双端 IR、双端 C 生成、实际编译执行和种子裁决，不把绑定错误当成类型拒绝。

## 参考预检与证据

```powershell
python compiler/verify_control_reference.py --cappu build/stage0/release/cappu.exe
```

[参考预检](../../compiler/verify_control_reference.py)继续只运行 seed 解释器 / seed C11，即使清单 active 也始终记录 seed-only、f0_control_flow_verified=false。冻结单元报告 a3-frozen-reference-final 的 54 项及 156 命令通过，378 个输入、142 次源码 / C / 本机哈希和 55 个文档链接核对通过；报告 SHA-256 为 6a48fb0e2f7c4b1fb582fbb1d7540a6740961dc01dd277985ec5086f4f28bfa3。

正式源码首个实际生产报告 a3-control-first-producer 的 54 项与四个 IR 负控制通过，共 364 命令；报告 SHA-256 为 5af4cf63d3ca4db83fd67ea00b55159802354e5bfe18b204d1a242f9a77bafd0，基线 c6cfcb0 加实现工作区快照。它验证 IR / 重放、VM / 本机生成器、实际 C 编译执行及种子裁决；最终注册专项、哈希审计和非作者复审在 PR #33 跟踪。

上述均是 core / scoped，complete_acceptance=false，不能替代最终提交的 Full。缺工具、超时或半途失败保留日志并单报；E4004、E4010 与静态拒绝分别检查。执行回归没有扩大 Coq 的源码或 C11 翻译保持性证明。

## 主线整合验收（2026-12-05）

A1 #31 合入后，将三个 A3 提交从 `9f4ed38` 重基到 main `76bda8a`，再跟进 B9 所在的 main `7af3dc4455bc317f0a936a09d9e6fea5348b20c3`。最终实现头为 `38458b60faa24cb362137d78ce7b95b212e117b4`，`compiler/` 与原 A3 头 `8193b3d` 逐字节相同；54 个冻结场景与原冻结提交 `2e71e36` 的记录逐项相同，七项 discard 回归保留。冲突只涉及 A1 / A3 验收说明与工作计划，保留 main 新车道分工和六项核心。

在 `76bda8a` 基线上，`a3-main76bda-native` 的 release、f0-typed、f0-analysis-scale、f0-origins、f0-c11、f0-control 六个所选门槛通过：51 类型化场景、10 规模场景、10 来源场景、85 标量 C11 场景、61 控制流场景与四个 IR 负控制，另包含各专项的 I/O / 执行边界。报告记录 397 输入 / 1100 命令，SHA-256 `509938cd915ec8a8bf611b59d6e84a720e8aca82bdb1340de149d99280fad4e7`；全部输入、日志 / 退出码及 728 项源码 / C / 二进制哈希核对通过。`a3-main76bda-core-fixed` 六项核心通过，SHA `6c052e7d1b8d070b6259701514e4a78e5fe933f041810dde0e894db691551def`。首次核心报告保留：A3 将 B02 历史标题改名后漏改 evidence-log 的锚点，docs-check 正确拒绝；修正链接后才得到该通过报告。

B9 只改 Stage 0 及其析构说明，未改 F0 编译器源码；跟进 `7af3dc4` 后重新构建 release，并重跑六项核心及完整 f0-control。`a3-main7af3dc-core`：398 输入 / 10 命令，SHA-256 `4bc4e3a55fd85c2d54921e3c1c5597b62ec45de9dbff9f958587c4967a749f3a`；`a3-main7af3dc-control`：398 输入 / 411 命令，SHA `3dbfb6fe6b6ecd69ee1659356d7cba4ff21e36d619719a701f6dd03eeb076305`。61 场景与四个负控制再次通过，实际执行 VM / 本机 IR 查询、VM / 本机 C 生成、GCC 编译、复制用户程序并清空 PATH 运行，以及种子裁决对照。两份报告的输入、全部日志 / 退出码及控制流产物哈希已复核；报告对应实现头加 workplan / 历史链接的工作区快照，之后仅补本文和状态，不改实现或验收器。

本轮均为 core / scoped，`complete_acceptance=false`。当前提交的 C6 非作者复审、最新 main 基线与 Full 在 PR #33 记录；旧头 / 旧基线的通过不能替代当前合入门槛，也不扩大 Coq 的翻译保持性范围。
