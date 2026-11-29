use cappu_bootstrap::{
    compile, emit_coq,
    runtime::{Config, HostOp},
    Category, Diagnostic,
};
use std::{env, fs, process::ExitCode};

const USAGE: &str = "Cappu M0 bootstrap\n\
Usage: cappu check <file.cappu>\n\
       cappu emit-ir <file.cappu>\n\
       cappu emit-coq <file.cappu> [--bind name=issue|consume|unit]\n\
       cappu run <file.cappu> [--entry main] [--bind name=issue|consume|unit] [--choices 01...] [--fuel N]";

fn report(path: &str, source: &str, error: &Diagnostic) -> ExitCode {
    eprintln!(
        "{path}:{}:{}: error[{}]: {}",
        error.span.line, error.span.column, error.code, error.message
    );
    if let Some(line) = source.lines().nth(error.span.line.saturating_sub(1)) {
        eprintln!("  {line}");
        eprintln!("  {}^", " ".repeat(error.span.column.saturating_sub(1)));
    }
    ExitCode::from(match error.category {
        Category::InvalidProgram => 1,
        Category::Unsupported => 2,
        Category::Runtime => 3,
    })
}

fn run() -> Result<ExitCode, String> {
    let args: Vec<_> = env::args().skip(1).collect();
    if args.is_empty() || args == ["--help"] || args == ["-h"] {
        println!("{USAGE}");
        return Ok(ExitCode::SUCCESS);
    }
    if args == ["--version"] {
        println!("cappu M0 0.1.0");
        return Ok(ExitCode::SUCCESS);
    }
    let command = args[0].as_str();
    if !["check", "emit-ir", "emit-coq", "run"].contains(&command) {
        return Err(format!("unknown command '{}'\n{USAGE}", args[0]));
    }
    let path = args.get(1).ok_or_else(|| USAGE.to_owned())?;
    let mut config = Config::default();
    let mut entry = "main".to_owned();
    let mut at = 2;
    while at < args.len() {
        if command != "run" && command != "emit-coq" {
            return Err(format!("unexpected option '{}'", args[at]));
        }
        let option = &args[at];
        let value = args
            .get(at + 1)
            .ok_or_else(|| format!("missing value for '{option}'"))?;
        if command == "emit-coq" && option != "--bind" {
            return Err(format!("emit-coq does not accept '{option}'"));
        }
        match option.as_str() {
            "--entry" => entry = value.clone(),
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
            "--bind" => {
                let (name, op) = value
                    .split_once('=')
                    .ok_or_else(|| "--bind needs name=operation".to_owned())?;
                let op = match op {
                    "issue" => HostOp::Issue,
                    "consume" => HostOp::Consume,
                    "unit" => HostOp::Unit,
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
    let source = fs::read_to_string(path).map_err(|e| format!("{path}: {e}"))?;
    if command == "emit-coq" {
        return match emit_coq(&source, &config.bindings) {
            Ok(coq) => {
                print!("{coq}");
                Ok(ExitCode::SUCCESS)
            }
            Err(error) => Ok(report(path, &source, &error)),
        };
    }
    let program = match compile(&source) {
        Ok(program) => program,
        Err(error) => return Ok(report(path, &source, &error)),
    };
    match command {
        "check" => println!("checked {} functions", program.function_count()),
        "emit-ir" => print!("{}", program.emit_ir()),
        "run" => match program.run(&entry, config) {
            Ok(outcome) => println!("{}", outcome.to_json()),
            Err(error) => return Ok(report(path, &source, &error)),
        },
        _ => unreachable!(),
    }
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
