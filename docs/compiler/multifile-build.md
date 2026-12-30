# F0 A5.3：真实多文件构建驱动与 J2 产物保持验收

本文件记录 F0 编译器 **A5.3**（纯 Cappu 多文件检查、接口生成与 C11 发射，以及薄宿主 J2 工具链调度与隔离暂存发布）的实现范围、失败保持边界与验收入口。上游模块图与接口产物基线见 [A5.1 模块依赖图](module-graph.md)、[A5.2 接口产物读写与核对](interface-artifacts.md) 与 [J1 / J2 契约](interfaces.md)。

## 组件与 J2 分层边界

- **纯 Cappu 构建编译器（`compiler/src/multifile_build.cappu`、`compiler/build-driver/`）**：
  - 复用 A5.1 `module_graph::run_bundle` 完成封闭清单、物理文件身份去重、无加载序号依赖的规范身份（`root` / `dep:<alias_path>`）与拓扑序校验；
  - 按拓扑序直接调用 A5.5 `interface::run_bundle`（传入上游直接依赖 `.cappui` 作为 `DEP_INTERFACE`）完成模块接口检查并生成规范 J1 v1 / v2 `.cappui` 与 `.cappui.check`（纯标量含 `&[u8]` 切片操作模块保留 v1 回退）；
  - 严格按已检查依赖模块的 `.cappui` 公开导出表校验跨模块调用与类型可见性（拒收私有函数调用、未知导出、私有类字段跨模块访问 `E1012`、跨模块同名名义类混用、参数个数或类型不匹配）；
  - 复用 `layout_math.cappu` 计算 64 位结构布局，对单态标量、静态字节串及值语义聚合（公开/私有透明记录、名义类、空 ZST 记录与嵌套记录）生成完整、无 C11 UB 的单一 C11 翻译单元（透明记录按结构去重为共享 C 结构体、名义类按定义模块隔离 C 名称、空结构体补 `uint8_t _zst;` 占位、受检算术 Trap 退出码 3）；
  - **Slice 1 边界**：`union`、带 `drop` 的类、线性概念 / `+C` / `~C`、`unsafe extern`、普通引用 `&T` / `&mut T`、`ensures` / `writes`、泛型声明、字段赋值（`p.x = ...`）、`void` 字段、入口函数 `main` 返回聚合 / `&[u8]`，以及同模块内函数签名对尚未声明的后续 `type`/`class` 的前向引用，在构建入口均明确报 `E0002`（退出码 2）并保持旧产物不变；聚合/资源与清理留待 Slice 2 接入 `resource_* → resource_cleanup → c11_resource`。根入口 `main` 仅查找 `root::main` 自身定义的函数，不接受经 `import ...::{go as main}` / `{main}` 导入的函数。
