mod common;

use cappu_bootstrap::{
    project::{compile_project, ProjectError},
    runtime::{Config, Value},
    IntTy,
};
use std::{
    fs,
    path::{Path, PathBuf},
    process::{Command, Output},
};

fn cli(args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_cappu"))
        .args(args)
        .output()
        .unwrap()
}

fn write(root: &Path, name: &str, source: &str) {
    let path = root.join(name);
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    fs::write(path, source).unwrap();
}

fn project(files: &[(&str, &str)]) -> PathBuf {
    let directory = common::directory("closed projects");
    for (name, source) in files {
        write(&directory, name, source);
    }
    directory
}

fn rejection(directory: &Path, code: &str) -> ProjectError {
    let error = compile_project(&directory.join("cappu.toml"))
        .err()
        .expect("rejected project");
    assert_eq!(error.diagnostic.code, code, "{error:?}");
    error
}

#[test]
fn cli_checks_runs_and_builds_the_same_project() {
    let manifest = Path::new(env!("CARGO_MANIFEST_DIR")).join("examples/module_project/cappu.toml");
    let manifest = manifest.to_str().unwrap();
    let check = cli(&["check", manifest]);
    assert!(check.status.success(), "{check:?}");
    assert!(String::from_utf8_lossy(&check.stdout).contains("in 3 modules"));
    let run = cli(&["run", manifest]);
    assert!(run.status.success(), "{run:?}");
    let directory = common::directory("project native");
    let output = directory.join(format!("app{}", std::env::consts::EXE_SUFFIX));
    let build = cli(&["build", manifest, "-o", output.to_str().unwrap()]);
    assert!(build.status.success(), "{build:?}");
    let native = Command::new(&output)
        .current_dir(directory)
        .env("PATH", "")
        .output()
        .unwrap();
    assert!(native.status.success(), "{native:?}");
    assert_eq!(
        String::from_utf8_lossy(&native.stdout).trim(),
        String::from_utf8_lossy(&run.stdout).trim(),
    );
    assert!(String::from_utf8_lossy(&native.stdout).contains(r#""value":42"#));
    for command in ["emit-coq", "emit-coq-calls"] {
        let result = cli(&[command, manifest]);
        assert_eq!(result.status.code(), Some(2), "{result:?}");
        assert!(String::from_utf8_lossy(&result.stderr).contains("E0002"));
    }
    let linked = compile_project(Path::new(manifest)).unwrap();
    assert_eq!(
        linked.program.run("main", Config::default()).unwrap().value,
        Value::Integer(42, IntTy::U32)
    );
    assert_eq!(
        linked
            .program
            .run("$p0::lexer::digit_code", Config::default())
            .unwrap_err()
            .code,
        "E4001",
    );
}

#[test]
fn children_and_siblings_cannot_name_private_exports() {
    let directory = project(&[
        ("cappu.toml", "[modules]\nmain='main.cappu'\nprotocol='api.cappu'\n'protocol::child'='child.cappu'\n"),
        ("main.cappu", "fn main() {}"),
        ("api.cappu", "fn hidden()->u32{return 8;} struct Secret{code:u32} pub fn code()->u32{return hidden();}"),
        ("child.cappu", "import root::protocol as proto;\nfn bad()->u32 {return proto::hidden();}"),
    ]);
    let error = rejection(&directory, "E1012");
    assert!(error.path.ends_with("child.cappu"));
    assert_eq!(error.diagnostic.span.line, 2);
    write(
        &directory,
        "child.cappu",
        "import root::protocol as proto;\nfn bad(t:proto::Secret){}",
    );
    assert!(rejection(&directory, "E1012").path.ends_with("child.cappu"));
    write(
        &directory,
        "child.cappu",
        "import root::protocol as proto;\nfn ok()->u32{return proto::code();}",
    );
    compile_project(&directory.join("cappu.toml")).unwrap();
    write(
        &directory,
        "child.cappu",
        "import root::protocol as proto;\nfn no_unqualified_import()->u32{return code();}",
    );
    rejection(&directory, "E1002");
}

#[test]
fn import_graph_rejects_missing_names_duplicate_aliases_and_cycles() {
    let directory = project(&[
        (
            "cappu.toml",
            "[modules]\nmain='main.cappu'\na='a.cappu'\nb='b.cappu'",
        ),
        (
            "main.cappu",
            "import root::not_here as missing;\nfn main(){}",
        ),
        ("a.cappu", "pub fn f()->i32{return 1;}"),
        ("b.cappu", "pub fn g()->i32{return 2;}"),
    ]);
    assert!(rejection(&directory, "E1011")
        .diagnostic
        .message
        .contains("unknown module"));
    write(
        &directory,
        "main.cappu",
        "import root::a as mod_alias;\nimport root::b as mod_alias;\nfn main(){}",
    );
    assert!(rejection(&directory, "E1011")
        .diagnostic
        .message
        .contains("duplicate import alias"));
    write(&directory, "main.cappu", "fn main(){}");
    write(
        &directory,
        "a.cappu",
        "import root::b as mod_b;\npub fn f()->i32{return 1;}",
    );
    write(
        &directory,
        "b.cappu",
        "import root::a as mod_a;\npub fn g()->i32{return 2;}",
    );
    let error = rejection(&directory, "E1011");
    assert!(error.path.ends_with("a.cappu") || error.path.ends_with("b.cappu"));
    assert_eq!(error.diagnostic.span.line, 1);
    assert!(error.diagnostic.message.contains("cyclic"));
}

#[test]
fn distinct_package_ids_distinguish_same_named_classes_and_capabilities() {
    let directory = project(&[
        ("cappu.toml", "[modules]\nmain='main.cappu'\n[dependencies]\na='east/cappu.toml'\na_alias='east/./cappu.toml'\nb='west/cappu.toml'"),
        ("east/cappu.toml", "[package]\nname='same'\n[modules]\nprotocol='api.cappu'"),
        ("west/cappu.toml", "[package]\nname='same'\n[modules]\nprotocol='api.cappu'"),
        ("east/api.cappu", "pub class Packet{pub n:u32} pub class Ticket{} pub linear concept Live{} pub fn provide()->Packet{return Packet{n:3};}"),
        ("west/api.cappu", "pub class Packet{pub n:u32} pub class Ticket{} pub linear concept Live{} pub fn provide()->Packet{return Packet{n:5};}"),
        ("main.cappu", r"
            import a::protocol as first;
            import b::protocol as second;
            import a_alias::protocol as alias_of_first;

            fn accept(p:first::Packet)->u32{return p.n;}
            fn main()->u32{return accept(alias_of_first::provide())+second::provide().n;}
        "),
    ]);
    let linked = compile_project(&directory.join("cappu.toml")).unwrap();
    assert_eq!(linked.module_count(), 3);
    assert_eq!(
        linked.program.run("main", Config::default()).unwrap().value,
        Value::Integer(8, IntTy::U32)
    );
    write(
        &directory,
        "main.cappu",
        r"
        import a::protocol as first;
        import b::protocol as second;
        fn accept(p:first::Packet){}
        fn main(){accept(second::provide());}
    ",
    );
    rejection(&directory, "E2001");
    write(
        &directory,
        "main.cappu",
        r"
        import a::protocol as first;
        import b::protocol as second;
        fn accept(p:&first::Ticket +second::Live){}
        fn bad(p:&first::Ticket +first::Live){accept(p);}
        fn main(){}
    ",
    );
    rejection(&directory, "E2001");
}

#[test]
fn manifests_deduplicate_hardlinks_and_reject_package_escape() {
    let directory = project(&[
        (
            "pkg/cappu.toml",
            "[modules]\nmain='main.cappu'\nmain='other.cappu'",
        ),
        ("pkg/main.cappu", "fn main(){}"),
        ("outside.cappu", "fn main(){}"),
    ]);
    assert!(rejection(&directory.join("pkg"), "E1010")
        .diagnostic
        .message
        .contains("duplicate"));
    write(
        &directory,
        "pkg/cappu.toml",
        "[modules]\nmain='main.cappu'\nother='./main.cappu'",
    );
    assert!(rejection(&directory.join("pkg"), "E1010")
        .diagnostic
        .message
        .contains("aliases"));
    fs::hard_link(
        directory.join("pkg/main.cappu"),
        directory.join("pkg/alias.cappu"),
    )
    .unwrap();
    write(
        &directory,
        "pkg/cappu.toml",
        "[modules]\nmain='main.cappu'\nother='alias.cappu'",
    );
    assert!(rejection(&directory.join("pkg"), "E1010")
        .diagnostic
        .message
        .contains("aliases"));
    write(
        &directory,
        "pkg/cappu.toml",
        "[modules]\nmain='../outside.cappu'",
    );
    assert!(rejection(&directory.join("pkg"), "E1010")
        .diagnostic
        .message
        .contains("outside"));
}

#[test]
fn compiler_and_runtime_diagnostics_locate_the_defining_file() {
    let directory = project(&[
        (
            "cappu.toml",
            "[modules]\nmain='main.cappu'\nparser='parser.cappu'",
        ),
        (
            "main.cappu",
            "import root::parser as p;\nfn main()->u32{return p::compute(0);}",
        ),
        (
            "parser.cappu",
            "pub fn compute(value:u32)->u32 {\n    return false;\n}",
        ),
    ]);
    let error = rejection(&directory, "E2001");
    assert!(error.path.ends_with("parser.cappu"));
    assert_eq!(error.diagnostic.span.line, 2);
    write(
        &directory,
        "parser.cappu",
        "pub fn compute(value:u32)->u32 {\n    return 1 / value;\n}",
    );
    let manifest = directory.join("cappu.toml");
    let manifest = manifest.to_str().unwrap();
    let vm = cli(&["run", manifest]);
    assert_eq!(vm.status.code(), Some(3), "{vm:?}");
    let binary = directory.join(format!("trap{}", std::env::consts::EXE_SUFFIX));
    assert!(cli(&["build", manifest, "-o", binary.to_str().unwrap()])
        .status
        .success());
    let native = Command::new(binary).output().unwrap();
    assert_eq!(native.status.code(), Some(3), "{native:?}");
    let first_line = |output: Output| {
        String::from_utf8(output.stderr)
            .unwrap()
            .lines()
            .next()
            .unwrap()
            .to_owned()
    };
    let interpreted = first_line(vm);
    let lowered = first_line(native);
    assert!(interpreted.contains("parser.cappu:2:"));
    assert!(interpreted.contains("error[E4010]"));
    assert_eq!(interpreted, lowered);
}

#[test]
fn project_mode_preserves_current_trust_boundary_and_input_files() {
    let directory = project(&[
        ("cappu.toml", "[modules]\nmain='main.cappu'"),
        (
            "main.cappu",
            "linear concept Live{} class Ticket{} extern fn issue()->Ticket +Live; fn main(){}",
        ),
    ]);
    assert!(rejection(&directory, "E0002")
        .diagnostic
        .message
        .contains("trust"));
    write(
        &directory,
        "main.cappu",
        "class T{priv value:u32} fn main(){}",
    );
    rejection(&directory, "E0002");
    write(&directory, "main.cappu", "fn main()->u32{return 5;}");
    let manifest = directory.join("cappu.toml");
    let alias = directory.join("alias.exe");
    fs::hard_link(directory.join("main.cappu"), &alias).unwrap();
    let build = cli(&[
        "build",
        manifest.to_str().unwrap(),
        "-o",
        alias.to_str().unwrap(),
    ]);
    assert_eq!(build.status.code(), Some(4), "{build:?}");
    assert!(String::from_utf8_lossy(&build.stderr).contains("aliases a project input"));
    assert_eq!(
        fs::read_to_string(alias).unwrap(),
        "fn main()->u32{return 5;}"
    );
}
