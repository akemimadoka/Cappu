# Stage 0 模块接口读写（B6）

Stage 0 侧的 J1 `.cappui` / `.cappui.check` 读写与核对：v1（`scalar-v1`），以及 J1 v2 的前两片与第三片的共享引用部分（`aggregate-v1` 的透明形状、无能力的名义 class（可带单态析构）与有限标签表；`resource-v1` 的共享引用与 `borrows`）。与 F0 的 [A5.2](../compiler/interface-artifacts.md) 各自独立实现同一份[格式契约](../compiler/interfaces.md)。实现位于 [interface.rs](../../bootstrap/src/interface.rs)，单模块检查入口为 [project.rs](../../bootstrap/src/project.rs) 的 `check_module_source`。

## 入口

`cappu interface <bundle>` 读取与 F0 接口驱动相同的 `CAPPU-INTERFACE-BUNDLE 1` 请求（`MODE EMIT` 或 `MODE CHECK`），向标准输出写一行规范紧凑 JSON：

- EMIT 成功：`cappui`、`check`、`deps`、`exports`、`interface_sha256`、`mode`、`source_sha256`、`status`；
- CHECK 成功：`canonical_cappui`、`deps`、`exports`、`interface_sha256`、`mode`、`status`；
- 拒绝：`category`、`code`、`message`、`status`。

请求可在某条 `EXPECT_DEP` 之后紧跟一个 `DEP_INTERFACE <len>` 块，携带该依赖的规范 `.cappui`。编码已与车道 C 商定，尚待写入 J1 规范。块不紧跟 `EXPECT_DEP`，或同一依赖后重复出现，报格式损坏。提供的块无论模块是否使用都先核对，再进入 EMIT / CHECK：块按 CHECK 的严格读端解析，须为规范字节，损坏报格式损坏，超出已接通切片报范围不支持；SHA-256 须等于 `EXPECT_DEP` 的哈希，header 的模块与包须为该依赖，`target` 与 `spec` 须与请求一致，否则报语义不匹配。他模块类型目前仍报范围不支持，后续切片从这些块解析。

退出码 0 为通过，2 为范围不支持，1 为其他三类拒绝。成功输出的字段与 F0 驱动相同；拒绝时只承诺类别和错误码一致，`message` 是 Stage 0 自己的说明，不对照 F0 的 `reason` / 行列。

## EMIT 的检查

EMIT 不复用 F0 的标量子集检查器，而是走完整的 Stage 0 前端：

