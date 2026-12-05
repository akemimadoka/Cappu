# F0 A5.1：模块依赖图与项目级差分验收

本文件记录 F0 编译器 **A5.1**（模块与工程契约、可执行 manifest 解析与模块依赖图）的实现边界、稳定规范身份规则及与 Stage 0 `bootstrap/src/project.rs` 的差分验收。语言裁决沿用 [§2.9.1](../language-design.md#291-封闭模块与单独检查) 与 [D028](../design-discussions.md#d028)，J1 / J2 工程接口约定见 [J1 模块接口产物草案](interfaces.md)。

## 组件与 J2 宿主 / Cappu 边界

A5.1 沿用 J2 的分层边界：

- **薄宿主采集器**（`compiler/verify_module_graph.py::collect_bundle`）：仅执行操作系统与文件系统边界工作——规范化清单与模块路径、校验包根目录越界、获取文件物理身份 `(st_dev, st_ino)`（识别相对路径与硬链接别名）并读取原始清单和源码字节，封装为封闭的 `CAPPU-PROJECT-BUNDLE 1` 字节流。宿主不替代语言语义或语法校验。
- **Cappu 编译器模块**（由 Stage 0 解释器与隔离 `PATH=""` 本机 C11 二进制共同执行）：
  - `compiler/src/manifest.cappu`：纯 Cappu 实现的 `cappu.toml` 子集解析器，完整校验 `[package]`、`[modules]`、`[dependencies]`、标识符与多段模块路径、单/双引号与转义、重复表/重复键、`root` 保留依赖名、空 `[modules]`（`E1010`）以及未知表（`E0002`）。
  - `compiler/src/module_graph.cappu`：纯 Cappu 实现的封闭项目包解包器、跨包物理文件身份去重检查、无加载序号依赖的规范身份分配器、基于 `source.cappu` / `lexer.cappu` 的顶层 `import` 解析与解析器、以及确定性 Kahn 拓扑排序与环检测（`E1011`）。
  - `compiler/module-graph-driver/`：独立的 A5.1 可执行入口，读取 `--input` 包字节流、将规范 JSON 写入 `--output` 并设置进程退出码（0 通过、1 静态拒绝、2 范围不支持、11/14 I/O 失败）。

## 稳定规范身份（不依赖加载顺序）

为满足 [J1 草案](interfaces.md#定义身份接口与检查记录)对包身份稳定性的要求，A5.1 在 Cappu 内直接按已解析依赖图分配规范身份，**绝不写入宿主绝对路径或 `$p{序号}::` 加载序号**：

- 根包规范身份固定为 `root`；
- 从根包可达的依赖包按“最短依赖跳数优先、同层按依赖别名词典序最小”的 BFS 规则分配规范身份 `dep:<alias_path>`（例如 `dep:a`、`dep:b`、`dep:alt/leaf`）；
- 模块规范身份为 `<pkg_canon>::<module_path>`（例如 `root::main`、`root::protocol::child`、`dep:a::protocol`）；
- `packages`、`modules`、`imports` 输出数组按规范身份词典序排列，`order` 拓扑检查序按词典序最小就绪模块稳定打破平局。

同一物理包经多个依赖别名（如 `a = "east/cappu.toml"` 与 `a_alias = "east/./cappu.toml"`）引用时归并到同一规范包身份；两个不同包即使 `[package] name` 与源码内容相同，也保持独立规范身份。

## 与 Stage 0 的差分夹具（C1000–C1049）

夹具清单为 `compiler/fixtures/module-graph/cases.json`（在 `docs/workplan.md` 规则下登记编号区间 **`C1000–C1049`**，当前包含 27 项正反例 `C1000–C1026`），专项验证入口为 `compiler/verify_module_graph.py`，无工具单测为 `compiler/tests/test_module_graph.py`：

- **正例与稳定性（`C1000–C1006`、`C1025–C1026`）**：单模块、多段模块路径与引号/注释、菱形拓扑序、同名不同包与多别名指向同一物理包、置换 `[dependencies]` 声明顺序的 `C1004` 与 `C1003` 规范 JSON 逐字节一致、两跳菱形传递依赖稳定身份、注释中伪 `import` 忽略，以及与 Stage 0 `str::trim` 对齐的 Unicode 空白（`U+000B` 垂直制表符 `C1025`、`U+00A0` 不换行空格 `C1026`）。每项正例另以**反转包内 `PKG`/`DEP`/`MOD` 记录顺序并重排槽号**的输入重复运行本机二进制，断言 `DriverOutcome` 与规范 JSON 逐字节不变。
- **清单与物理身份拒绝（`C1007–C1017`、`C1024`）**：空 `[modules]`、重复表头、重复模块键、重复依赖别名、`root` 作依赖别名、非法模块路径段、不支持的表 `[workspace]`（`E0002`）、缺失源文件、模块路径越出包根目录（`../outside.cappu`）、相对路径别名（`./main.cappu`）、真实操作系统硬链接模块别名与硬链接清单别名（`E1010`）。
- **导入图拒绝（`C1018–C1023`）**：未知依赖别名、未知模块、同文件重复导入别名、二节点环、自导入环、三节点环（`E1011`，并核对错误行号）。
- **损坏与错误元数据控制**：版本号无效的封闭项目包及有效包缺失物理文件身份（`fid = "-"`）均直接由隔离本机二进制拒绝（`E0001` / 退出码 1）；观察协议逐字段核对 `DriverOutcome` 包络与规范紧凑 JSON（拒绝重复键、非规范空白、计数失配或 Stage 0 源码片段伪匹配）。

每项夹具均在同一磁盘目录树上三方对照：**Stage 0 参考实现（`cappu check`）**、**F0 解释器（`cappu run`）** 与 **隔离 `PATH=""` 的 F0 本机 C11 二进制**。

## 当前边界与后续步骤

- 本交付覆盖 A5.1 的封闭清单、物理身份、稳定规范身份与导入图检查；不包含模块内符号表、跨模块接口读写（A5.2 / B6）或实际多文件 C11 构建（A5.3）。
- 当前差分夹具使用 Stage 0 `bootstrap/src/project.rs` 已实现的 `import origin::path as alias;` 语法；[S4 / v0.4.29](../design-discussions.md#d053) 的省略 `as` 与单层 `{items}` 语法待车道 B 实施 B8 后再同步扩展差分夹具，不阻塞 A5.1。
- 独立运行方式：

```powershell
python compiler/verify_module_graph.py --cappu build/stage0/release/cappu.exe
python -m unittest discover -s compiler/tests -p "test_module_graph.py"
```
