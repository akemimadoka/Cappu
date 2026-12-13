use cappu_bootstrap::{
    compile,
    diagnostics_json::{display_path, CheckMode, CheckReport},
    emit_agg_call_coq, emit_call_coq, emit_coq, match_statement_ends,
    native::{self, BuildConfig},
    project::{compile_project, ProjectProgram},
    runtime::{CapturedStreams, Config, HeapOptions, HostOp, IoOptions},
    shape_declarations, Category, CheckedProgram, Diagnostic,
};
use std::{
    env,
    ffi::{OsStr, OsString},
    fs,
    path::{Path, PathBuf},
    process::ExitCode,
};

fn os_arg_bytes(arg: &OsStr) -> Vec<u8> {
    #[cfg(unix)]
    {
        use std::os::unix::ffi::OsStrExt;
        arg.as_bytes().to_vec()
    }
    #[cfg(not(unix))]
    {
        arg.to_string_lossy().into_owned().into_bytes()
    }
}

fn require_utf8_arg(arg: &OsStr) -> Result<&str, String> {
    arg.to_str()
        .ok_or_else(|| "non-UTF-8 command-line argument".to_owned())
}

const USAGE: &str = "Cappu bootstrap (M0 + M1 data/control)\n\
Usage: cappu check <file.cappu | cappu.toml> [--format text|json]\n\
       cappu emit-ir <file.cappu>\n\
       cappu emit-c <file.cappu> [--entry main] [--bind name=issue|consume|unit|observe]\n\
       cappu build <file.cappu> -o <executable> [--entry main] [--bind name=issue|consume|unit|observe] [--cc path] [--cc-arg arg]\n\
       cappu emit-coq <file.cappu> [--bind name=issue|consume|unit|observe]\n\
       cappu emit-coq-calls <file.cappu> [--bind name=consume]\n\
       cappu emit-coq-aggregates <file.cappu>\n\
       cappu run <file.cappu> [--entry main] [--bind name=issue|consume|unit|observe] [--choices 01...] [--fuel N] [--heap-budget N] [--trace-heap yes|no] [--input path] [--output path] [-- arg...]\n\
       cappu run-batch <file.cappu | cappu.toml> <cases>\n\
       cappu interface <bundle>";

#[derive(Clone, Copy, PartialEq, Eq)]
enum CheckFormat {
    Text,
    Json,
}

fn emit_json_report(report: &CheckReport) -> ExitCode {
    println!("{}", report.to_json());
    ExitCode::from(report.exit_code)
}

/// The stderr text and exit status `cappu` reports for `error`.
fn report_text(path: &str, source: &str, error: &Diagnostic) -> (u8, String) {
    let mut text = format!(
        "{path}:{}:{}: error[{}]: {}\n",
        error.span.line, error.span.column, error.code, error.message
    );
    if let Some(line) = source.lines().nth(error.span.line.saturating_sub(1)) {
        text.push_str(&format!("  {line}\n"));
        text.push_str(&format!(
            "  {}^\n",
            " ".repeat(error.span.column.saturating_sub(1))
        ));
    }
    let code = match error.category {
        Category::InvalidProgram => 1,
        Category::Unsupported => 2,
        Category::Runtime => 3,
        Category::Build => 4,
    };
    (code, text)
}

fn report(path: &str, source: &str, error: &Diagnostic) -> ExitCode {
    let (code, text) = report_text(path, source, error);
    eprint!("{text}");
    ExitCode::from(code)
}

struct Options {
    config: Config,
    heap: HeapOptions,
    io: IoOptions,
    entry: String,
    native: BuildConfig,
    output: Option<PathBuf>,
    check_format: Option<CheckFormat>,
}

