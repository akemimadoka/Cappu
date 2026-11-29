use cappu_bootstrap::{compile, native::BuildConfig, Category};
use std::{
    fs,
    path::PathBuf,
    process::Command,
    sync::atomic::{AtomicUsize, Ordering},
};

fn directory() -> PathBuf {
    static NEXT: AtomicUsize = AtomicUsize::new(0);
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../build/execution depth")
        .join(format!(
            "{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
    fs::create_dir_all(&path).unwrap();
    fs::canonicalize(path).unwrap()
}

fn combined_source() -> String {
    let mut source = String::new();
    for index in 0..64 {
        let operand = if index == 63 {
            "true".into()
        } else {
            format!("f{}()", index + 1)
        };
        source.push_str(&format!(
            "fn f{index}() -> bool {{ return {}{operand}; }}\n",
            "!".repeat(96)
        ));
    }
    source.push_str("fn main() -> bool { return f0(); }\n");
    source
}

#[test]
fn combined_expression_and_call_depth_runs_on_explicit_frames() {
    let source = combined_source();
    let program = compile(&source).unwrap();
    let dir = directory();
    let input = dir.join("combined.cappu");
    fs::write(&input, &source).unwrap();
    // A future stack-overflow regression must fail a subprocess, not kill cargo's test host.
    let interpreted = Command::new(env!("CARGO_BIN_EXE_cappu"))
        .arg("run")
        .arg(&input)
        .output()
        .unwrap();
    assert!(
        interpreted.status.success(),
        "{}",
        String::from_utf8_lossy(&interpreted.stderr)
    );
    let output = dir.join(format!("native{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native("combined.cappu", &output, &BuildConfig::default())
        .unwrap();
    let native = Command::new(&output).output().unwrap();
    assert!(native.status.success());
    assert_eq!(
        String::from_utf8_lossy(&interpreted.stdout).trim(),
        String::from_utf8_lossy(&native.stdout).trim()
    );
    assert!(String::from_utf8_lossy(&native.stdout).contains(r#""value":true"#));
    let fuel = Command::new(env!("CARGO_BIN_EXE_cappu"))
        .arg("run")
        .arg(&input)
        .args(["--fuel", "100"])
        .output()
        .unwrap();
    assert_eq!(fuel.status.code(), Some(3));
    assert!(String::from_utf8_lossy(&fuel.stderr).contains("E4004"));
    let native_fuel = Command::new(output)
        .args(["--fuel", "100"])
        .output()
        .unwrap();
    assert_eq!(native_fuel.status.code(), Some(3));
    assert!(String::from_utf8_lossy(&native_fuel.stderr).contains("E4004"));
}

#[test]
fn nested_scope_returns_and_caller_argument_temporaries_survive_unwinding() {
    let mut source = "fn pair(a: i32, b: i32) -> i32 { return a * 10 + b; }\n".to_owned();
    for index in 0..32 {
        let expression = if index == 31 {
            "7".into()
        } else {
            format!("f{}()", index + 1)
        };
        source.push_str(&format!(
            "fn f{index}() -> i32 {{ {}return {expression};{} }}\n",
            "{".repeat(64),
            "}".repeat(64)
        ));
    }
    source.push_str("fn main() -> i32 { return pair(3, f0()); }\n");
    let program = compile(&source).unwrap();
    let expected = program.run("main", Default::default()).unwrap();
    assert!(expected.to_json().contains(r#""value":37"#));
    let output = directory().join(format!("scopes{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native("scopes.cappu", &output, &BuildConfig::default())
        .unwrap();
    let native = Command::new(output).output().unwrap();
    assert!(native.status.success());
    assert_eq!(
        String::from_utf8(native.stdout).unwrap().trim(),
        expected.to_json()
    );
}

#[test]
fn call_depth_limit_is_independent_of_declaration_order() {
    let mut boundary = "fn f0() {}\n".to_owned();
    for index in 1..128 {
        boundary.push_str(&format!("fn f{index}() {{ f{}(); }}\n", index - 1));
    }
    boundary.push_str("fn main() { f127(); }\n");
    assert!(
        compile(&boundary).is_ok(),
        "the documented 128-edge boundary remains supported"
    );
    let mut source = "fn f0() {}\n".to_owned();
    for index in 1..150 {
        source.push_str(&format!("fn f{index}() {{ f{}(); }}\n", index - 1));
    }
    source.push_str("fn main() { f149(); }\n");
    assert_eq!(
        compile(&source).unwrap_err().category,
        Category::Unsupported
    );
    let mut definitions: Vec<_> = source.lines().collect();
    definitions.reverse();
    assert_eq!(
        compile(&definitions.join("\n")).unwrap_err().category,
        Category::Unsupported
    );
}
