# 自托管编译器

此目录预留给用目标语言编写的编译器源码。首次构建由 [stage 0](../bootstrap/) 完成，得到 stage 1。用 stage 1 编译同一份源码，得到 stage 2。两个阶段共用此目录，阶段名称标识构建产物。

规划中的首个自举验收点是从 stage 0 完成两轮构建，并让 stage 1 和 stage 2 运行同一组语言验收用例。当前 [Rust M0 种子编译器](../bootstrap/README.md) 能检查、解释执行首个资源子集并经 C11 生成独立本机程序，尚不能编译本目录的自托管源码。已验证的核心规则位于 [Coq 模型](../formal/coq/)，受限 P1 源码投影已有判定对照和生成目标定理，完整 M0 翻译与保持性证明仍待建立。

自托管准备与验收分别对应 [路线图](../docs/roadmap.md) R16 / R17：先由小型词法器 / 解析器和构建驱动确定所需模块、数据结构、I/O 与最小语言子集，再编写此目录的编译器。active pattern、行多态和 suspend 等不自动成为前置条件。stage 1 / stage 2 须对照源码裁决与运行结果；字节一致性另需可复现构建条件。

[F0 组件需求](../docs/compiler-f0-requirements.md)已列出必要能力及设计阻塞，[八份固定输入](fixtures/f0-components.json)处于 planned 状态。尚无 Cappu 实现的 lexer / parser；输入清单不作为已完成组件的证据。