/// The options after `<command> <path>` in `raw_args`.
fn parse_options(command: &str, raw_args: &[OsString]) -> Result<Options, String> {
    let mut config = Config::default();
    let mut heap = HeapOptions::default();
    let mut io = IoOptions::default();
    let mut entry = "main".to_owned();
    let mut native = BuildConfig::default();
    let mut output = None;
    let mut check_format: Option<CheckFormat> = None;
    let mut opt_level_seen = false;
    let mut at = 2;
    while at < raw_args.len() {
        if command == "run" && raw_args[at] == "--" {
            io.args = raw_args[at + 1..]
                .iter()
                .map(|arg| os_arg_bytes(arg))
                .collect();
            break;
        }
        let option = require_utf8_arg(&raw_args[at])?;
        if ![
            "check",
            "run",
            "emit-coq",
            "emit-coq-calls",
            "emit-c",
            "build",
        ]
        .contains(&command)
        {
            return Err(format!("unexpected option '{option}'"));
        }
        let raw_value = raw_args
            .get(at + 1)
            .ok_or_else(|| format!("missing value for '{option}'"))?;
        let value = require_utf8_arg(raw_value)?;
        if command == "check" && option != "--format" {
            return Err(format!("{command} does not accept '{option}'"));
        }
        if ["emit-coq", "emit-coq-calls"].contains(&command) && option != "--bind" {
            return Err(format!("{command} does not accept '{option}'"));
        }
        let allowed = match option {
            "--format" => command == "check",
            "--bind" => command != "check",
            "--entry" => !["check", "emit-coq"].contains(&command),
            "--choices" | "--fuel" | "--heap-budget" | "--trace-heap" | "--input" | "--output" => {
                command == "run"
            }
            "-o" | "--cc" | "--opt-level" | "--cc-arg" => command == "build",
            _ => false,
        };
        if !allowed {
            return Err(format!("{command} does not accept '{option}'"));
        }
        match option {
            "--format" => {
                if check_format.is_some() {
                    return Err("duplicate '--format' option".into());
                }
                check_format = Some(match value {
                    "text" => CheckFormat::Text,
                    "json" => CheckFormat::Json,
                    _ => return Err("--format accepts text or json".into()),
                });
            }
            "--entry" => entry = value.to_owned(),
            "--input" => io.input = Some(PathBuf::from(raw_value)),
            "--output" => io.output = Some(PathBuf::from(raw_value)),
            "-o" => output = Some(PathBuf::from(raw_value)),
            "--cc" => native.cc = raw_value.clone(),
            "--opt-level" => {
                if opt_level_seen {
                    return Err("duplicate '--opt-level' option".into());
                }
                opt_level_seen = true;
                native.opt_level =
                    native::opt_level(value).ok_or("--opt-level accepts 0, 1, 2, 3 or s")?;
            }
            "--cc-arg" => native.cc_args.push(raw_value.clone()),
            "--choices" => {
                config.choices = value
                    .chars()
                    .map(|c| match c {
                        '0' => Ok(false),
                        '1' => Ok(true),
                        _ => Err("--choices accepts only 0 and 1".to_owned()),
                    })
                    .collect::<Result<_, _>>()?
            }
            "--fuel" => {
                config.fuel = value
                    .parse()
                    .map_err(|_| "--fuel needs a nonnegative integer".to_owned())?
            }
            "--heap-budget" => {
                let budget = value
                    .bytes()
                    .all(|b| b.is_ascii_digit())
                    .then(|| value.parse::<usize>().ok())
                    .flatten()
                    .ok_or("--heap-budget needs a nonnegative integer")?;
                heap.budget = Some(budget);
            }
            "--trace-heap" => {
                heap.trace = match value {
                    "yes" => true,
                    "no" => false,
                    _ => return Err("--trace-heap accepts yes or no".into()),
                }
            }
            "--bind" => {
                let (name, op) = value
                    .split_once('=')
                    .ok_or_else(|| "--bind needs name=operation".to_owned())?;
                let op = match op {
                    "issue" => HostOp::Issue,
                    "consume" => HostOp::Consume,
                    "unit" => HostOp::Unit,
                    "observe" => HostOp::Observe,
                    _ => return Err(format!("unknown host operation '{op}'")),
                };
                if name.is_empty() || config.bindings.insert(name.to_owned(), op).is_some() {
                    return Err(format!("empty or duplicate host binding '{name}'"));
                }
            }
            _ => return Err(format!("unknown option '{option}'")),
        }
        at += 2;
    }
    Ok(Options {
        config,
        heap,
        io,
        entry,
        native,
        output,
        check_format,
    })
}

