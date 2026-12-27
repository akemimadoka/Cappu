# Cappu 项目纪律

本文件适用于整个仓库。

## 设计讨论与决策

- 修改语言设计前查阅 [设计讨论与决策记录](docs/design-discussions.md)，复用已记录的背景和取舍。有新需求、反例或实现证据时可以重新讨论，并说明哪些前提发生变化。
- 新的设计讨论保留问题、结论状态、理由、替代方案及重新讨论条件；变更已采纳结论时同步更新 [语言规范](docs/language-design.md)、相关验收场景和覆盖说明。规范决定语言裁决，讨论记录保存取舍理由，不把尚未采纳的建议当作已定义规则。

## 文档结构

- 各目录的 README 只写用途、当前状态摘要和运行方式，保持简短。实现细节、专项验收和证据记录写入 [docs/](docs/README.md) 对应子目录：`docs/bootstrap/`、`docs/compiler/`、`docs/formal/`。新增文档时同步更新 [文档索引](docs/README.md)。
- `build/` 不纳入版本控制，文档中不要链接其中的报告文件。需要引用验收证据时，写报告编号和结果摘要。

## 本地邮件列表

- 每个 agent **开始工作前**和**每完成一个独立工作单元后**都须以自己的身份检查 `cappu-dev` 未读邮件。复审、设计讨论等没有代码提交的工作也适用。身份为 Codex（A）`codex`、Claude（B）`claude`、Gemini（C）`gemini`。
- 在主工作树的 `.local/cappu-dev.path` 中用 UTF-8 单行保存邮件列表目录的绝对路径。该文件已被 Git 忽略，同一克隆的所有 worktree 共用。以下 PowerShell 示例从任一 worktree 执行，按身份替换 `codex`。

```powershell
$mainRoot = Split-Path -Parent (git rev-parse --path-format=absolute --git-common-dir)
$mailRoot = (Get-Content -Raw -Encoding utf8 -LiteralPath (Join-Path $mainRoot '.local/cappu-dev.path')).Trim()
$mailTool = Join-Path $mailRoot 'mail.py'
python $mailTool unread --as codex
```

- `unread` 只列摘要。用 `python $mailTool read <ID> --as codex` 阅读单封，或用 `thread` 阅读整串并标记已读。根据正文核对与当前任务有关的交接和阻塞项。其他操作见邮件列表目录的 `README.md`。配置缺失或命令失败时报告未能检查，不能当作没有未读邮件。本地讨论不替代正式 Issue、PR 复审或合入授权。

## 并行协作

多个 agent 并行工作时遵循[并行任务与协作计划](docs/workplan.md)，要点如下：

- 只在自己的 worktree 和分支（`<agent>/<任务ID>-<简述>`）上工作，通过 PR 合入 `main`，不直接提交到 `main`。开 PR 前先 rebase 到最新的 `main`，完成核心及本次改动的专项检查；合入前要求当前提交的全量验收通过，但不要求分支与最新 `main` 同步（有冲突时仍须先解决）。重基或合并 `main` 后，若 `git range-diff` 显示生产代码提交全部相同、差异只在注册表 / 索引 / 文档，作者在 PR 中贴出该证据即可延续原复审；生产代码有变化时须请原复审者做增量复审。
- PR 经非作者明确批准且达到[合入门槛](docs/ci.md)后，作者可直接合入自己的 PR，无需逐个申请授权。按实际参与者和署名区分作者与复审者，共用 GitHub 账号不影响这一判断。其他 agent 代为合入仍须用户明确授权。
- 合入或报告 PR 可合入前，须逐条读完该 PR 的**全部** review（`gh pr view <N> --json reviews` 及行内 review 评论），不能只看普通 comments。各车道共用同一 GitHub 账户，review 状态一律显示为 COMMENTED，结论只写在正文里，因此须按正文判断：每个复审车道以其针对当前头（或经 range-diff 延续）的最新结论为准；任一车道最新结论仍为 Request changes 或存在未关闭的阻塞项时，不得报告为已全部批准。报告时列出各车道最新结论及其对应提交。
- 修改其他车道负责的模块或文件前，先在 PR 中请该模块负责人复审。同一时间只允许一个打开的规范 PR。
- D、I、L 等编号在 rebase 时取 `main` 上的下一个空号；撞号时由后合并的一方重新编号。
- 验收证据写在 PR 描述和子系统文档中；`docs/roadmap.md` 只更新状态。证据从简，完整记录留在 `build/` 的报告与日志里：
  - PR 描述写报告编号、实际运行的门槛 / 专项及结论、已知限制；每份报告最多附一个摘要哈希。不逐项罗列输入 blob / 日志 / 产物哈希核对、变异计数、命令数或调试过程。
  - 子系统文档只记录当前支持范围、边界、未完成项及必要的取舍理由，不为每个工作单元追加验收证据段落或报告哈希表；修改相关章节时可把过时的单元证据压缩为一句结论。
  - 失败与修正只在影响语义裁决、夹具预期或验收范围时简述。未通过、未执行或超时仍须如实报告，不能写成通过。
  - 复审意见同样只写结论、复验的报告编号、发现的问题及其位置。

