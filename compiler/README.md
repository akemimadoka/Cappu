# Cappu 编译器源码

## F0 词法组件

[项目清单](cappu.toml)提供 [Source](src/source.cappu) 和 [词法器](src/lexer.cappu)。Source 接收拥有的字节向量，验证 UTF-8 并从原字节计算行列。词法器借用 Source，返回拥有的 token 序列或结构化诊断。token 保存种类和原字节的半开区间，词素可由 Source 对应范围取得。行与列从一开始，按 Unicode 标量计列。CRLF 的 LF 开启下一行。词法子集支持 ASCII 标识符、整数词素、最长双字符运算符、行注释及嵌套块注释。

```powershell
build/stage0/release/cappu check compiler/cappu.toml
python verify.py
```

[固定输入](fixtures/f0-components.json)的 C01–C04 和 C09–C13 由统一验收的 F0 lexer 门槛执行。验收驱动仅把输入字节填入向量，并通过普通 Cappu 调用读出 token 和诊断。它将实际拼写、位置、EOF 和诊断与固定预期核对，并对照解释器及独立 C11 程序。报告保留原输入、生成 C、二进制和实际返回结构。

[统一验收](../build/verification/ba4a83a1cdc943b483dfbf9ddb223d4c/report.json)的九项门槛全部通过。额外压力探针在解释器及独立本机程序上处理 64 层嵌套注释和 512 个 token，两端的边界、结果及分配轨迹一致。

待实现的 F0 部分包括 C05–C08 的解析器、实际文件驱动和面向用户的输出。当前项目清单提供库组件，验收专用入口由测试生成。

## 自托管

完整自托管的首次构建由 [stage 0](../bootstrap/) 完成，得到 stage 1。用 stage 1 编译同一份源码，得到 stage 2。两个阶段共用此目录，阶段名称标识构建产物。

规划中的首个自举验收点是从 stage 0 完成两轮构建，并让 stage 1 和 stage 2 运行同一组语言验收用例。当前 [Rust M0 种子编译器](../bootstrap/README.md) 能检查、解释执行首个资源子集并经 C11 生成独立本机程序，尚不能编译本目录的自托管源码。已验证的核心规则位于 [Coq 模型](../formal/coq/)，受限 P1 源码投影已有判定对照和生成目标定理，完整 M0 翻译与保持性证明仍待建立。

自托管准备与验收分别对应 [路线图](../docs/roadmap.md) R16 / R17：先由小型词法器 / 解析器和构建驱动确定所需模块、数据结构、I/O 与最小语言子集，再编写此目录的编译器。active pattern、行多态和 suspend 等不自动成为前置条件。stage 1 / stage 2 须对照源码裁决与运行结果；字节一致性另需可复现构建条件。

[F0 组件需求与验收状态](../docs/compiler-f0-requirements.md)记录后续工程链路。