fn run() -> Result<ExitCode, String> {
    let raw_args: Vec<OsString> = env::args_os().skip(1).collect();
    if raw_args.is_empty()
        || (raw_args.len() == 1 && (raw_args[0] == "--help" || raw_args[0] == "-h"))
    {
        println!("{USAGE}");
        return Ok(ExitCode::SUCCESS);
    }
    if raw_args.len() == 1 && raw_args[0] == "--version" {
        println!("cappu bootstrap 0.1.0 (M0 + M1 data/control)");
        return Ok(ExitCode::SUCCESS);
    }
    // Undocumented D065 migration helper: one line per old `struct` /
    // `union` declaration: kind, keyword offset, end of the name or generic
    // parameters, offset of the closing `}`, and 1 when a `;` already follows.
    if raw_args.len() == 2 && raw_args[0] == "__shape-declarations" {
        let target = require_utf8_arg(&raw_args[1])?;
        let source = fs::read_to_string(target).map_err(|e| format!("{target}: {e}"))?;
        let decls =
            shape_declarations(&source, false).or_else(|_| shape_declarations(&source, true));
        return Ok(match decls {
            Ok(decls) => {
                for d in decls {
                    let kind = if d.union { "union" } else { "struct" };
                    println!(
                        "{kind} {} {} {} {}",
                        d.keyword,
                        d.head_end,
                        d.close,
                        u8::from(d.terminated)
                    );
                }
                ExitCode::SUCCESS
            }
            Err(error) => {
                eprintln!(
                    "error[{}] at byte {}: {}",
                    error.code, error.span.offset, error.message
                );
                ExitCode::from(1)
            }
        });
    }
    // Undocumented migration helper: byte offsets just after each match
    // statement's closing `}` under the current statement grammar.
    if raw_args.len() == 2 && raw_args[0] == "__match-statement-ends" {
        let target = require_utf8_arg(&raw_args[1])?;
        let source = fs::read_to_string(target).map_err(|e| format!("{target}: {e}"))?;
        let ends =
            match_statement_ends(&source, false).or_else(|_| match_statement_ends(&source, true));
        return Ok(match ends {
            Ok(ends) => {
                for end in ends {
                    println!("{end}");
                }
                ExitCode::SUCCESS
            }
            Err(error) => {
                eprintln!(
                    "error[{}] at byte {}: {}",
                    error.code, error.span.offset, error.message
                );
                ExitCode::from(1)
            }
        });
    }
    // B6: J1 v1 interface emit / check over a CAPPU-INTERFACE-BUNDLE 1 request.
    if raw_args.len() == 2 && raw_args[0] == "interface" {
        let target = require_utf8_arg(&raw_args[1])?;
        let raw = fs::read(target).map_err(|e| format!("{target}: {e}"))?;
        let outcome = cappu_bootstrap::interface::run_bundle(&raw);
        std::io::Write::write_all(&mut std::io::stdout(), &outcome.json)
            .map_err(|e| format!("stdout: {e}"))?;
        return Ok(ExitCode::from(outcome.exit));
    }
    if raw_args[0] == "run-batch" {
        return run_batch(&raw_args);
    }
    let command = require_utf8_arg(&raw_args[0])?;
    if ![
        "check",
        "emit-ir",
        "emit-coq",
        "emit-coq-calls",
        "emit-coq-aggregates",
        "emit-c",
        "build",
        "run",
    ]
    .contains(&command)
    {
        return Err(format!("unknown command '{command}'\n{USAGE}"));
    }
    let path = require_utf8_arg(raw_args.get(1).ok_or_else(|| USAGE.to_owned())?)?;
    let Options {
        config,
        heap,
        io,
        entry,
        mut native,
        output,
        check_format,
    } = parse_options(command, &raw_args)?;
    if command == "build" && output.is_none() {
        return Err("build requires -o <executable>".into());
    }
    let project_input = Path::new(path)
        .file_name()
        .is_some_and(|name| name == "cappu.toml");
    if project_input && ["emit-coq", "emit-coq-calls", "emit-coq-aggregates"].contains(&command) {
        return Ok(report(
            path,
            "",
            &Diagnostic {
                category: Category::Unsupported,
                code: "E0002",
                span: Default::default(),
                message: "project modules are outside the single-source Coq profiles".into(),
            },
        ));
    }
    let json_check = command == "check" && check_format == Some(CheckFormat::Json);
    let check_mode = if project_input {
        CheckMode::Project
    } else {
        CheckMode::File
    };
    let project = if project_input {
        match compile_project(Path::new(path)) {
            Ok(project) => Some(project),
            Err(error) => {
                if json_check {
                    return Ok(emit_json_report(&CheckReport::from_diagnostic(
                        check_mode,
                        path,
                        display_path(&error.path),
                        &error.diagnostic,
                    )));
                }
                return Ok(report(
                    &error.path.to_string_lossy(),
                    &error.text,
                    &error.diagnostic,
                ));
            }
        }
    } else {
        None
    };
    let source = if project_input {
        String::new()
    } else {
        match fs::read_to_string(path) {
            Ok(source) => source,
            Err(error) => {
                let message = format!("{path}: {error}");
                if json_check {
                    let real_file = fs::canonicalize(path)
                        .map(|canonical| display_path(&canonical))
                        .unwrap_or_else(|_| display_path(Path::new(path)));
                    return Ok(emit_json_report(&CheckReport::io_error(
                        check_mode, path, real_file, message,
                    )));
                }
                return Err(message);
            }
        }
    };
    if ["emit-coq", "emit-coq-calls", "emit-coq-aggregates"].contains(&command) {
        let exported = match command {
            "emit-coq" => emit_coq(&source, &config.bindings),
            "emit-coq-calls" => emit_call_coq(&source, &config.bindings),
            _ => emit_agg_call_coq(&source),
        };
        return match exported {
            Ok(coq) => {
                print!("{coq}");
                Ok(ExitCode::SUCCESS)
            }
            Err(error) => Ok(report(path, &source, &error)),
        };
    }
    let single;
    let program = if let Some(project) = &project {
        &project.program
    } else {
        single = match compile(&source) {
            Ok(program) => program,
            Err(error) => {
                if json_check {
                    let real_file = fs::canonicalize(path)
                        .map(|canonical| display_path(&canonical))
                        .unwrap_or_else(|_| display_path(Path::new(path)));
                    return Ok(emit_json_report(&CheckReport::from_diagnostic(
                        check_mode, path, real_file, &error,
                    )));
                }
                return Ok(report(path, &source, &error));
            }
        };
        &single
    };
    let diagnostic = |error: Diagnostic| {
        if let Some(location) = project
            .as_ref()
            .and_then(|project| project.location(error.clone()))
        {
            report(
                &location.path.to_string_lossy(),
                &location.text,
                &location.diagnostic,
            )
        } else {
            report(path, &source, &error)
        }
    };
    match command {
        "check" => {
            if json_check {
                let modules = project.as_ref().map_or(1, |project| project.module_count());
                return Ok(emit_json_report(&CheckReport::ok(
                    check_mode,
                    path,
                    program.function_count(),
                    modules,
                )));
            }
            if let Some(project) = &project {
                println!(
                    "checked {} functions in {} modules",
                    program.function_count(),
                    project.module_count()
                );
            } else {
                println!("checked {} functions", program.function_count());
            }
        }
        "emit-ir" => match program.emit_ir() {
            Ok(ir) => print!("{ir}"),
            Err(error) => return Ok(diagnostic(error)),
        },
        "emit-c" => match program.emit_c11(&entry, &config.bindings, path) {
            Ok(c) => print!("{c}"),
            Err(error) => return Ok(diagnostic(error)),
        },
        "build" => {
            let output = output.unwrap();
            if let Some(project) = &project {
                if let Err(error) = project.check_output(&output) {
                    return Ok(diagnostic(error));
                }
            } else {
                let input = fs::canonicalize(path).map_err(|e| format!("{path}: {e}"))?;
                for artifact in [&output, &output.with_extension("c")] {
                    if fs::canonicalize(artifact).is_ok_and(|artifact| artifact == input) {
                        return Err("build output would overwrite the Cappu input file".into());
                    }
                }
            }
            native.entry = entry;
            native.bindings = config.bindings;
            match program.build_native(path, &output, &native) {
                Ok(output) => println!(
                    "built {}\ngenerated {}",
                    output.executable.display(),
                    output.c_source.display()
                ),
                Err(error) => return Ok(diagnostic(error)),
            }
        }
        "run" => {
            let mut events = Vec::new();
            let result = program.run_with_io(&entry, config, heap, io, &mut events);
            for event in events {
                eprintln!("{event}");
            }
            match result {
                Ok(outcome) => {
                    let _ = std::io::Write::write_all(
                        &mut std::io::stdout(),
                        format!("{}\n", outcome.to_json()).as_bytes(),
                    );
                    return Ok(ExitCode::from(outcome.exit_status));
                }
                Err(error) => return Ok(diagnostic(error)),
            }
        }
        _ => unreachable!(),
    }
    Ok(ExitCode::SUCCESS)
}

