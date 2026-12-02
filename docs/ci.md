# GitHub CI

[Cappu verification](../.github/workflows/verification.yml)在 main 的 push、所有 pull request 及手动 workflow_dispatch 时执行。检查名固定为 `Full verification (Ubuntu 24.04)`，供分支规则引用。新 PR 或更新会取消同一分支 / PR 的旧运行。

CI 在 Ubuntu 24.04 x64 上调用同一个 `python verify.py` 全量入口，包括 Rust 格式、严格 Clippy、全部 Rust 测试、真实 C11 原生对照、F0 组件和两套 Coq 投影 / 核心审计。门槛以仓库当时的统一入口为准，workflow 不复制门槛列表；C0 注册表增加门槛后，CI 会随入口一起执行。

## 工具与缓存

- Rust 使用当前已通过本地验收的 nightly-2026-11-20，安装 rustfmt / Clippy；该日期的官方 Linux 发行清单与本地编译器 commit 相同。
- Coq 固定 8.20.1，OCaml 固定 4.14.2，通过 opam 的命名全局 switch 安装。OPAMROOT 位于 runner 临时目录，避免第三方工具文件进入项目输入哈希。
- Python 3 与 GCC 使用 Ubuntu 24.04 runner 的系统工具。实际路径及版本继续由验收报告记录。
- 三个官方 Actions 均锁定到完整发布 commit SHA，版本注释便于维护。

Coq 缓存只复用工具安装；命中与否都会核对版本并执行全部验收。缓存服务失败时仍安装工具、运行验证。缓存键包含 Ubuntu、架构、OCaml / Coq 版本；调整安装策略时递增键中的 v1。Rust 构建与各次验收产物均在当前 checkout 新建。

## 结果与证据

每次运行保存独立的 ci-run_id-attempt 报告目录。workflow summary 列出各门槛状态，并要求存在完整 passed 报告、非空门槛列表及全部 passed；缺工具、超时、失败或部分检查不能成为成功状态。

`verification-run_id-attempt` artifact 保留七天，包含报告、逐命令日志、原始输入、生成 C 与实际本机产物。验证失败时也执行上传；安装阶段失败而尚无报告时，summary 明确说明验证未产生报告，job 保持失败。

在 pull request 的 Checks 或 Actions 运行页打开 `Full verification (Ubuntu 24.04)`，查看摘要及 artifact。合入 main 后可在 Actions 页手动触发。该 job 验证 Linux 主机，不代替其他目标平台的实际执行证据，也不扩大 Coq 的证明范围。

## 当前验收

actionlint 1.17.1 静态检查和七项报告状态控制已通过：接受成功报告，拒绝失败、未完成、部分检查、空门槛、未执行门槛和报告缺失。相关文档的 45 个本地链接已检查。

开 PR 前的本地统一验收报告 `46d9c9e049d04566a998205facd00ef7`：13 个门槛全部 passed，包含 72 个原生对照、133 个 F0 组件场景、23 个文件驱动场景和两套 Coq 检查；313 个输入哈希在运行期间未变。报告 SHA-256 为 `d0ff6e509c20a1096deb49a41e477ba917e64f9cedf7919c377a7c1077a43a04`。验收后仅补充本节结果，源代码和配置未变。

GitHub 首次实际运行结果待记录；本地检查不代表 hosted runner 已通过。
