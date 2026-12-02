# GitHub CI

普通提交运行核心检查，PR 准备合入时再请求全量检查。两个 workflow 调用同一个 [验证器注册表](../verify.py)，profile 与门槛由入口决定。

| 场景 | 入口 | 检查名 |
| --- | --- | --- |
| main push、PR 创建 / 更新 / 重开 / 转为可审阅、手动核心检查 | [核心 workflow](../.github/workflows/verification.yml)：`python verify.py` | `Core verification (Ubuntu 24.04)` |
| PR 转为 Ready for review | [全量 workflow](../.github/workflows/full-verification.yml)：`python verify.py --full` | `Full verification (Ubuntu 24.04)` |

## 合入门槛

1. 将分支 rebase 到最新 main，完成核心及本次改动的专项检查，提交并开 draft PR。无需先跑全量。
2. 准备合入时将 PR 从 draft 转为 **Ready for review**，请求全量验收。已为 ready 的 PR 先转回 draft，再转 ready 即可请求新运行；网页按钮或 `gh pr ready <PR> --undo` / `gh pr ready <PR>` 均可。
3. 当前提交的核心与全量检查均通过后合入。推入新提交不会自动重跑全量，但旧提交的通过结果不能用于新提交；重新切换 draft → ready 请求全量即可。main 前进后须更新分支并重新验证。

main 的分支保护要求以上两个 GitHub Actions 检查、分支与 main 保持最新，并对管理员同样生效。核心检查通过仅表示核心通过。工作流以 PR 事件验证测试合并提交；手动核心运行只用于排查，不用于替代 PR 合入检查。

全量只监听 PR 的 `ready_for_review` 事件，任务名称固定且没有 job 级条件跳过。普通提交与标签事件均不会启动全量 workflow，也不会在必需检查名下产生跳过成功。新提交没有全量结果时保持不可合入；重新 ready 后对当前提交验证。若 PR 有冲突，先解决冲突再请求全量。[GitHub 必需状态检查规则](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks)说明了条件跳过与当前提交检查的限制。

曾实测按标签触发、动态命名过滤任务的方案：完整任务通过后，后续过滤运行仍使保护规则将全量判为 expected（API 合入被拒绝），因此当前方案直接在 workflow 事件层隔离请求，保留固定检查名。完整验收报告不替代 GitHub 合入门槛的实际验证。

## 工具与证据

两个 workflow 使用 Ubuntu 24.04 x64、Python 3 和 Rust nightly-2026-11-20（含 rustfmt / Clippy）。核心无需安装 Coq 或 C 工具链，超时上限 10 分钟。全量使用 GCC、Coq 8.20.1 与 OCaml 4.14.2，超时上限 90 分钟，覆盖冷缓存工具安装。OPAMROOT 在 runner 临时目录，工具缓存失败时仍安装并检查版本。所有 Actions 均锁定发布 commit SHA。

每次报告独立保存在 `build/verification/ci-run_id-attempt`，记录 profile、实际命令、工具版本、Git 提交和输入哈希。job summary 校验当前 Git SHA、干净工作区、精确门槛列表、全部 passed 以及 `complete_acceptance` 标志。缺报告、缺工具、超时、部分报告或失败均不能通过。两个 workflow 总是尝试上传证据，artifact 前缀区分 core / full，保留七天。

核心与全量各有独立并发组。新核心运行不会取消准备合入的全量运行，标签事件不触发全量 workflow。产物与检查针对当次快照，不扩大 Coq 证明范围，也不代替其他目标平台的验收。

## 核心 / 全量拆分验收

本地核心入口、profile / CLI 及报告边界测试通过；核心包含七项无需 C / Coq 的 Rust 回归。完整门槛在原有十三项基础上加入核心验证器和 Rust 核心测试，合计十五项。托管运行和 main 分支保护的实际配置记录在 [PR #10](https://github.com/akemimadoka/Cappu/pull/10)。

## 拆分前的验收证据

actionlint 1.17.1 静态检查和七项报告状态控制已通过：接受成功报告，拒绝失败、未完成、部分检查、空门槛、未执行门槛和报告缺失。相关文档的 45 个本地链接已检查。

开 PR 前的本地统一验收报告 `46d9c9e049d04566a998205facd00ef7`：13 个门槛全部 passed，包含 72 个原生后端场景（36 个编译执行、29 个无效程序、7 个范围不支持）、133 个 F0 组件场景、23 个文件驱动场景和两套 Coq 检查；313 个输入哈希在运行期间未变。报告 SHA-256 为 `d0ff6e509c20a1096deb49a41e477ba917e64f9cedf7919c377a7c1077a43a04`。该报告对应 CI 初版与 main `2222cf1`；后续修改与远端结果另列。

[首次 GitHub 运行 46819884750](https://github.com/akemimadoka/Cappu/actions/runs/46819884750)的 12 个门槛通过，`rust-tests` 失败，summary 正确拒绝通过且 artifact 上传成功。原因是 `file_io` 测试在 Unix 上先生成 `native` 二进制，再创建同名目录；Windows 的 `.exe` 后缀掩盖了冲突。`fef6893` 将测试二进制改名为 `program`，保留原有 VM / native 断言；五项本地文件 I/O 测试、格式检查和严格 Clippy 均通过。已在 [PR #10](https://github.com/akemimadoka/Cappu/pull/10#issuecomment-7336751664) 中请 B 车道复审。

首次失败报告 `ci-46819884750-1` 的 313 个输入哈希已与测试合并提交 `13c8cf5ae3252343708e7423a0e5b054aeb6ba40` 的 Git blob 对照，508 项 C / 二进制 / 输入 / 输出哈希已从下载的 artifact 复核。报告 SHA-256 为 `65efbcc47537f7ac71a794ef00e4f6d133e9f036fa9c4a62d611516337ccda87`。

[修复后的 GitHub 运行 46822946093](https://github.com/akemimadoka/Cappu/actions/runs/46822946093)完整通过，报告 `ci-46822946093-1` 对应测试合并提交 `6aa905dc46d935c9351e644c91ccecd2411efffe`（PR head `fef6893`）：13 个门槛全部 passed，420 项 Rust 测试通过，原生后端、F0 组件及文件驱动场景均通过。17 个源程序投影与 25 个范围边界、17 个调用场景与 18 个调用范围边界均完成对照；核心及投影的 coqchk 审计均无假设或不安全标记。

成功报告的 313 个输入哈希已与 Git blob 对照，508 项 artifact 哈希复核通过；报告 SHA-256 为 `8b90a1fd361974d2025af92eab42bf6e727e85cf9e2b6a5dd49cb512fad2521d`。这次运行命中 Coq 缓存，核对版本约 1 秒完成；完整验收耗时约 12 分半，summary 和 artifact 上传均成功。最新 head 的运行及非作者复审记录见 [PR #10](https://github.com/akemimadoka/Cappu/pull/10)，本次已获用户授权通过 PR 合入 main。