/// The program a `run-batch` checks once, or the report every case gets.
enum BatchProgram {
    Project(Box<ProjectProgram>),
    Single(String, Box<CheckedProgram>),
    Failed(u8, String),
}

/// One case's result exactly as `cappu run` would report it.
struct CaseResult {
    exit: u8,
    stdout: Vec<u8>,
    stderr: Vec<u8>,
}

fn batch_program(path: &str) -> BatchProgram {
    let project_input = Path::new(path)
        .file_name()
        .is_some_and(|name| name == "cappu.toml");
    if project_input {
        return match compile_project(Path::new(path)) {
            Ok(project) => BatchProgram::Project(Box::new(project)),
            Err(error) => {
                let (code, text) = report_text(
                    &error.path.to_string_lossy(),
                    &error.text,
                    &error.diagnostic,
                );
                BatchProgram::Failed(code, text)
            }
        };
    }
    let source = match fs::read_to_string(path) {
        Ok(source) => source,
        Err(error) => return BatchProgram::Failed(2, format!("cappu: {path}: {error}\n")),
    };
    match compile(&source) {
        Ok(program) => BatchProgram::Single(source, Box::new(program)),
        Err(error) => {
            let (code, text) = report_text(path, &source, &error);
            BatchProgram::Failed(code, text)
        }
    }
}

