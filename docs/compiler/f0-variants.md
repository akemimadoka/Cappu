# A4c 变体静态前端与验收

状态：首批输入和独立参考预期已固定，Cappu F0 已接通裸 union 声明及既有构造 / 投影的 AST；完整变体类型、Option / 标签匹配语法和活跃成员 / 拥有状态检查仍待接通。工作登记为 [#65](https://github.com/akemimadoka/Cappu/issues/65)，初始分支基于 A4b `635852c`，沿用 [workplan](../workplan.md) 的职责：Codex 负责静态前端，Claude 负责活跃成员执行与清理。本文不新增语言裁决，不把 Stage 0 参考执行作为 F0 完成证据。

## 已有规则与实现顺序

依据规范 [§2.3](../language-design.md#23-复合值变体与复制丢弃的递归组合规则)、[§2.5](../language-design.md#25-无隐藏标签的-union-与-active-member)、[§2.6](../language-design.md#26-标准库变体与首版显式表示)，及 [D041](../design-discussions.md#d041)、[D047](../design-discussions.md#d047)。Stage 0 的[裸 union、标签与借用匹配](../bootstrap/union.md)提供当前独立参考。

- union 没有隐含标签；只有证明所选成员活跃且初始化时才能投影，成员的类型或尺寸相同也不能替代证明。分支 / 回边合流须保留候选成员、初始化、原身份和剩余能力，状态放宽后重检循环。
- M0 的逻辑 Option 与普通库 `option::Option` 身份不同。库变体以私有标签 / union、经过验证的不变量及公开成员表实现，复制条件由声明决定；当前所选成员是 None 或 Ok 也不能让非 Copy 的完整实例隐式变为 Copy。
- 按值匹配移交载荷，借用匹配保留操作数所有权与整个变体的借用锁。首版借用匹配输入是带公开匹配表的类；逻辑 Option 的借用匹配在当前 Stage 0 明确为 E0002，参考清单分别保留这项边界和库版本的成功 / 冲突场景。
- 资源载荷仍按原身份及逐能力义务检查，活跃成员切换不能抹去未核销票据。裸 union 的线性公开归宿仍是单独的 E0002 参考边界，不把它作为普通类型错误或已支持路径。

后续按独立工作单元接通必要的语法 / 名义与结构类型 / 成员表及契约，再将成员候选与逐路径初始化、移动和能力流整合；生成私有检查后 owner 供清理端消费。Option / 裸 union / 显式表示的成员路径不能仅擦成无证明的整数编号。生产者 / 消费者接口变更请实际受影响负责人复审；活跃成员分派、清理计划和用户 C11 另由执行侧实现并验收。

## 冻结输入

[清单](../../compiler/fixtures/variants/cases.json)登记 C1500–C1599，首批 C1500–C1552 共 53 项，状态为 planned：23 正常返回、25 静态拒绝、1 整数 Trap、4 范围不支持。新增场景后续续号，不能按实现输出反向修改已冻结预期。

| 范围 | 先验覆盖 |
| --- | --- |
| C1500–C1507、C1546 | 裸 union 的已知 / 错误 / 未知成员、借用锁、分支 / 回边和零存储成员切换 |
| C1508–C1512、C1538–C1539、C1547 | 逻辑 Option 按值匹配、穷尽性、Copy / 移动、死臂类型检查、单臂事件与 UTF-8 / CRLF Trap、零存储求值 |
| C1513–C1515 | 库 Option 的共享 / 独占匹配、载荷更新及绑定存活时的整值冲突 |
| C1516–C1518、C1527–C1529 | 线性载荷移出 / 核销 / 重建、遗留义务及两个入口身份交换反例 |
| C1519–C1526、C1549 | 有限标签不变量、受保护字段、标签验证 / 失效、公开成员表和显式 Copy |
| C1530–C1537、C1542–C1545、C1548 | 普通标准库 Option / Either / Result：公开匹配、条件 Copy、完整类型参数、私有表示、返回成员契约及逻辑 / 库身份区别 |
| C1540–C1541 | affine Option 在循环与分支上合流，保留初始化与成员状态 |
| C1550–C1552 | 逻辑 Option 借用匹配的三个显式 E0002 参考边界 |

每项保留原源码、目标位宽、宿主绑定、返回值 / 资源身份 / 逐能力核销账本或精确错误码，以及观察事件。Trap 独立固定原表达式起点的 UTF-8 字节偏移；行列按现有源位置规则核对。标准库场景实际生成项目清单，读取仓库 stdlib 包，不复制伪造的库定义。

## 参考预检

```powershell
python compiler/verify_variant_reference.py --cappu <stage0-cappu.exe>
python -m unittest compiler.tests.test_variant_reference
```

[参考验证器](../../compiler/verify_variant_reference.py)仅调用 Stage 0，对接受项分别执行解释器、实际 GCC 构建及复制到独立目录后的空 PATH 本机程序，核对结构化账本、观察事件和所选 Trap 位置。拒绝与不支持项分别以退出码 1 / 2 核对 check、build 和没有 C / 二进制；不可将生成器异常视作静态拒绝。语言检查不由 Python 承担。

报告固定保留 `mode=seed-only`、`f0_variants_verified=false`；即使将来清单激活，参考入口也不因此升级为 F0 证明。单纯 seed 正反例与当前核心通过不代替 F0 的解析 / 类型 / 活跃成员检查、用户程序生成、非作者复审或最终当前提交 Full。

## 初次预检中的修正

冻结提交前的失败报告全部保留。首轮 C1513 使用了逻辑 Option 的借用匹配，与已经记录的 E0002 边界不符；改为普通库 Option，并新增 C1550–C1552 保留原三份边界源码。第二轮的标签类缺少受保护 tag / payload，与有限标签不变量的既有要求不符；补上 priv 后继续验证，不改语言规则。第三轮 Trap 偏移先验错写为斜杠位置，按已有表达式来源规则改为 `x / 0` 的原起点。另修正参考验证器生成 TOML 时的换行转义。上述调整发生于冻结前，不根据 F0 输出生成预期。

## 裸 union 生产解析与关闭边界

[生产解析器](../../compiler/src/parser.cappu)现在把 `union U { name: Type, ... }` 写入现有声明 / 字段 arena；`Aggregate.kind` 的 1=struct、2=class 保留，新增 3=union。成员声明顺序、原类型 token、字段来源及 capability 修饰仍引用同一 AST / Source；构造与投影沿用普通记录 / 字段表达式，不因此建立活跃成员事实。普通 union 使用现有 v2 AST，包含资源语法时沿用 v3；旧树格式与编号不变。

[类型 / 布局入口](../../compiler/src/types.cappu)在建立布局前以 phase 1 / code 8 拒绝 union；[资源签名入口](../../compiler/src/resource_types.cappu)在产生 Signatures 前以 phase 2 / code 10 拒绝 union，后续资源绑定、契约、移动与最终 Checked 沿该失败转发。两者都定位 union 名称，并覆盖没有被使用的声明。含资源语法的普通入口仍先报告其既有 phase 1 / code 10 边界。这样不会把 union 当作顺序布局的 class，也不会丢弃成员候选后产生已检查 owner。

[解析清单 C1600–C1623](../../compiler/fixtures/variants/parser.json)有 17 个合法语法树和 7 个语法拒绝，登记区间 C1600–C1649。先验手写树覆盖三类声明区别、字段顺序、构造 / 投影 / 切换语句、前向字段类型、参数 / 返回、UTF-8 / CRLF、能力记录、零存储成员，亦刻意保留重复字段、多个构造成员、递归 union 等尚未做语义裁决的语法树。两个普通 struct / class 对照不带 union 关闭预期。泛型 union 与成员访问修饰尚未开放，语法错误精确核对当前位置。

```powershell
python compiler/verify_variant_parser.py --cappu <stage0-cappu.exe>
python -m unittest compiler.tests.test_variant_parser
```

[专项](../../compiler/verify_variant_parser.py)实际构建 Cappu AST 驱动，逐项比较 VM / 隔离本机序列化结果与独立树。九个损坏控制覆盖将 union 冒充 struct / class、未定义 kind、布尔 / 浮点冒充整数、外部字段范围、无归属字段和错误来源。15 个 union 语法场景另在双端查询普通 types、资源 Signatures 与最终 Checked 的拒绝阶段 / code / 字节位置，再实际调用两种 C11 驱动，要求精确失败且没有 C 输出。成功的语法报告始终 `active_member_semantics_verified=false`；不将这些失败定义为 union 的最终语言语义。

## 冻结单元验收证据

`a4c-frozen-reference-final` 的 53 项全部通过：23 正常返回、25 静态拒绝、1 E4010、4 E0002。24 个接受 / Trap 程序实际由 Stage 0 生成 C、GCC 编译，再复制到含空格的隔离目录、清空 PATH 运行；16 项标准库场景使用真实项目依赖。报告记录 480 输入 / 134 命令，SHA-256 `6027e58223e11dbcba990e9229d8042659cd67781ac80a4ba6d714623f5ddfd7`；全部输入、日志 / 预期退出码，以及 117 项原源码 / 项目清单 / C / 二进制哈希核对通过。

`a4c-frozen-core` 六项核心通过（480 输入 / 10 命令），报告 SHA `1190441eb6ef0cfd42ebc4b8007e261c064d25ea1523b65b9af0f0b6a7a05f2b`。五项快速 Python 控制另覆盖场景矩阵、严格整数 / 布尔区分、身份账本与参考入口不扩大证明范围。报告对应父提交 `635852c` 加本冻结工作区快照，之后仅追加本段；Stage 0 工具复用 A4b 基线上重建的可执行文件，本工作单元未修改或重建它。

两份报告均 `complete_acceptance=false`，参考子报告始终 `f0_variants_verified=false`。当前只是先验冻结与 Stage 0 参考验证，F0 变体静态检查、清理 / 活跃成员执行、Full 与非作者复审分别完成。

## union 解析单元验收证据

`a4c-union-parser-fixed-snapshot` 的 24 个 AST / 语法拒绝、15 组普通类型 / 资源签名 / Checked 关闭边界、两种 C11 驱动无输出控制及 9 个坏表控制通过。实际构建 Cappu 解析器和三个消费查询 / 驱动，再分别执行 VM 与空 PATH 本机查询；本机产物是解析器及检查查询，不是通过 union 活跃成员检查的用户程序。

同一快照另重跑原聚合解析 35 场景、资源解析 22 场景、资源签名 31 场景（含宽能力控制）与能力流 40 主场景 / 6 探针 / 17 重叠记录及其原观察变异 / owner 控制，全部通过。C721 的整数后缀解析边界保持原分类。六项核心亦通过。各报告均有 483 份相同输入；合计 520 条命令日志及预期退出码、246 项源码 / AST 输出 / C / 二进制哈希复核一致。

| 报告 | 命令数 | SHA-256 |
| --- | --- | --- |
| `a4c-union-parser-final-core` | 10 | `e041db60ec915dcfa7ec60ff67fd4ce3c25ab7b90f931a7994754cf4ea2cd7ee` |
| `a4c-union-parser-fixed-snapshot` | 146 | `cb317f38e5d93283be79ed49d7fcba22da12c03ee07c0b2db02ebb770117c177` |
| `a4c-union-aggregate-regression` | 80 | `bc159ade78c9fdc762111af283c0f447e1289f45e27f00b0917e29a91508f12f` |
| `a4c-union-resource-parser-regression` | 67 | `3ed23228c3261930072fd874111d4ebaf735ede3eab7993318d9cbf70148c723` |
| `a4c-union-signature-regression` | 76 | `f109e7a7334aa0011b4772f72ef531d2fe53f166c570a78ff08078fa7c3fd218` |
| `a4c-union-flow-regression` | 141 | `70fa4563f44cc6ab5be53dde5d438ebf69a1e0336ed41e925d642d758da393cc` |

报告对应父提交 `f17511b` 加本生产 / 验收快照，之后仅补本文、索引和 workplan 状态。首轮 `a4c-union-parser-first` 在边界查询器的 i32 / usize 索引注解处失败，补显式 usize 后未改生产裁决。`a4c-union-parser-guards` 虽完成所有专项操作，但运行期间追加本文导致输入变化，最终状态为 incomplete / inputs_changed，未计入通过。固定全部输入后重新执行得到上表结果，未覆盖或删除失败记录。

本轮为 core / scoped，`complete_acceptance=false`；当前头 Full、非作者复审，以及完整成员语义和执行侧工作仍分别完成。union 的 stage 3 / code 72（资源语法为 74）仅记录现有 C11 入口的暂时范围拒绝，不是 union 的最终语言裁决。