1. 上下文字符串须为非空可打印 ASCII（`spec`、目标三元串与信任绑定须非空），工具指纹须为精确构建指纹，否则分别报格式损坏和来源不匹配。
2. 源码以项目模式解析，按请求的模块身份（如 `root::caller`）注册在本包内，`root::` 导入因此与真实工程一样指向本包的其他模块。每个导入的模块用空桩代替：scalar-v1 不读取依赖接口，导入可以存在，但使用任何导入项都报范围不支持，而不是“名字不存在”。未声明的别名仍是语义错误。
3. 解析后、检查前，声明与签名须在已接通的切片内。类型声明只能是无泛型的透明 `type` 记录、裸 union 或 class，字段不内嵌，字段类型为标量或另一个这样的类型；透明形状的字段须公开，class 字段可为公开或私有（`pub read` 报范围不支持），class 只能声明无条件的 `copy`。class 可带 §2.6 的有限标签不变量与 `pub match`。无成员的 `linear concept` 可以声明；字段类型可带本模块线性概念的使用点能力（`Ticket +Live`）。class 可带无条件的单态析构（§2.3.1），此时 class 须有字段；带条件或无字段的析构与带成员的概念报范围不支持。函数不能带泛型、品牌或返回成员，也不能是普通 `extern` 声明；私有的 B3a 能力原语 `unsafe extern fn`（§2.2.1，无函数体，公开函数在 `unsafe { }` 中调用）可以声明，此时构建的 `trust_binding` 须为 `linear-cap-v1`，反之 `linear-cap-v1` 也须有能力原语，否则报语义不匹配；可以带 `ensures ownership` / `ensures borrows`；参数与返回只能是 `bool` / `i32` / `u8` / `u32` / `usize`（返回另可为 `void`）、上述类型，或指向它们的共享引用 `&T`、独占引用 `&mut T` 与 `&[u8]`；其他切片（含 `&mut [u8]`）报范围不支持。按值形参、返回值与 `&mut` 形参的内层类型可以是带本模块概念能力的无字段 class 或含它的形状。返回引用须由 `ensures borrows` 给出来源（`&u8` / `&[u8]` 可无摘要地返回静态字节）。
4. 名称解析与类型检查使用 `check_program`。之后再检查每个函数体：只允许标量与形状的字面量、构造、字段读取、局部及局部字段写入、运算符、`if` / `while` / `return` / 块和本模块函数调用，且每个已定型表达式都是标量、形状、上述 class 或指向它们的共享引用；共享借用、解引用与字节串字面量只在接口本身需要 `resource-v1`（某个公开签名含引用）时允许，否则沿用 v1 冻结的分类报范围不支持（C1347）；按值 `match` 这些标签类（语句或产值形式）也在范围内，借用匹配因操作数为引用而不支持。签名中的 class 须与 Stage 0 检查后记录的布局、Copy 和可丢弃性一致。会分配、借用或使用其他值的函数体报范围不支持，避免用空的 `effects` / `ownership` 摘要掩盖它们。
5. 只有标量签名、没有公开类型的模块仍写出 v1 原字节，私有形状只在函数体内使用时也一样。否则写 `format: 2`、`["aggregate-v1","scalar-v1"]`：公开形状与公开 class 各出一条 `type` 记录（字段按声明顺序，目标布局与 Stage 0 的 C11 布局相同；透明形状的 `copy` 为全部字段都可复制，class 的 `copy` 取其声明；`allow_drop` 为真，`capabilities` 为空，`destructor` 为 `null`，带析构的 class 写 `{"deps":[],"writes":[{"kind":"default"}]}`（阶段 1 无清理依赖，写域为独占 `self` 的默认域），其 `copy` 为假，记录使特性含 `resource-v1`；class 的私有字段标 `priv`；带标签不变量的 class 按 [#265](https://github.com/akemimadoka/Cappu/pull/265) 写出 `tag`：标签字段、union 载荷字段，以及按 invariant 分支顺序排列的成员名、`pub match` 公开名（无 `pub match` 时为 `null`）和标签值，其余类型的 `tag` 为 `null`），签名中的形状按结构展开为 `{x:i32,...}` / `union{...}`，class 写成规范身份 `<模块>::<Name>`，`fn` 记录多出 `borrows`：返回引用时写出唯一来源，`{"kind":"shared"|"exclusive","param":i,"source_path":[字段步...]}` 或 `{"kind":"static"}`，`kind` 取返回引用的种类（共享返回可从 `&mut` 形参弱化借出）；其余函数为空。签名含引用或 `borrows` / `writes` 非空时特性为 `["aggregate-v1","resource-v1","scalar-v1"]`。`writes` 按 [#269](https://github.com/akemimadoka/Cappu/pull/269) 的编码：含 `&mut` 形参的函数写 `[{"kind":"default"}]`，即 §4.2 省略 `writes` 时的默认域（可变实参可达的全部存储及可写全局）；Stage 0 不解析 `writes(...)`，所以不会写出更窄的域。其余函数写 `[]`，这是精确值而不是默认域的替身：没有可变实参，Stage 0 也没有可写全局，默认域本身为空。`ownership` 按 #274 的编码逐叶写出 Stage 0 的 `function.contract`：按值形参与存储形参（`&mut` 形参且被 `ensures ownership` 提及）的每个线性叶各一项，按 `(input_param, input_path)` 递增；`consumed` 为在该叶核销的规范概念名，`dest` 为剩余能力的归宿（返回值叶 `return`、存储形参叶 `storage`，完全核销为 `null`）；`~C` 写在按值形参的类型串上。路径含字段步与有限标签类的变体步 `{"k":"variant","member":m,"payload":p,"tag":t,"value":v}`（`tag` / `payload` 为字段序号，`member` 为 union 成员序号，`value` 为标签值）；同一输入经多个互斥成员返回时写成 `return_cases`。路径按步逐项比较，字段步先于变体步，字段步按序号、变体步依次按 `tag`、`payload`、`value`、`member` 比较，与 Stage 0 `ownership::Step` 的顺序一致；`return_cases.paths` 按同一顺序排列（[#276](https://github.com/akemimadoka/Cappu/pull/276)）。`reads` / `effects` 为空同样是精确值：默认读取域只对 `pure fn` 定义，而 Stage 0 不支持 `pure fn`；函数体检查只允许无效应的表达式（经 `&mut` 的写入与重借用由 `writes` 覆盖）。私有 class 出现在公开签名或公开类型的字段中时报范围不支持，否则读端无法解析它；私有概念出现在公开类型的字段中同样报范围不支持。公开概念在 header 之后、`type` 之前各写一条 `{"kind":"concept","linear":true,"name":...,"visibility":"pub"}`，使用点能力写成规范身份并按 ASCII 排序（`"root::main::Ticket +root::main::Live"`），`type.capabilities` 恒为 `[]`；`allow_drop` 由字段重算：含线性能力的字段使外层类型不可丢弃、不可复制。无字段的 class 是资源类（Stage 0 不把它当数据声明），其值是运行时句柄：布局与指针相同，`copy` 为假，声明 `copy` 报范围不支持。出现概念记录或不可丢弃的类型时特性含 `resource-v1`。只在私有声明中使用的概念不产生记录，模块仍可写出 v1。

诊断按 Stage 0 自身的编码分类：E0001 为格式损坏，范围不支持类诊断为 E0002，其余检查错误为语义不匹配。

## CHECK 的核对

严格解析 `.cappui`：UTF-8 无 BOM、仅 LF、无空行，每行无空白、键按 ASCII 严格递增、整数规范、字符串仅可打印 ASCII 且只有 `\"` 与 `\\` 转义。文件头先确认 `kind` 为 `header`，再按 `format` 与 `features` 判定是否支持，之后才核对其余字段形状。v1 中 `fn` 记录的未知类别（标识符形式）、非标量类型和非空摘要报范围不支持。

v2 接受 `["aggregate-v1","scalar-v1"]` 与 `["aggregate-v1","resource-v1","scalar-v1"]`，其他特性报范围不支持；头部是否带 `resource-v1` 须与记录的需要一致，否则报语义不匹配。`borrows` 按 static 在前、形参来源按 `(param, kind, source_path)` 严格递增排列，乱序或重复报格式损坏；返回引用缺来源、非引用返回带来源、static 用于非字节结果、`kind` 与返回引用种类不符、独占返回的来源不是 `&mut` 形参、来源形参越界或非引用、字段路径到达的类型与返回目标不同，都报语义不匹配；非字段步与非空 `reads` / `effects` 报范围不支持。`writes` 只能是 `[]` 或唯一的 `[{"kind":"default"}]`：`default` 重复、与其他项混排或带多余字段报格式损坏；无 `&mut` 形参却写 `default` 报语义不匹配；含 `&mut` 形参却写 `[]` 或显式写域项报范围不支持，待 `writes(...)` 接通。消费者读到 `default` 后须清除可变实参可达存储上的值、活跃成员与关系事实；Stage 0 目前只核对接口而不据依赖接口检查调用方，按接口检查调用时须遵守这一要求。`type` 记录须排在 `fn` 之前，各自按名称严格递增。读端由类型字符串重新计算每个字段与整体的布局，与记录中的对齐、偏移、大小不符时报语义不匹配；本模块的 class 引用在读完全部 `type` 记录后按依赖解析，与记录次序无关；引用没有记录的本模块 class 或 class 按值包含自身报语义不匹配。透明形状的 `copy` 与字段不一致、`copy` 的 class 含不可复制字段或没有字段、`allow_drop` 为假或透明形状带私有字段同样报语义不匹配。标签表须描述两个不同的私有字段：整数标签和 union 载荷；成员恰好覆盖每个 union 成员一次，标签值互异且在标签类型范围内，公开名要么全为 `null`，要么全部给出且互异；透明形状带标签表或标签表与字段不符报语义不匹配，标签表形式残缺报格式损坏。概念记录须位于 `type` 之前、按名称严格递增、字段与 J1 一致，`linear` 为假报范围不支持；使用点能力须是规范概念身份（裸名报格式损坏）并严格排序，引用本模块没有记录的概念或 `allow_drop` 与字段不符报语义不匹配，他模块概念报范围不支持；`~C` 只能修饰按值形参整体，出现在字段、返回值或引用内报语义不匹配。`ownership` 各项的字段与 J1 一致、按 `(input_param, input_path)` 严格递增，`consumed` 严格递增，否则报格式损坏。各项须恰好是按值形参与存储形参（被某项读取或写回的 `&mut` 形参）的全部线性叶；每项只能核销该叶携带的能力且须核销它的 `~` 能力；完全核销的叶没有归宿，其余的叶须有归宿，归宿须是返回值或 `&mut` 形参上同一 class、能力恰为剩余能力的位置，且不被两个叶同时占用；违反任一条报语义不匹配。变体步须是路径首步，且 `tag` / `payload` 与标签表、`member` 与 `value` 与同一成员相符，否则报语义不匹配（不在首步报范围不支持）；`return_cases` 至少两条、严格递增（否则报格式损坏），且须是同一标签载荷上互不相同的成员（否则报语义不匹配）；同一结果叶只能由同一形参的不同成员共同占用。Stage 0 的分支范围限制报范围不支持：带变体步的输入须整体转交到无变体的返回位置，不能核销能力、不能写入存储；变体输出只能来自无变体的按值输入；存储形参不能含线性标签载荷，存储归宿不能含变体步。线性 union、选项 / 堆载荷步与超过 256 个线性叶报范围不支持。`destructor` 须为 `null` 或 `{"deps":[],"writes":[{"kind":"default"}]}`：非空 `deps`、`writes` 为 `[]` 或显式写域项，以及无字段 class 带析构报范围不支持；`destructor` 不是对象、键不符、`deps` 非字符串数组、`writes` 中 `default` 重复或带多余字段报格式损坏；透明形状带析构、析构 class 声明 `copy` 或含不可丢弃（带线性能力）的字段报语义不匹配。非空能力表、非空 `reads` / `effects`，以及 `&[u8]` 以外的切片、嵌套或存入字段的引用、容器、其他模块的 class 报范围不支持（`borrows` 的核对见下），残缺的类型字符串报格式损坏。`.cappui.check` 的 `format` 须与接口相同。

随后依次核对：目标、包 / 模块身份、规范版本、依赖哈希（语义不匹配）；`.cappui.check` 的存在、形状及与当前构建的全部绑定（来源不匹配）；最后用解析出的模型重新生成规范字节，须与输入完全相同。

## 验收

`stage0-interface` 门槛（[verify_interface_stage0.py](../../compiler/verify_interface_stage0.py)）在共用的 C1300–C1342 黄金夹具上运行 Stage 0：EMIT 正例逐字节对照黄金 `.cappui` / `.cappui.check` 并经独立参考校验器复核，再由 Stage 0 读回；私有函数体变化后的旧检查记录须报来源不匹配；反例核对类别与错误码。另含损坏包头、BOM、CRLF 三项控制；非标量私有签名、分配函数体、泛型、独占切片、只在私有函数中使用共享或独占引用、经 `extern` 核销能力、`pub read` 字段、私有 class 泄漏、含 Option 字段与泛型的形状、依赖项使用 / 导入、未声明别名和空 `spec` 十七项范围探针（含私有概念泄漏与无字段析构类）；十四项 v2 探针（带析构的 class 及其嵌套、概念与使用点能力字段、标签类的变体输入 / 变体返回 / `return_cases`（标签值次序与成员次序不同）、按值转交 / 装入记录 / 取出字段 / 经存储形参交换与原位保持的 ownership 摘要、只在私有声明中使用概念仍出 v1、共享引用的字段路径 / 整体 / `&[u8]` 来源与静态字节返回、独占引用的字段写入 / 解引用写入 / 重借用 / 独占与弱化共享返回 / 独占 class 形参、嵌套记录与 union、只在体内用私有形状或私有 class 仍出 v1、空形状、含私有字段与 Copy 声明的 class、带 `pub match` 及只有 invariant（负标签值、Copy）的标签类和按值匹配、后排 class 的前向引用），每项须读回不变；对形状输出做 12 项变异，逐项核对特性（含无引用却声明 `resource-v1`）、布局、Copy、能力、非引用返回带 `borrows`、缺特性的引用形参 / 他模块 class、残缺类型串、缺字段和记录次序的拒绝类别；对 class 输出做 10 项变异，核对 Copy / 可丢弃性重算、形状私有字段、缺失与自包含的 class、他模块 class、能力修饰，以及公开字段或透明形状上的标签表；对共享引用输出做 10 项变异，核对缺失来源、static 误用、路径类型不符与越界、形参越界、来源乱序、独占来源、非字段步、独占切片形参和缺 `resource-v1` 特性；对独占引用输出做 10 项变异，核对无 `&mut` 的 `default`、含 `&mut` 的 `[]`、`default` 重复或带字段、显式写域、非数组 `writes`、来源种类与返回种类不符、独占返回借自共享形参和独占切片形参；对能力输出做 13 项变异，核对未知 / 他模块 / 裸名概念、`~C`、`allow_drop` 两个方向的重算、无字段 class 的句柄布局与非 Copy、非线性概念、缺失 / 后置 / 多字段的概念记录与缺 `resource-v1`；对 ownership 输出做 15 项变异，核对缺叶、非线性叶、乱序、未知或已核销的能力、缺归宿、归宿类型不符或越界、两叶同一归宿、按值形参作存储归宿、非字段步、非标签结果上的 `return_cases`、多余字段、未核销的 `~` 与返回值上的 `~`；对变体路由输出做 11 项变异，核对 `return_cases` 乱序、单条与同成员，未知标签值、错误标签字段、非首步变体、变体步多余字段与非整数值，缺少或乱序的成员叶，以及核销带变体步的输入；对析构输出做 8 项变异，核对清理依赖、空写域、重复 `default`、多余字段、非对象析构、析构 class 的 Copy 与透明记录上的析构；含线性字段的析构 class 与无字段析构类由单元测试以手写记录核对；对标签类输出做 8 项变异，核对重复、越界的标签值，未知、缺失的成员，部分或重复的公开名，非 union 载荷，以及残缺的标签值；三项能力原语探针（`linear-cap-v1` 下写出发放、全部核销与部分核销的摘要并读回，读回时改用 `none-v1` 报来源不匹配；同一源码用 `none-v1` 写出、无原语却用 `linear-cap-v1` 均报语义不匹配）；八项依赖接口控制（附带合法依赖接口时照常写出，哈希、身份或 `spec` 不符报语义不匹配，损坏或超出切片的块分别报格式损坏与范围不支持，块不紧跟 `EXPECT_DEP` 或重复报格式损坏）；以及三项工程对照（未使用的同包导入、自导入、嵌套模块路径），同一源码的 EMIT 结论须与真实多模块工程 `cappu check` 一致。F0 由 `f0-interface` 门槛对照同一组黄金字节，两端因此逐字节一致。共用夹具 C1315（公开 class 报范围不支持）早于 class 切片：F0 维持原预期，Stage 0 改为须写出 v2 并读回不变，待 A5.5 接通 class 后改为共同预期。

```powershell
python compiler/verify_interface_stage0.py --cappu build/stage0/release/cappu.exe
```

## 与 F0 尚未一致的输入

以下输入不在已冻结的夹具内，两端判定不同，待车道 C 裁决后补为共同夹具：

| 输入 | Stage 0 | F0 |
| --- | --- | --- |
| `import dep_a::core::{g};` 后调用 `g()` | 范围不支持（依赖项） | 语义不匹配 |
| 未导入的别名 `b::g()` | 语义不匹配（未知别名） | 范围不支持 |
| EMIT 上下文 `spec` 为空 | 格式损坏 | 接受，但写出的 `"spec":""` 被自己的读端拒收 |

多错误输入的报告顺序也未约定：两端都按各自检查次序报告首个错误，规范只要求类别区分，不要求优先级。

## 未完成

- v2 接通透明形状与无资源 class（含标签表），共享 / 独占引用与默认写域，以及本模块线性概念与字段上的使用点能力，以及签名中的线性值与 ownership 摘要（字段与变体路径、`return_cases`；转交、存储交换、原位保持，以及经私有能力原语的发放与全部 / 部分核销），以及字段全可丢弃的单态析构 class。他模块 class（需读取依赖接口）、显式 `writes(...)` 写域、经普通 `extern` 核销能力、带条件或无字段的析构、析构清理依赖与显式析构写域及泛型模板待后续切片；v2 尚无与 F0 A5.5 共同冻结的黄金夹具，逐字节一致待双方按同一切片对照。
- 尚未接入真实多文件构建；Stage 0 的 `cappu check` / `build` 仍直接读取依赖源码，不消费 `.cappui`。