fn batch_case(path: &str, program: &BatchProgram, options: Options) -> CaseResult {
    let (checked, source, project) = match program {
        BatchProgram::Failed(exit, text) => {
            return CaseResult {
                exit: *exit,
                stdout: Vec::new(),
                stderr: text.clone().into_bytes(),
            }
        }
        BatchProgram::Project(project) => (&project.program, "", Some(project)),
        BatchProgram::Single(source, program) => (&**program, source.as_str(), None),
    };
    let capture = std::rc::Rc::new(std::cell::RefCell::new(CapturedStreams::default()));
    let mut io = options.io;
    io.capture = Some(capture.clone());
    let mut events = Vec::new();
    let result = checked.run_with_io(
        &options.entry,
        options.config,
        options.heap,
        io,
        &mut events,
    );
    let CapturedStreams {
        mut stdout,
        mut stderr,
    } = std::mem::take(&mut *capture.borrow_mut());
    for event in events {
        stderr.extend_from_slice(format!("{event}\n").as_bytes());
    }
    let exit = match result {
        Ok(outcome) => {
            stdout.extend_from_slice(format!("{}\n", outcome.to_json()).as_bytes());
            outcome.exit_status
        }
        Err(error) => {
            let (exit, text) = match project.and_then(|project| project.location(error.clone())) {
                Some(location) => report_text(
                    &location.path.to_string_lossy(),
                    &location.text,
                    &location.diagnostic,
                ),
                None => report_text(path, source, &error),
            };
            stderr.extend_from_slice(text.as_bytes());
            exit
        }
    };
    CaseResult {
        exit,
        stdout,
        stderr,
    }
}

/// `cappu run-batch <path> <cases>`: check the program once, then run every
/// case in a fresh VM. Each line of `cases` holds one case's `run` options
/// separated by tabs (an empty line runs with no options). For every case,
/// stdout receives `CAPPU-BATCH-CASE <index> <exit> <stdout bytes> <stderr
/// bytes>` and a newline, then the exact stdout and stderr bytes that
/// `cappu run <path> <options>` would produce, in that order.
fn run_batch(raw_args: &[OsString]) -> Result<ExitCode, String> {
    if raw_args.len() != 3 {
        return Err(format!(
            "run-batch needs a program and a cases file\n{USAGE}"
        ));
    }
    let path = require_utf8_arg(&raw_args[1])?;
    let cases_path = require_utf8_arg(&raw_args[2])?;
    let text = fs::read_to_string(cases_path).map_err(|e| format!("{cases_path}: {e}"))?;
    let mut program = None;
    let mut out = std::io::stdout().lock();
    for (index, line) in text.split_terminator('\n').enumerate() {
        let mut args = vec![OsString::from("run"), OsString::from(path)];
        if !line.is_empty() {
            args.extend(line.split('\t').map(OsString::from));
        }
        let result = match parse_options("run", &args) {
            Ok(options) => {
                let program = program.get_or_insert_with(|| batch_program(path));
                batch_case(path, program, options)
            }
            Err(error) => CaseResult {
                exit: 2,
                stdout: Vec::new(),
                stderr: format!("cappu: {error}\n").into_bytes(),
            },
        };
        let header = format!(
            "CAPPU-BATCH-CASE {index} {} {} {}\n",
            result.exit,
            result.stdout.len(),
            result.stderr.len()
        );
        std::io::Write::write_all(&mut out, header.as_bytes())
            .and_then(|()| std::io::Write::write_all(&mut out, &result.stdout))
            .and_then(|()| std::io::Write::write_all(&mut out, &result.stderr))
            .map_err(|e| format!("stdout: {e}"))?;
    }
    std::io::Write::flush(&mut out).map_err(|e| format!("stdout: {e}"))?;
    Ok(ExitCode::SUCCESS)
}

fn main() -> ExitCode {
    match run() {
        Ok(code) => code,
        Err(error) => {
            eprintln!("cappu: {error}");
            ExitCode::from(2)
        }
    }
}
