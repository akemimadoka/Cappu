# Cappu 编译器源码（F0）

本目录是用 Cappu 编写的正式编译器初版 F0。当前由 Rust [stage 0](../bootstrap/) 编译成本机程序；完整自托管时，stage 0 构建出 stage 1，stage 1 再编译同一份源码得到 stage 2。

## 组件状态

| 组件 | 源码 | 状态 |
| --- | --- | --- |
| Source | [source.cappu](src/source.cappu) | 拥有字节缓冲，验证 UTF-8，计算行列 |
| 词法器 | [lexer.cappu](src/lexer.cappu) | 已接通 |
| 解析器 | [parser.cappu](src/parser.cappu) | 已接通函数、控制流与聚合语法，生成扁平 AST |
| 文件驱动 | [main.cappu](src/main.cappu) | 读入源码文件，输出 AST JSON |
| 名称与签名绑定（B01） | [bind.cappu](src/bind.cappu) | 已接通单文件标量与独立聚合绑定查询 |
| 标量类型化 IR（B02） | [typed.cappu](src/typed.cappu) | 已接通类型检查、整数值域与显式求值计划 |
| 标量 C11 生成（B03） | [c11.cappu](src/c11.cappu) | 已实现独立 C 输出入口，N01–N03 专项通过，待复审 / 全量合入 |
| 聚合声明与布局（B04 部分） | [types.cappu](src/types.cappu) | 已接通声明、布局及提升路径，并与函数名称绑定共同拥有源码 |
| 聚合类型解析（B04 部分） | [typed.cappu](src/typed.cappu) | 已接通构造、字段路径与局部定型查询，尚不产生可执行 IR |
| 聚合整值移动（B04 部分） | [moves.cappu](src/moves.cappu) | 已接通普通聚合的整值移动与初始化检查；部分移动和资源仍待实现 |
| 检查后聚合 IR（B04 部分） | [ir.cappu](src/ir.cappu) | 拥有移动检查结果，显式表示构造、位置读取 / 写入和控制流 |
| 资源与聚合（B04）至综合验收（B06） | — | 聚合 C11 生成及后续阶段待实现 |

接口、固定输入、观察格式与验收证据见 [F0 组件实现与验收](../docs/compiler/f0-components.md)。后续阶段见 [F0 后端交付链路](../docs/compiler/f0-backend.md)，所需语言子集见 [F0 组件需求](../docs/compiler/f0-requirements.md)。

## 构建与运行

```powershell
build/stage0/release/cappu check compiler/cappu.toml
build/stage0/release/cappu build compiler/cappu.toml -o build/f0/cappu-f0.exe
build/f0/cappu-f0.exe --input build/f0/input.cappu --output build/f0/tree.json --fuel 3000000
```

输出路径须尚不存在。进程退出码表示失败阶段：0 表示成功，11 表示输入 I/O，12 表示无效 UTF-8，13 表示词法 / 语法错误，14 表示输出失败（10 加 stage），不与 stage 0 自身的 1–4（如燃料耗尽、命令行错误）混淆。stdout 中的 JSON 给出阶段（仍为 1–4）、错误码和源码位置。

标量 C11 入口是 `compiler/c11-driver/cappu.toml`，构建和运行方式见[后端说明](../docs/compiler/f0-codegen.md)。它输出 C，由宿主 C 工具链编译为独立用户程序。

组件验收由统一验收的 `f0-lexer`、`f0-parser`、`f0-binding`、`f0-typed`、`f0-driver` 门槛执行：

```sh
python verify.py --full
```

## 边界

- Cappu 标量后端已能生成可构建的用户 C；资源 / 聚合及完整 F0 仍待后续工作。
- 按 [D042](../docs/design-discussions.md#d042)，F0 须由 Cappu 源码自己完成检查、IR 与 C11 生成。
- 首个标量程序能运行只是中间阶段，不代表 F0 完成。
- LLVM 可在之后接入同一检查后 IR，当前不实施。
- 自托管准备与验收对应[路线图](../docs/roadmap.md)的 R16 / R17。