- **薄宿主 J2 调度器（`compiler/f0_build.py`）**：
  - 仅执行 OS 边界工作：项目字节与 `(st_dev, st_ino)` 采集、输出别名校验、隔离暂存目录管理与外部 C 工具链调度；
  - **输出别名防护与无碰撞接口命名**：写任何字节前先通过规范路径、符号链接与硬链接 `(st_dev, st_ino)` 校验输出可执行文件、`.c` 及全部接口产物不得与任何清单/源码互为别名，也不得彼此重复（退出码 `4` / `output_alias`）；规范模块身份到 `.cappui`/`.cappui.check` 文件名采用纯小写 `[a-z0-9_-]` 可逆单射编码（`::` 映射为 `-`，其余非 `[a-z0-9]` 字节逐字节转义为 `_<hex>`，超长身份追加独立 `_h<sha256>` 后缀），确保 `root::lib::util` 与 `root::lib__util`、`root::Foo` 与 `root::foo` 等合法不同模块身份在大小写不敏感文件系统上也永不碰撞；
  - **隔离暂存、最终提交点与回滚边界**：F0 构建器、`.cappui`/`.cappui.check`、`.c` 生成与外部 `$CC` 编译全部在 `<out_dir>/.cappu-stage-<hex>/` 内执行，并在 `$CC` 编译前逐项复核所有生产者 `.cappui` 实际 SHA-256 与消费者读取哈希一致；仅在全部检查与 C 编译均成功后，按“`.cappui`/`.cappui.check` → `.c` → **最终可执行文件最后原子提交**”的顺序发布（与 [J2 契约](interfaces.md#j2-构建调度与多产物提交点)一致）。任意 `OSError` 触发逆序回滚：回滚全部成功时清理暂存目录并返回 `publish_failed`（退出码 `4`），既有产物逐字节保持；若回滚本身也失败，则**保留暂存与 `publish-backup` 目录不删除**，返回独立的 `publish_rollback_failed`（退出码 `5`）并列出 `unrestored_paths`、`backup_dir` 与 `staging_dir`。首版不对发布中途进程被强杀做自动恢复，残留 `.cappu-stage-*/publish-backup` 由用户检查后处置，不静默删除；
  - **错误分类清晰分离**：前端静态拒绝（退出码 `1` / `frontend_error`）、范围不支持（退出码 `2` / `unsupported_feature`）、C 工具缺失（退出码 `4` / `tool_missing`）、C 编译失败（退出码 `4` / `c_compile_failed`）、发布失败且完整回滚（退出码 `4` / `publish_failed`）、发布及回滚双失败（退出码 `5` / `publish_rollback_failed`，保留备份）与输出别名（退出码 `4` / `output_alias`）彼此区分。

## 多文件构建验收夹具（C1350–C1399）

夹具清单为 `compiler/fixtures/multifile-build/cases.json`（登记区间 **`C1350–C1399`**，当前包含 36 项端到端场景，含 `C1392–C1394` 多文件 `b'c'` 与不可变 D058 `b"..."`（静态存储期 C11 字符串字面量）编译执行、越界 Trap 退出码 3 及 `let mut s: &[u8]` 可变引用绑定边界 `E0002` 拒绝），专项验收脚本为 `compiler/verify_multifile_build.py`，无工具单测为 `compiler/tests/test_multifile_build.py`：

- **正例实际编译执行（`C1350–C1354`、`C1365–C1366`、`C1368–C1369`、`C1371–C1373`、`C1377`）**：双模块根项目、多包菱形依赖且同名导出无 C 符号冲突、跨模块 `if`/`else`/`while` 控制流、跨模块除零受检算术 Trap（退出码 3）、依赖模块修改私有本体后重建（`C1354` 对照 `C1350`：`root::math` 的 `.cappui` 字节与 `interface_sha256` 完全不变，`source_sha256` 更新且新二进制输出更新）、目标 `u8` 上下文无后缀整数运算（`1 + 2`）、已知 `if true { return 1; }` 必返控制流、显式加括号的相等比较 `(true == false) == true`、无符号 `-0` 与丢弃 `void` 调用 `let _ = unit();`、同工程内 `root::lib::util` 与 `root::lib__util` 无碰撞接口发布（`C1371`），以及 [D053](../design-discussions.md#d053) 省略 `as` 与单层 `{item, item as local,}` 扁平项导入端到端编译执行（`C1372`）、仅通过项导入引入依赖的 `.cappui.check` 依赖哈希追踪（`C1373`）与局部参数遮蔽导入项名（`C1377`）。全部正例均复制至隔离目录并在 `PATH=""` 下运行，与 Stage 0 `cappu run` 对照输出与退出码，并逐项校验已发布 `.cappui`/`.cappui.check` 路径唯一且绑定对应完整模块身份。
- **失败与产物保持矩阵（`C1355–C1364`、`C1367`、`C1370`、`C1374–C1376`）**：跨模块调用私有函数（`E1011`）、导入环（`E1011`）、跨模块类型不匹配（`E2001`）、缺失 C 编译器（`tool_missing` / 退出码 4）、强制 C 编译失败（`c_compile_failed` / 退出码 4，验证旧 `.c` 与旧可执行文件双双逐字节保持）、硬链接输出别名指向源码（`output_alias` / 退出码 4，源码逐字节不变）、接口产物目标别名指向清单源码（`C1370`，`root-main.cappui` 逐字节保持且旧 `.c`/`.exe` 不变）、范围不支持 `pub class`（`E0002` / 退出码 2）、局部遮蔽函数调用（`let g = true; return g();`）、丢弃绑定读取（`let _ = 1; return _;`）、保留字函数名（`pub fn if()`）、未加括号比较链（`true == false == true`），以及 D053 扁平项导入拒收目标模块私有函数（`C1374`，`E1012`）、与本模块顶层函数同名冲突（`C1375`，`E1001`）与绑定保留内建操作名（`C1376`，`E1001`），均与 Stage 0 对齐拒绝。无工具单测另覆盖发布阶段 `PermissionError` 注入（目标可执行文件与次级 `.c` 产物失败回滚）以及模块身份编码单射/可逆/大小写不敏感安全测试。

## 当前边界与后续对接

- Slice 1 已覆盖单态标量、静态字节串与值语义聚合（透明记录与名义类），直接消费 `compiler/fixtures/project-priors/cases.json` 中的 `A6-01`、`A6-04`、`A6-05` 及跨模块结构相等、同名名义类隔离、ZST/嵌套记录与 `E0002` 边界回归；`f0_projects_verified` 在全部 A6 样例接通前保持 `false`。
- Slice 2（`A6-02`/`06`/`07` 借用与来源、`A6-03`/`08`/`09` 线性票据与析构清理）将按三车道共识对接 `resource_* → resource_cleanup → c11_resource` 路径。
- 独立运行方式：

```powershell
python compiler/verify_multifile_build.py --cappu build/stage0/release/cappu.exe
python -m unittest discover -s compiler/tests -p "test_multifile_build.py"
```
