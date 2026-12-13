# F0 A5.1：模块依赖图与项目级差分验收

本文件记录 F0 编译器 **A5.1**（模块与工程契约、可执行 manifest 解析与模块依赖图）的实现边界、稳定规范身份规则及与 Stage 0 `bootstrap/src/project.rs` 的差分验收。语言裁决沿用 [§2.9.1](../language-design.md#291-封闭模块与单独检查) 与 [D028](../design-discussions.md#d028)，J1 / J2 工程接口约定见 [J1 模块接口产物草案](interfaces.md)。

## 组件与 J2 宿主 / Cappu 边界

A5.1 沿用 J2 的分层边界：

- **薄宿主采集器**（`compiler/verify_module_graph.py::collect_bundle`）：仅执行操作系统与文件系统边界工作——规范化清单与模块路径、校验包根目录越界、获取文件物理身份 `(st_dev, st_ino)`（识别相对路径与硬链接别名）并读取原始清单和源码字节，封装为封闭的 `CAPPU-PROJECT-BUNDLE 1` 字节流。宿主不替代语言语义或语法校验。
- **Cappu 编译器模块**（由 Stage 0 解释器与隔离 `PATH=""` 本机 C11 二进制共同执行）：
  - `compiler/src/manifest.cappu`：纯 Cappu 实现的 `cappu.toml` 子集解析器，完整校验 `[package]`（`name` 与 [D070 / v0.4.34](../design-discussions.md#d070) `source`）、`[modules]`、`[dependencies]`、标识符与多段模块路径、单/双引号与转义、重复表/重复键、`[modules]` 与 `source` 互斥、`root` 保留依赖名、空 `[modules]`（`E1010`）以及未知表（`E0002`）。
  - `compiler/src/module_graph.cappu`：纯 Cappu 实现的封闭项目包解包器、源根目录发现路径校验（ASCII 标识符、32 项保留关键字、全平台 ASCII 大小写前缀冲突与空集合拒绝）、跨包物理文件身份去重检查、无加载序号依赖的规范身份分配器、基于 `source.cappu` / `lexer.cappu` 的顶层 `import` 解析与解析器、以及确定性 Kahn 拓扑排序与环检测（`E1011`）。
  - `compiler/module-graph-driver/`：独立的 A5.1 可执行入口，读取 `--input` 包字节流、将规范 JSON 写入 `--output` 并设置进程退出码（0 通过、1 静态拒绝、2 范围不支持、11/14 I/O 失败）。

## 稳定规范身份（不依赖加载顺序）

为满足 [J1 草案](interfaces.md#定义身份接口与检查记录)对包身份稳定性的要求，A5.1 在 Cappu 内直接按已解析依赖图分配规范身份，**绝不写入宿主绝对路径或 `$p{序号}::` 加载序号**：

- 根包规范身份固定为 `root`；
- 从根包可达的依赖包按“最短依赖跳数优先、同层按依赖别名词典序最小”的 BFS 规则分配规范身份 `dep:<alias_path>`（例如 `dep:a`、`dep:b`、`dep:alt/leaf`）；
- 模块规范身份为 `<pkg_canon>::<module_path>`（例如 `root::main`、`root::protocol::child`、`dep:a::protocol`）；
- `packages`、`modules`、`imports` 输出数组按规范身份词典序排列，`order` 拓扑检查序按词典序最小就绪模块稳定打破平局。

同一物理包经多个依赖别名（如 `a = "east/cappu.toml"` 与 `a_alias = "east/./cappu.toml"`）引用时归并到同一规范包身份；两个不同包即使 `[package] name` 与源码内容相同，也保持独立规范身份。

## 与 Stage 0 的差分夹具（C1000–C1049）

夹具清单为 `compiler/fixtures/module-graph/cases.json`（在 `docs/workplan.md` 规则下登记编号区间 **`C1000–C1049`**，当前包含 50 项正反例 `C1000–C1049`），专项验证入口为 `compiler/verify_module_graph.py`，无工具单测为 `compiler/tests/test_module_graph.py`：

- **正例与稳定性（`C1000–C1006`、`C1025–C1029`、`C1035–C1038`、`C1049`）**：单模块、多段模块路径与引号/注释、菱形拓扑序、同名不同包与多别名指向同一物理包、置换 `[dependencies]` 声明顺序的 `C1004` 与 `C1003` 规范 JSON 逐字节一致、两跳菱形传递依赖稳定身份、注释中伪 `import` 忽略、Unicode 空白（`U+000B` 垂直制表符 `C1025`、`U+00A0` 不换行空格 `C1026`）、[D053](../design-discussions.md#d053) 省略 `as` 默认末段别名（`C1027`）、单层 `{item, item as local,}` 扁平项导入含尾逗号（`C1028`）与模块别名/项导入独立命名空间（`C1029`），以及 [D070 / L98](../design-discussions.md#d070) 默认 `src` 发现与等价显式清单逐字节一致（`C1036` vs `C1035`，后者同时验证显式清单忽略未列出文件）、`source = "lib"` 跳过隐藏项 / 非 `.cappu` / 嵌套包（`C1037`）、`source = "."` 包根发现（`C1038`）与跨发现模式依赖包（`C1049`）。每项正例另以**反转包内 `PKG`/`DEP`/`MOD` 记录顺序并重排槽号**的输入重复运行本机二进制，断言 `DriverOutcome` 与规范 JSON 逐字节不变。
- **清单、源根发现与物理身份拒绝（`C1007–C1017`、`C1024`、`C1039–C1048`）**：空 `[modules]`、重复表头、重复模块键、重复依赖别名、`root` 作依赖别名、非法模块路径段、不支持的表 `[workspace]`（`E0002`）、缺失源文件、模块路径越出包根目录（`../outside.cappu`）、相对路径别名（`./main.cappu`）、真实操作系统硬链接模块别名与硬链接清单别名（`E1010`），以及 D070 源根发现反例：`[modules]` 与 `source` 互斥（`C1039`）、`../x` / `./src` / `src/`（`C1040–C1042`）、`source` 指向普通文件（`C1043`）、空发现结果（`C1044`）、非法文件/目录段与保留关键字段（`C1045–C1047`）和发现模式硬链接（`C1048`）。
- **导入图拒绝（`C1018–C1023`、`C1030–C1034`）**：未知依赖别名、未知模块、同文件重复导入别名、二节点环、自导入环、三节点环、经扁平项导入构成的环（`C1030`，`E1011`）、空项列表 `{}`（`C1031`，`E0001`）、嵌套路径 `{a::b}`（`C1032`，`E0001`）、保留项 `{self}`（`C1033`，`E0001`）与同模块重复本地项名（`C1034`，`E1001`），均核对错误码与行号。
- **损坏、大小写冲突、链接与图失效控制**：版本号无效的封闭项目包及有效包缺失物理文件身份（`fid = "-"`）由隔离本机二进制拒绝（`E0001`）；构造包控制项验证跨平台 ASCII 大小写叶/前缀冲突（`Foo`/`foo`、`A::x`/`a::y`）报 `E1010`；动态控制项验证非候选 `README.md` 不改变规范图 JSON 而增删候选 `.cappu` 文件使图摘要失效（L98 ④），以及源根下符号链接 / Windows 目录联接在 Stage 0 与 F0 双端均报 `E1010`。观察协议逐字段核对 `DriverOutcome` 包络与规范紧凑 JSON。

每项夹具均在同一磁盘目录树上三方对照：**Stage 0 参考实现（`cappu check`）**、**F0 解释器（`cappu run`）** 与 **隔离 `PATH=""` 的 F0 本机 C11 二进制**。

## 当前边界与后续步骤

- 本交付覆盖 A5.1 的封闭清单、物理身份、稳定规范身份与导入图检查；不包含模块内符号表、跨模块接口读写（A5.2 / B6）或实际多文件 C11 构建（A5.3）。
- 当前差分夹具已覆盖 [D053 / v0.4.29](../design-discussions.md#d053) 完整扁平 `import` 语法（`import origin::path;` 省略 `as`、`import origin::path as alias;` 以及单层 `import origin::path::{item, item as local,};`）；当存在项导入时，规范 JSON 追加 `"item_imports":[[from, local, to, orig], ...]`（无项导入时保持原 5 键输出不变）。
- 独立运行方式：

```powershell
python compiler/verify_module_graph.py --cappu build/stage0/release/cappu.exe
python -m unittest discover -s compiler/tests -p "test_module_graph.py"
```
