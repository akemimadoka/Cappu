# Stage 0 首批 I/O 原语与 `std::io`

本文记录 RFC #120 P0 第 5 项（首批 I/O）在 Stage 0（`bootstrap/`）与标准库（`stdlib/io.cappu`）中的支持范围、失败契约与边界。

## 命令行参数（`argv`）

- `cappu run <file.cappu> [runtime-options...] -- [arg...]` 与原生可执行文件 `program [runtime-options...] -- [arg...]` 均通过 `--` 分隔运行时选项与程序参数。
- `--` 之后的参数原样作为程序参数（不含可执行文件自身路径），保证 VM 与 C11 原生程序观测到完全一致的 `arg_count` 与字节内容。未提供 `--` 时程序参数列表为空。
- 编码与长路径对齐：Windows 上本机运行时从 `GetCommandLineW` 按标准 Windows 参数规则解析并转为 UTF-8，路径经 `MultiByteToWideChar(CP_UTF8)` 转换并对长路径自动通过 `GetFullPathNameW` 规范化扩展为 `\\?\` / `\\?\UNC\` 前缀后调用 `_wfopen` / `_wopen` / `GetFileAttributesW`，与 Rust VM 在非 ASCII UTF-8 参数、文件名及超 `MAX_PATH` 路径上一致；Unix 上解释器通过 `args_os` / `OsStrExt::as_bytes` 透传原始字节，不因非 UTF-8 参数 panic。
- 断管信号处理：POSIX 原生运行时启动时忽略 `SIGPIPE`（`signal(SIGPIPE, SIG_IGN)`，与 Rust 运行时一致），使向已断开的 `stdout` / `stderr` 管道写入返回 `IoFailure`（`7`）并通过 `BufferError` 交还拥有缓冲，而非被信号终止。

## Stage 0 原语

| 原语 | 签名 | 行为与失败保持 |
| --- | --- | --- |
| `io_arg_count()` | `() -> usize` | 返回 `--` 后的程序参数个数。 |
| `io_arg_read(&mut target, index)` | `(&mut Vec<u8>, usize) -> u8` | 将第 `index` 个参数字节读入暂存缓冲并原子替换 `target`；越界返回 `8`、OOM 返回 `4`，失败时保持 `target` 不变。 |
| `io_read_file(&mut target, &path)` | `(&mut Vec<u8>, &Vec<u8>) -> u8` | 按 UTF-8 路径读取整个文件并原子替换 `target`；路径为空/含 NUL/非法 UTF-8 返回 `5`，目录返回 `6`，OOM 返回 `4`，失败时保持 `target` 不变。 |
| `io_write_file(&data, &path)` | `(&Vec<u8>, &Vec<u8>) -> u8` | 以 `create_new`（`O_CREAT \| O_EXCL` / `"wbx"`）语义按路径新建并写出整文件；若目标文件已存在返回 `3` 且逐字节保留既有文件。 |
| `io_mkdir(&path)` | `(&Vec<u8>) -> u8` | 新建单层目录（非递归）；已存在（文件或目录）返回 `3`（`AlreadyExists`），父目录缺失返回 `1`（`NotFound`）。 |
| `io_remove_file(&path)` | `(&Vec<u8>) -> u8` | 删除普通文件；目标为目录时双端统一返回 `6`（`IsDirectory`），缺失返回 `1`（`NotFound`）。 |
| `io_rename(&from, &to)` | `(&Vec<u8>, &Vec<u8>) -> u8` | 原子重命名 / 替换同文件系统文件（Windows 使用 `MoveFileExW(..., MOVEFILE_REPLACE_EXISTING)`，POSIX 使用 `rename`）；源缺失返回 `1`（`NotFound`），以普通文件覆盖已有目录返回 `6`（`IsDirectory`），失败时保持目标路径不变。 |
| `io_write_stdout(&data)` / `io_write_stderr(&data)` | `(&Vec<u8>) -> u8` | 向 `stdout` / `stderr` 写出原始字节并立即 flush（Windows 原生后端临时切为 `_O_BINARY` 避免 `\n` 转义，与 Rust VM 对齐）。 |

## 状态码与 `std::io::IoError`

| 状态码 | `IoError` 分支 | 含义 |
| --- | --- | --- |
| `0` | （成功） | 操作完成 |
| `1` | `NotFound` | 文件或父目录不存在 |
| `2` | `PermissionDenied` | 权限不足 |
| `3` | `AlreadyExists` | 目标文件已存在（保留原文件） |
| `4` | `OutOfMemory` | 堆预算或内存分配不足（保留原缓冲） |
| `5` | `InvalidPath` | 路径为空、含 NUL 字节或非有效 UTF-8 |
| `6` | `IsDirectory` | 目标路径为目录 |
| `7` | `IoFailure` | 其他 OS 读写或 flush 失败 |
| `8` | `OutOfBounds` | 参数下标越界 |

`stdlib/io.cappu` 提供借用版本（返回 `Result<T, IoError>`）与拥有缓冲版本（`arg_into`、`read_file_into`、`write_file_owned`、`write_file_atomic_owned`、`write_stdout_owned`、`write_stderr_owned`，失败时通过 `BufferError { kind, buffer }` 交还调用方传入的 `Vec<u8>`）。其中 `write_file_atomic` / `write_file_atomic_owned` 要求调用方选取与目标路径处于同一文件系统且独立的临时路径（本版不含路径别名守卫；若临时路径与目标相同则无发布隔离）：先以 `create_new` 写出临时文件再原子 `rename` 到目标路径；若 `rename` 失败会**尝试删除**本次新建的临时文件（忽略 `remove_file` 返回码，权限变更等异常仍可能遗留）并保留既有目标文件；若 `write` 阶段中途失败（`IoFailure` / `7`）沿用 `io_write_file` 边界，不额外删除临时文件。该发布只保证读者可见性原子切换（旧内容或新内容），不含 `fsync`，不提供崩溃持久性保证。

## 边界与后续单元

- 本单元不改变现有 `io_read_input` / `io_write_output` / `io_set_exit` 与 `compiler/` 调用点；上述 I/O 原语均只接受 `Global` 向量，对区域后备向量 `Vec<u8, ArenaHandle<@r>>` 报 `E0002`。
- `io_write_file` 在目标已存在时返回 `AlreadyExists`（`3`）并逐字节保留原文件；若在新建文件后中途写入或关闭失败（`IoFailure` / `7`），可能遗留部分写入的新文件（VM 与 C11 行为一致）。
- Windows 上 `io_rename` 在 C11 原生侧直接调用 `MoveFileExW(..., MOVEFILE_REPLACE_EXISTING)`，而 Rust VM 的 `std::fs::rename` 在目标被其他进程以共享删除模式打开等边界下可能优先走 `FileRenameInfoEx`；此类跨进程共享打开句柄边界不承诺两端一致。开放式文件句柄、流式 `stdin`、外部进程调用及路径别名守卫（symlink / hardlink）留给后续单元。
- 专项验收见 `bootstrap/tests/stdlib_io.rs`（VM 与 C11 原生对照，含非 ASCII UTF-8 参数、超 `MAX_PATH` 长路径、断管及原子发布回归）。