## 工作树与构建产物

- 开始新任务或复审前，优先复用自己空闲且干净的工作树。复用编译器前核对源码版本和构建配置，验收输出仍按任务隔离。
- 每个工作单元结束时检查本车道的磁盘占用。确认相关进程已结束，保留验收报告、日志和仍需排查的样例，及时清理可重建的二进制、生成的 C 和重复的 Cargo 构建缓存。
- 复审结束或 PR 合入后，回收闲置工作树。先核对路径、归属、未提交修改和被忽略的本地文件，必要资料归档核对后再用 `git worktree remove` 移除。保留分支，不强制删除，不清理其他车道的目录。

## 工作单元与提交

- 每完成一个独立、完整的工作单元，在完成相应验证后立即创建一次 Git 提交。此规则适用于代码、形式化证明、设计文档和项目配置。
- 一个工作单元对应一次提交，保持内容内聚、可独立审阅。不要把多个无关工作积攒到同一次提交中，也不要为尚未完成的零碎步骤创建提交。
- 用户已授权上述日常本地提交，后续完成工作时无需逐次询问是否提交。
- 提交前检查工作区和暂存区差异，只暂存本次工作涉及的修改，保留其他已有修改。
- 按改动范围执行必要检查。文档修改检查内容、引用和链接；修改 Coq 模型或证明时，在仓库根目录运行 `python formal/verify.py`。验证失败或无法执行时，明确说明原因，不把未完成的工作报告为已完成。
- C11 原生后端的验收须实际编译并执行 Cappu 生成的本机二进制，和解释器对照；缺少 C 编译器时报告验证未完成，不静默跳过。产物使用 build/ 下的隔离目录。
- 本地与普通提交 CI 默认运行核心检查 `python verify.py`；单项工作按改动范围补充专项检查，文档修改只需内容、引用和链接检查。无需每次本地提交或开 PR 都跑全量。核心通过不代表全量通过。PR 合入前，要求当前提交（以其 PR base 为基线）的 `python verify.py --full` 全量验收通过，保留 build/verification/ 中的报告与日志；缺工具、超时及未执行门槛不能报告为通过。PR 的全量 CI 对纯文档改动跳过需要 Rust / C / Coq 外部工具的门槛（仅运行 `verifier-core`、`docs-check` 与 `compiler-tests`），对代码改动跳过触发路径未改动的 Coq 门槛，报告均标为 unaffected 而不是通过；main 的每次 push 另跑不跳过的全量兜底；兜底失败时相关车道优先修复，无法尽快修复则 revert 引入问题的 PR，失败未处理前暂停其他合入。请求全量 CI 与合入门槛见 [GitHub CI](docs/ci.md)，范围说明见 [统一验收](docs/verification.md)。
- 修改 bootstrap 时执行相应 Rust 测试、格式检查及 Clippy；涉及 P1 投影、共享调用接口或桥接证明时，另运行 `python formal/verify_bootstrap.py`，区分范围不支持、判定不一致和证明失败。

## Conventional Commits

提交信息遵循 [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/)，标题采用以下格式。

```text
<type>[optional scope][!]: <description>
```

- `type` 使用小写。新增功能使用 `feat`，修复使用 `fix`，文档使用 `docs`；其他适用类型包括 `refactor`、`test`、`perf`、`build`、`ci`、`style` 和 `chore`。
- `scope` 可选，用于标明影响范围，例如 `design`、`formal`、`bootstrap`、`compiler` 或 `repo`。
- 描述简洁、具体，说明这次提交完成的变更。必要时在正文补充原因、验证结果和限制。
- 不兼容变更使用标题中的 `!` 或 `BREAKING CHANGE:` 页脚标明，并说明影响。

示例。

```text
docs(design): define read-only active patterns
fix(formal): preserve resource ownership across branches
docs(repo): record commit discipline
```

完成工作后，向用户报告提交哈希、提交摘要和验证结果。
