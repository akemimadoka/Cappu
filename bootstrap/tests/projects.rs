#[path = "common/mutation.rs"]
mod mutation;
use mutation::SourceMutation;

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
        ("api.cappu", "fn hidden()->u32{return 8;} type Secret = {code:u32}; pub fn code()->u32{return hidden();}"),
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
    // Only a private `unsafe extern fn` can mint in a project (L79).
    assert!(rejection(&directory, "E1013")
        .diagnostic
        .message
        .contains("unsafe extern fn"));
    // Ordinary FFI without capability changes is not part of this subset.
    write(&directory, "main.cappu", "extern fn tick(); fn main(){}");
    rejection(&directory, "E0002");
    write(
        &directory,
        "main.cappu",
        "linear concept Live{} class T{priv(Live) value:u32} fn main(){}",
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

const CELLS: &str = include_str!("../examples/protected_fields/cell.cappu");

fn cells(main: &str) -> PathBuf {
    project(&[
        (
            "cappu.toml",
            "[modules]\nmain='main.cappu'\ncell='cell.cappu'",
        ),
        ("main.cappu", main),
        ("cell.cappu", CELLS),
    ])
}

#[test]
fn protected_fields_can_be_used_through_checked_cross_module_functions() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("examples/protected_fields");
    let manifest = root.join("cappu.toml");
    let manifest = manifest.to_str().unwrap();
    let vm = cli(&["run", manifest]);
    assert!(vm.status.success(), "{vm:?}");
    assert!(String::from_utf8_lossy(&vm.stdout).contains(r#""value":42"#));
    let target = common::directory("project protected fields")
        .join(format!("app{}", std::env::consts::EXE_SUFFIX));
    let build = cli(&["build", manifest, "-o", target.to_str().unwrap()]);
    assert!(build.status.success(), "{build:?}");
    let native = Command::new(&target).env("PATH", "").output().unwrap();
    assert!(native.status.success(), "{native:?}");
    assert_eq!(
        String::from_utf8_lossy(&vm.stdout).trim(),
        String::from_utf8_lossy(&native.stdout).trim(),
    );
}

#[test]
fn external_field_reads_writes_borrows_and_construction_respect_visibility() {
    let root = cells("fn main(){}");
    for (body, reason) in [
        ("return cell::make::<u32>(9).payload;", "private"),
        ("let v=cell::make::<u32>(9); return v.internal;", "private"),
        (
            "let v=cell::make::<u32>(9); let p=&v.payload; return *p;",
            "private",
        ),
        (
            "let mut v=cell::make::<u32>(9); v.payload=7; return 0;",
            "private",
        ),
        (
            "let mut v=cell::make::<u32>(9); let p=&mut v.payload; *p=7; return 0;",
            "private",
        ),
        (
            "let mut v=cell::make::<u32>(9); v.status=77; return v.status;",
            "read-only",
        ),
        (
            "let mut v=cell::make::<u32>(9); let p=&mut v.status; return *p;",
            "read-only",
        ),
        (
            "let mut v=cell::make::<u32>(9); return replace(&mut v.status, 7);",
            "read-only",
        ),
        (
            "let _=cell::Cell::<u32>{payload:2,status:3,internal:4}; return 0;",
            "private",
        ),
        (
            "if false { cell::make::<u32>(9).payload; } return 0;",
            "private",
        ),
        (
            "let mut v=cell::make::<u32>(9); if false { v.status=5; } return 0;",
            "read-only",
        ),
    ] {
        write(
            &root,
            "main.cappu",
            &format!("import root::cell as cell;\nfn main()->u32{{ {body} }}"),
        );
        let error = rejection(&root, "E1012");
        assert!(error.path.ends_with("main.cappu"), "{error:?}");
        assert!(error.diagnostic.message.contains(reason), "{error:?}");
    }
    write(
        &root,
        "main.cappu",
        "import root::cell as cell; fn main()->u32{return cell::make::<u32>(9).status;}",
    );
    let program = compile_project(&root.join("cappu.toml")).unwrap();
    assert_eq!(
        program
            .program
            .run("main", Config::default())
            .unwrap()
            .value,
        Value::Integer(11, IntTy::U32),
    );
}

#[test]
fn a_promoted_field_does_not_skip_its_protected_parent() {
    let root = project(&[
        (
            "cappu.toml",
            "[modules]\nmain='main.cappu'\nlib='lib.cappu'",
        ),
        (
            "lib.cappu",
            r"
            type Inner = { value: u32 };
            pub class Container { priv ..Inner }
            pub fn create() -> Container { return Container { Inner: Inner { value: 8 } }; }
        ",
        ),
        (
            "main.cappu",
            r"
            import root::lib as library;
            fn main()->u32 { let object=library::create(); return object.value; }
        ",
        ),
    ]);
    let error = rejection(&root, "E1012");
    assert!(error.diagnostic.message.contains("field 'Inner'"));
    write(
        &root,
        "main.cappu",
        r"
        import root::lib as library;
        fn main()->u32 { let object=library::create(); return object.Inner.value; }
    ",
    );
    rejection(&root, "E1012");
    write(
        &root,
        "cappu.toml",
        "[modules]\nmain='main.cappu'\nlib='lib.cappu'\n'lib::child'='child.cappu'",
    );
    write(&root, "main.cappu", "fn main() {}");
    write(
        &root,
        "child.cappu",
        r"
        import root::lib as parent;
        fn read(object: &parent::Container)->u32 { return object.value; }
    ",
    );
    assert!(rejection(&root, "E1012").path.ends_with("child.cappu"));
}

#[test]
fn a_client_cannot_switch_a_union_inside_protected_storage() {
    let root = project(&[
        (
            "cappu.toml",
            "[modules]\nmain='main.cappu'\nlib='lib.cappu'",
        ),
        (
            "lib.cappu",
            r"
            type Payload = union { number: u32, flag: bool };
            pub class Box { priv value: Payload }
            pub fn make() -> Box {
                let mut b=Box { value: Payload { flag: true } };
                b.value.number=42;
                return b;
            }
        ",
        ),
        (
            "main.cappu",
            "import root::lib as lib; fn main() { let _=lib::make(); }",
        ),
    ]);
    compile_project(&root.join("cappu.toml")).unwrap();
    write(
        &root,
        "main.cappu",
        r"
        import root::lib as lib;
        fn main() { let mut b=lib::make(); b.value.flag=false; }
    ",
    );
    let error = rejection(&root, "E1012");
    assert!(error.diagnostic.message.contains("field 'value'"));
    let output = root.join(format!("app{}", std::env::consts::EXE_SUFFIX));
    let manifest = root.join("cappu.toml");
    let rejected = cli(&[
        "build",
        manifest.to_str().unwrap(),
        "-o",
        output.to_str().unwrap(),
    ]);
    assert!(!rejected.status.success(), "{rejected:?}");
    assert!(String::from_utf8_lossy(&rejected.stderr).contains("E1012"));
    assert!(!output.exists());
    assert!(!output.with_extension("c").exists());
}

#[test]
fn a_readonly_affine_field_can_be_shared_but_cannot_be_moved_or_mutated() {
    let root = project(&[
        ("cappu.toml", "[modules]\nmain='main.cappu'\nlib='lib.cappu'"),
        ("lib.cappu", r"
            pub class Affine { pub count: u32 }
            pub class Holder { pub read item: Affine }
            pub fn make() -> Holder { return Holder { item: Affine { count: 9 } }; }
        "),
        ("main.cappu", "import root::lib as lib; fn main()->u32 { let v=lib::make(); let p=&v.item; return p.count; }"),
    ]);
    let program = compile_project(&root.join("cappu.toml")).unwrap();
    assert_eq!(
        program
            .program
            .run("main", Config::default())
            .unwrap()
            .value,
        Value::Integer(9, IntTy::U32)
    );
    for body in [
        "let v=lib::make(); let item=v.item; return item.count;",
        "return lib::make().item.count;",
        "let mut v=lib::make(); v.item.count=7; return v.item.count;",
        "let mut v=lib::make(); let p=&mut v.item.count; return *p;",
        "let _=lib::Holder{item:lib::Affine{count:9}}; return 0;",
    ] {
        write(
            &root,
            "main.cappu",
            &format!("import root::lib as lib;\nfn main()->u32{{ {body} }}"),
        );
        let error = rejection(&root, "E1012");
        assert!(error.diagnostic.message.contains("read-only"));
    }
}

#[test]
fn protected_fields_cannot_be_named_in_foreign_summaries_or_exported_as_mutable_references() {
    let root = cells(
        r"
        import root::cell as cell;
        fn fake(p:&cell::Cell<u32>)->&u32 ensures borrows{ return <- p.payload; }
        { return cell::view(p); }
        fn main(){}
    ",
    );
    assert!(rejection(&root, "E1012").path.ends_with("main.cappu"));
    write(&root, "main.cappu", "fn main(){}");
    for field in ["payload", "status"] {
        let decl = format!(
            r"
            pub fn leak(p:&mut Cell<u32>)->&mut u32
                ensures borrows {{ return <- p.{field}; }}
            {{ return &mut p.{field}; }}
        "
        );
        write(&root, "cell.cappu", &format!("{CELLS}\n{decl}"));
        let error = rejection(&root, "E1012");
        assert!(error.path.ends_with("cell.cappu"));
        assert!(error.diagnostic.message.contains("public mutable borrow"));
    }
    write(
        &root,
        "cell.cappu",
        r"
        pub class Public { pub value: u32 }
        pub fn get(p:&mut Public)->&mut u32
            ensures borrows { return <- p.value; }
        { return &mut p.value; }
    ",
    );
    write(
        &root,
        "main.cappu",
        r"
        import root::cell as cell;
        fn main()->u32 {
            let mut v=cell::Public{value:1};
            let p=cell::get(&mut v);
            *p=7;
            return v.value;
        }
    ",
    );
    let program = compile_project(&root.join("cappu.toml")).unwrap();
    assert_eq!(
        program
            .program
            .run("main", Config::default())
            .unwrap()
            .value,
        Value::Integer(7, IntTy::U32)
    );
    write(
        &root,
        "cell.cappu",
        r"
        pub linear concept Live {}
        pub class Ticket {}
        pub class Packet { priv payload: Ticket +Live }
        pub fn take(value:Packet)->Ticket +Live
            ensures ownership { return <- value.payload; }
        { return value.payload; }
    ",
    );
    write(
        &root,
        "main.cappu",
        r"
        import root::cell as cell;
        fn forward(value:cell::Packet)->cell::Ticket +cell::Live
            ensures ownership { return <- value.payload; }
        { return cell::take(value); }
        fn main(){}
    ",
    );
    assert!(rejection(&root, "E1012").path.ends_with("main.cappu"));
    write(
        &root,
        "main.cappu",
        r"
        import root::cell as cell;
        fn forward(value:cell::Packet)->cell::Ticket +cell::Live { return cell::take(value); }
        fn main(){}
    ",
    );
    compile_project(&root.join("cappu.toml")).unwrap();
}

#[test]
fn json_entrypoints_do_not_publish_private_storage() {
    let root = cells(
        r"
        import root::cell as cell;
        type Wrapper = {field:cell::Cell<u32>};
        fn main()->Option<Wrapper> {return Some(Wrapper{field:cell::make::<u32>(7)});}
    ",
    );
    let project = compile_project(&root.join("cappu.toml")).unwrap();
    let vm = project.program.run("main", Config::default()).unwrap_err();
    let native = project
        .program
        .emit_c11("main", &Default::default(), "cappu.toml")
        .unwrap_err();
    assert_eq!(vm.code, "E4001");
    assert_eq!(vm.message, native.message);
    assert!(vm.message.contains("private field"));
}
const TAGGED_RESULT: &str = include_str!("../examples/tagged_result/result.cappu");

fn tagged_project(extra: &str) -> PathBuf {
    project(&[
        (
            "cappu.toml",
            "[modules]\nmain='main.cappu'\nresult='result.cappu'",
        ),
        ("main.cappu", "fn main() {}"),
        ("result.cappu", &format!("{TAGGED_RESULT}\n{extra}")),
    ])
}

#[test]
fn a_checked_tagged_class_runs_independently_with_affine_and_copy_payloads() {
    let project = Path::new(env!("CARGO_MANIFEST_DIR")).join("examples/tagged_result/cappu.toml");
    let project = project.to_str().unwrap();
    let run = cli(&["run", project]);
    assert!(run.status.success(), "{run:?}");
    let dir = common::directory("native tagged result");
    let exe = dir.join(format!("result{}", std::env::consts::EXE_SUFFIX));
    let built = cli(&["build", project, "-o", exe.to_str().unwrap()]);
    assert!(built.status.success(), "{built:?}");
    let native = Command::new(&exe)
        .current_dir(dir)
        .env("PATH", "")
        .output()
        .unwrap();
    assert!(native.status.success(), "{native:?}");
    assert_eq!(
        String::from_utf8_lossy(&native.stdout).trim(),
        String::from_utf8_lossy(&run.stdout).trim()
    );
    assert!(String::from_utf8_lossy(&run.stdout).contains(r#""value":42"#));
}

#[test]
fn a_finite_tag_invariant_is_checked_at_definition_and_construction() {
    let root = tagged_project("");
    for (before, after) in [
        ("priv tag: u8", "pub tag: u8"),
        ("self.tag == 1", "self.tag == 0"),
        ("self.tag == 1", "self.tag == 256"),
        ("self.tag == 1", "self.tag == 1u32"),
        ("active(self.payload.err)", "active(self.payload.ok)"),
        ("active(self.payload.err)", "active(self.payload.missing)"),
        ("|| (self.tag == 1 && active(self.payload.err))", ""),
    ] {
        write(
            &root,
            "result.cappu",
            &TAGGED_RESULT.replace_source(before, after),
        );
        assert!(rejection(&root, "E2015").path.ends_with("result.cappu"));
    }
    for extra in [
        "fn bad()->Result<u32,u32> { return Result::<u32,u32>{tag:0,payload:Payload::<u32,u32>{err:7}}; }",
        "fn bad()->Result<u32,u32> { return Result::<u32,u32>{tag:7,payload:Payload::<u32,u32>{ok:7}}; }",
        "fn bad(p:Payload<u32,u32>)->Result<u32,u32> { return Result::<u32,u32>{tag:0,payload:p}; }",
    ] {
        write(&root, "result.cappu", &format!("{TAGGED_RESULT}\n{extra}"));
        rejection(&root, "E3014");
    }
    write(&root, "result.cappu", TAGGED_RESULT);
    write(
        &root,
        "main.cappu",
        r"
        import root::result as r;
        fn main()->u32 { let s=r::ok::<u32,u32>(1); return s.tag; }
    ",
    );
    assert!(rejection(&root, "E1012").path.ends_with("main.cappu"));
}

#[test]
fn tag_proofs_are_for_one_current_storage_location() {
    let root = tagged_project("");
    for extra in [
        "fn bad(p:&Result<u32,u32>)->u32 { return p.payload.ok; }",
        "fn bad(p:&Result<u32,u32>)->u32 { if p.tag==0 { return p.payload.err; } return 0; }",
        "fn bad(p:&Result<u32,u32>,q:&Result<u32,u32>)->u32 { if p.tag==0 { return q.payload.ok; } return 0; }",
        "fn bad(p:&mut Result<u32,u32>)->u32 { let old=p.tag; set_error(p,7); if old==0 { return p.payload.ok; } return 0; }",
        "fn bad(p:&mut Result<u32,u32>)->u32 { if p.tag==0 { set_error(p,7); return p.payload.ok; } return 0; }",
    ] {
        write(&root, "result.cappu", &format!("{TAGGED_RESULT}\n{extra}"));
        rejection(&root, "E3013");
    }
    for extra in [
        "fn bad(p:&mut Result<u32,u32>) { p.tag=1; }",
        "fn bad(p:&mut Result<u32,u32>) { p.payload.err=3; }",
        "fn bad(p:&mut Result<u32,u32>) { let tag=&mut p.tag; *tag=1; }",
        "fn bad(p:&mut Result<u32,u32>) { if p.tag==0 { let part=&mut p.payload.ok; *part=1; } }",
    ] {
        write(&root, "result.cappu", &format!("{TAGGED_RESULT}\n{extra}"));
        rejection(&root, "E0002");
    }
}

#[test]
fn tag_branches_handle_multiple_cases_and_preserve_the_loop_header() {
    let root = tagged_project(
        r"
        type Case = union { a:u32, b:u32, c:u32 };
        pub class Three {
            priv tag:usize, priv body:Case,
            invariant((self.tag==4 && active(self.body.a))
                || (self.tag==9 && active(self.body.b))
                || (self.tag==10 && active(self.body.c)))
        }
        pub fn middle() -> Three { return Three{tag:9, body:Case{b:7}}; }
        pub fn read_loop(p:&Three) -> u32 {
            let mut offset=0u32;
            let mut last=0u32;
            while offset<3 {
                if p.tag==4 { last=p.body.a; } else {
                    if p.tag==9 { last=p.body.b; } else { last=p.body.c; }
                }
                offset=offset+1;
            }
            return last;
        }
    ",
    );
    write(
        &root,
        "main.cappu",
        r"
        import root::result as r;
        fn main()->u32 {let item=r::middle(); return r::read_loop(&item);}
    ",
    );
    let program = compile_project(&root.join("cappu.toml")).unwrap();
    assert_eq!(
        program
            .program
            .run("main", Config::default())
            .unwrap()
            .value,
        Value::Integer(7, IntTy::U32)
    );
}

#[test]
fn compound_tag_conditions_refine_both_results_as_in_f0() {
    let three = r"
        type Case = union { a:u32, b:u32, c:u32 };
        pub class Three {
            priv tag:usize, priv body:Case,
            invariant((self.tag==4 && active(self.body.a))
                || (self.tag==9 && active(self.body.b))
                || (self.tag==10 && active(self.body.c)))
        }
        pub fn make(k:u32) -> Three {
            if k==0 { return Three{tag:4, body:Case{a:1}}; }
            if k==1 { return Three{tag:9, body:Case{b:20}}; }
            return Three{tag:10, body:Case{c:300}};
        }
        fn check(p:&Three) -> bool { return true; }
    ";
    let root = tagged_project(&format!(
        r"{three}
        pub fn sum(p:&Three, flag:bool) -> u32 {{
            let mut total=0u32;
            if !(p.tag!=4) {{ total=total+p.body.a; }}
            if 4==p.tag && flag {{ total=total+p.body.a; }}
            if p.tag==4 || p.tag==9 {{}} else {{ total=total+p.body.c; }}
            if !(p.tag==4 || p.tag==10) {{ total=total+p.body.b; }}
            if p.tag!=4 && (p.tag!=10 && flag) {{ total=total+p.body.b; }}
            if (p.tag==4 || p.tag==9) && !flag {{
                if p.tag==9 {{ total=total+p.body.b; }} else {{ total=total+p.body.a; }}
            }}
            let mut i=0u32;
            while p.tag==9 && i<2 {{ total=total+p.body.b; i=i+1; }}
            return total;
        }}
        pub fn constants(p:&Three) -> u32 {{
            let mut t=0u32;
            if false || p.tag==4 {{ t=t+p.body.a; }}
            if p.tag==4 || false {{ t=t+p.body.a; }}
            if p.tag!=4 && true {{}} else {{ t=t+p.body.a; }}
            if true && p.tag==4 {{ t=t+p.body.a; }}
            if p.tag==4 && false {{ return p.body.b; }}
            if p.tag==4 && p.tag==9 {{ return p.body.c; }}
            if p.tag==4 {{ if p.tag==9 {{ return p.body.c; }} }}
            while !(p.tag==10 || false) {{ return t; }}
            return t+p.body.c;
        }}
        pub fn exit(p:&Three) -> u32 {{
            while p.tag!=10 && p.tag!=9 {{ return 0; }}
            if p.tag==9 {{ return p.body.b; }}
            return p.body.c;
        }}
    "
    ));
    write(
        &root,
        "main.cappu",
        r"
        import root::result as r;
        fn main()->u32 {
            let a=r::make(0); let b=r::make(1); let c=r::make(2);
            return r::sum(&a,true)+r::sum(&b,true)+r::sum(&c,false)+r::sum(&b,false)
                +r::exit(&b)+r::exit(&c)+r::constants(&a)+r::constants(&c);
        }
    ",
    );
    let program = compile_project(&root.join("cappu.toml")).unwrap();
    // a: 1+1=2; b,true: 20+20+40=80; c,false: 300; b,false: 20+20+40=80;
    // exits: 20+300; constants: 4 for a, 300 for c. A constant operand
    // removes the path it rules out before the join, as in F0.
    assert_eq!(
        program
            .program
            .run("main", Config::default())
            .unwrap()
            .value,
        Value::Integer(1086, IntTy::U32)
    );
    write(&root, "main.cappu", "fn main() {}");
    for body in [
        // A joined true result keeps every member either side admits.
        "if p.tag==4 || flag { return p.body.a; }",
        "if p.tag==4 || (flag && true) { return p.body.a; }",
        // Excluding only some members is narrowing, not unreachability.
        "if p.tag==4 && p.tag!=9 {} else { return p.body.a; }",
        "if p.tag!=4 && (flag || false) {} else { return p.body.a; }",
        "if (p.tag==4 || p.tag==9) && flag { return p.body.a; }",
        // The false result of a conjunction is not the negation of each side.
        "if p.tag!=4 && flag {} else { return p.body.a; }",
        "if !(p.tag==4) { return p.body.a; }",
        // Only equality and inequality with a literal are tag tests.
        "if p.tag<5 { return p.body.a; }",
        // Stage 0 refines after the whole condition is evaluated, so an
        // operand that calls a function disables compound refinement.
        "if p.tag==4 && check(p) { return p.body.a; }",
        "while p.tag!=4 { return 0; } return p.body.b;",
    ] {
        write(
            &root,
            "result.cappu",
            &format!(
                "{TAGGED_RESULT}\n{three}\nfn bad(p:&Three, flag:bool)->u32 {{ {body} return 0; }}"
            ),
        );
        rejection(&root, "E3013");
    }
}

fn traced_project(manifest: &Path) -> (Output, Output) {
    let manifest = manifest.to_str().unwrap();
    let vm = cli(&["run", manifest, "--trace-heap", "yes"]);
    let dir = common::directory("native tagged cleanup");
    let exe = dir.join(format!("cleanup{}", std::env::consts::EXE_SUFFIX));
    let built = cli(&["build", manifest, "-o", exe.to_str().unwrap()]);
    assert!(built.status.success(), "{built:?}");
    let native = Command::new(exe)
        .current_dir(dir)
        .env("PATH", "")
        .args(["--trace-heap", "yes"])
        .output()
        .unwrap();
    assert_eq!(vm.status.code(), native.status.code(), "{vm:?} {native:?}");
    assert_eq!(
        String::from_utf8_lossy(&vm.stdout).trim(),
        String::from_utf8_lossy(&native.stdout).trim()
    );
    (vm, native)
}

fn heap_trace(output: &Output) -> Vec<String> {
    String::from_utf8_lossy(&output.stderr)
        .lines()
        .filter(|line| line.starts_with("heap["))
        .map(str::to_owned)
        .collect()
}

fn expected_heap_trace(layouts: &[(usize, usize)]) -> Vec<String> {
    layouts
        .iter()
        .flat_map(|(size, align)| {
            [
                format!("heap[allocated:{size}:{align}]"),
                "heap[released]".into(),
            ]
        })
        .collect()
}

#[test]
fn standard_variants_construct_and_match_across_a_package_boundary() {
    let manifest =
        Path::new(env!("CARGO_MANIFEST_DIR")).join("examples/stdlib_variants/cappu.toml");
    let manifest = manifest.to_str().unwrap();
    let directory = common::directory("native stdlib variants");
    let binary = directory.join(format!("variants{}", std::env::consts::EXE_SUFFIX));
    let built = cli(&["build", manifest, "-o", binary.to_str().unwrap()]);
    assert!(built.status.success(), "{built:?}");
    for (budget, expected) in [
        ("0", vec!["heap[failed:4:4]".into()]),
        ("1", expected_heap_trace(&[(4, 4)])),
    ] {
        let options = ["--heap-budget", budget, "--trace-heap", "yes"];
        let vm = cli(&[&["run", manifest], options.as_slice()].concat());
        let native = Command::new(&binary)
            .args(options)
            .current_dir(&directory)
            .env("PATH", "")
            .output()
            .unwrap();
        assert!(
            vm.status.success() && native.status.success(),
            "{vm:?} {native:?}"
        );
        let interpreted = String::from_utf8_lossy(&vm.stdout);
        assert_eq!(
            String::from_utf8_lossy(&native.stdout).trim(),
            interpreted.trim()
        );
        assert!(interpreted.contains(r#""value":42"#));
        assert_eq!(heap_trace(&vm), expected);
        assert_eq!(heap_trace(&native), expected);
    }
}

#[test]
fn standard_option_keeps_its_nominal_identity_and_private_storage() {
    let dependency = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../stdlib/cappu.toml")
        .to_string_lossy()
        .replace('\\', "/");
    let root = project(&[(
        "cappu.toml",
        &format!("[modules]\nmain='main.cappu'\n[dependencies]\nstd='{dependency}'"),
    )]);
    for (source, code) in [
        (
            "fn main()->u8 { let value=option::some(42u32); return value.tag; }",
            "E1012",
        ),
        (
            "fn main(){ let value: Option<u32> = option::some(42u32); }",
            "E2001",
        ),
        (
            "fn main(){ let value: option::Option<u32> = Some(42u32); }",
            "E2001",
        ),
        (
            "fn main(){ let _=option::Option::<u32>{ tag:0 }; }",
            "E1012",
        ),
    ] {
        write(
            &root,
            "main.cappu",
            &format!("import std::option as option;\n{source}"),
        );
        rejection(&root, code);
    }
}

#[test]
fn affine_library_variants_can_replace_values_with_different_cases() {
    let dependency = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../stdlib/cappu.toml")
        .to_string_lossy()
        .replace('\\', "/");
    let root = project(&[
        (
            "cappu.toml",
            &format!("[modules]\nmain='main.cappu'\n[dependencies]\nstd='{dependency}'"),
        ),
        (
            "main.cappu",
            r"
            import std::option as option;
            import std::result as result;
            fn main()->i32 {
                let mut value=option::some(1);
                value=option::none::<i32>();
                value=option::some(40);
                let mut other=result::ok::<i32,u8>(0);
                other=result::err::<i32,u8>(3);
                other=result::ok::<i32,u8>(2);
                match value {
                    Some(x)=>{
                        match other { Ok(y)=>{return x+y;}, Err(_)=>{return 0;}, };
                    },
                    None=>{return 0;},
                };
            }
            ",
        ),
    ]);
    let (vm, native) = traced_project(&root.join("cappu.toml"));
    assert!(
        vm.status.success() && native.status.success(),
        "{vm:?} {native:?}"
    );
    assert!(String::from_utf8_lossy(&vm.stdout).contains(r#""value":42"#));
}

#[test]
fn library_option_cases_join_across_branches_and_loop_backedges() {
    let dependency = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../stdlib/cappu.toml")
        .to_string_lossy()
        .replace('\\', "/");
    let root = project(&[
        (
            "cappu.toml",
            &format!("[modules]\nmain='main.cappu'\n[dependencies]\nstd='{dependency}'"),
        ),
        (
            "main.cappu",
            r"
            import std::option as option;
            fn count(flag:bool,n:i32)->i32 {
                let mut value=option::none::<Vec<u8>>();
                if flag {value=option::some(vec_new::<u8>());}
                let mut i=0;
                while i<n {
                    let mut items=vec_new::<u8>();
                    let _=vec_try_push(&mut items,i as u8);
                    value=option::some(items);
                    i=i+1;
                }
                match value {
                    Some(items)=>{return vec_len(&items) as i32;},
                    None=>{return 7;},
                };
            }
            fn main()->i32 {
                return count(false,0)+count(true,0)+count(false,3)+count(true,3);
            }
            ",
        ),
    ]);
    let (vm, native) = traced_project(&root.join("cappu.toml"));
    assert!(
        vm.status.success() && native.status.success(),
        "{vm:?} {native:?}"
    );
    assert!(String::from_utf8_lossy(&vm.stdout).contains(r#""value":9"#));
    assert_eq!(heap_trace(&vm), heap_trace(&native));
}

#[test]
fn cleanup_uses_the_old_tag_after_replace_and_the_new_tag_at_scope_exit() {
    let manifest = Path::new(env!("CARGO_MANIFEST_DIR")).join("examples/tagged_cleanup/cappu.toml");
    let (vm, native) = traced_project(&manifest);
    assert!(vm.status.success(), "{vm:?}");
    assert!(String::from_utf8_lossy(&vm.stdout).contains(r#""value":42"#));
    let expected =
        expected_heap_trace(&[(4, 4), (size_of::<usize>(), align_of::<usize>()), (1, 1)]);
    assert_eq!(heap_trace(&vm), expected);
    assert_eq!(heap_trace(&native), expected);
}

#[test]
fn taking_the_selected_heap_owner_transfers_cleanup_on_both_branches() {
    let root = tagged_project("");
    write(
        &root,
        "main.cappu",
        r"
        import root::result as r;
        fn take(as_ok:bool,n:u32)->u32 {
            match heap_reserve::<u32>() {
                Some(slot) => {
                    let owner=heap_init(slot,n);
                    if as_ok {
                        return owned_into_inner(r::value(r::ok::<Owned<u32>,Owned<u32>>(owner)));
                    }
                    return owned_into_inner(r::value(r::err::<Owned<u32>,Owned<u32>>(owner)));
                },
                None => { return 0; },
            };
        }
        fn main()->u32 { return take(true,20)+take(false,22); }
    ",
    );
    let (vm, native) = traced_project(&root.join("cappu.toml"));
    assert!(vm.status.success(), "{vm:?}");
    assert!(String::from_utf8_lossy(&vm.stdout).contains(r#""value":42"#));
    let expected = expected_heap_trace(&[(4, 4), (4, 4)]);
    assert_eq!(heap_trace(&vm), expected);
    assert_eq!(heap_trace(&native), expected);
}

const TAGGED_DESTRUCTORS: &str = r"
    class First { drop(&mut self) { let _=heap_reserve::<u8>(); } }
    class Second { drop(&mut self) { let _=heap_reserve::<u32>(); } }
    class Bomb {
        drop(&mut self) { let _=heap_reserve::<u8>(); let zero:i32=0; let _=1/zero; }
    }
    type Pair = { first:First, second:Second };
    type Payload = union { pair:Pair, bomb:Bomb };
    class Choice {
        priv code:i32, priv payload:Payload,
        invariant((self.code == -2147483648 && active(self.payload.pair))
            || (self.code == 91 && active(self.payload.bomb)))
    }
";

#[test]
fn partial_move_clears_only_the_selected_cleanup_path() {
    let source = format!(
        "{TAGGED_DESTRUCTORS}\n{}",
        r"
        type Wrapped = union { choice:Choice, bomb:Bomb };
        class Envelope {
            priv label:u8, priv body:Wrapped,
            invariant((self.label==4 && active(self.body.choice))
                || (self.label==5 && active(self.body.bomb)))
        }
        fn pick(value:Envelope) {
            if value.label == 4 {
                if value.body.choice.code == -2147483648 {
                    let _=value.body.choice.payload.pair.first;
                    let _=heap_reserve::<usize>();
                }
            }
        }
        fn main() {
            let choice=Choice{code:-2147483648,payload:Payload{pair:Pair{first:First{},second:Second{}}}};
            pick(Envelope{label:4,body:Wrapped{choice:choice}});
            let _=Choice{code:-2147483648,payload:Payload{pair:Pair{first:First{},second:Second{}}}}.code;
        }
    "
    );
    let root = project(&[
        ("cappu.toml", "[modules]\nmain='main.cappu'"),
        ("main.cappu", &source),
    ]);
    let (vm, native) = traced_project(&root.join("cappu.toml"));
    assert!(vm.status.success(), "{vm:?}");
    let expected = expected_heap_trace(&[
        (1, 1),
        (size_of::<usize>(), align_of::<usize>()),
        (4, 4),
        (4, 4),
        (1, 1),
    ]);
    assert_eq!(heap_trace(&vm), expected);
    assert_eq!(heap_trace(&native), expected);
}

#[test]
fn a_trapping_tagged_destructor_stops_cleanup_of_surrounding_owners() {
    let source = format!(
        "{TAGGED_DESTRUCTORS}\n{}",
        r"
        type Outer = { before:Second, choice:Choice };
        fn main()->u32 {
            let _=Some(Outer{before:Second{},choice:Choice{code:91,payload:Payload{bomb:Bomb{}}}});
            return 42;
        }
    "
    );
    let root = project(&[
        ("cappu.toml", "[modules]\nmain='main.cappu'"),
        ("main.cappu", &source),
    ]);
    let (vm, native) = traced_project(&root.join("cappu.toml"));
    assert_eq!(vm.status.code(), Some(3), "{vm:?}");
    assert!(vm.stdout.is_empty(), "{vm:?}");
    let expected = expected_heap_trace(&[(1, 1)]);
    assert_eq!(heap_trace(&vm), expected);
    assert_eq!(heap_trace(&native), expected);
    let diagnostic = |output: Output| {
        String::from_utf8_lossy(&output.stderr)
            .lines()
            .find(|line| line.contains("error[E4010]"))
            .unwrap()
            .to_owned()
    };
    assert_eq!(diagnostic(vm), diagnostic(native));
}

#[test]
fn cleanup_bearing_bare_unions_cannot_escape_their_tagged_payload() {
    let root = tagged_project("");
    for extra in [
        "fn leak(x:Payload<Owned<u32>,u32>) {}",
        "fn leak(x:u32)->Payload<Owned<u32>,u32> {return Payload::<Owned<u32>,u32>{err:x};}",
        "fn leak() {let _=heap_reserve::<Payload<Owned<u32>,u32>>();}",
        "fn leak() {let _=Payload::<Owned<u32>,u32>{err:42};}",
        "fn leak(x:Result<Owned<u32>,u32>) {let _=x.payload;}",
        "fn leak(x:&Result<Owned<u32>,u32>) {let _=&x.payload;}",
    ] {
        write(&root, "result.cappu", &format!("{TAGGED_RESULT}\n{extra}"));
        let error = rejection(&root, "E0002");
        assert!(
            error.diagnostic.message.contains("checked explicit tag"),
            "{error:?}"
        );
    }
}

#[test]
fn another_module_can_forward_a_linear_input_through_public_tagged_routes() {
    let library = include_str!("../examples/linear_try_own.cappu")
        .split("fn main()")
        .next()
        .unwrap()
        .lines()
        .filter(|line| !line.starts_with("extern "))
        .collect::<Vec<_>>()
        .join("\n")
        .replace_source("fn try_own", "pub fn try_own")
        .replace_source("fn into_inner", "pub fn into_inner");
    let root = project(&[
        (
            "cappu.toml",
            "[modules]\nmain='main.cappu'\nallocation='allocation.cappu'",
        ),
        ("allocation.cappu", &library),
        (
            "main.cappu",
            r"
            import root::allocation as a;
            fn relay<T>(original:T)->T {
                return a::into_inner(a::try_own(original));
            }
            fn main() {}
        ",
        ),
    ]);
    compile_project(&root.join("cappu.toml")).unwrap();
}

const PUBLIC_CASES: &str = r"
    type Payload = union { left:u32, right:u32, empty:void };
    class Choice {
        priv tag:usize, priv payload:Payload,
        invariant((self.tag==1 && active(self.payload.left))
            || (self.tag==3 && active(self.payload.right))
            || (self.tag==6 && active(self.payload.empty)))
        pub match { First: left, Second: right, Empty: empty }
    }
    fn choose(n:usize)->Choice {
        if n==1 {return Choice{tag:1,payload:Payload{left:40}};}
        if n==3 {return Choice{tag:3,payload:Payload{right:2}};}
        return Choice{tag:6,payload:Payload{empty:()}};
    }
";

#[test]
fn match_tables_define_names_and_require_exhaustive_owned_arms() {
    let root = project(&[
        ("cappu.toml", "[modules]\nmain='main.cappu'"),
        ("main.cappu", ""),
    ]);
    for (body, code) in [
        (
            "match choose(1) { First(x)=>{return x;}, Second(x)=>{return x;} };",
            "E2004",
        ),
        (
            "match choose(1) { left(x)=>{return x;}, _=>{return 0;} };",
            "E2004",
        ),
        (
            "match choose(1) { First=>{return 0;}, _=>{return 0;} };",
            "E2004",
        ),
        (
            "match choose(1) { _=>{return 0;}, Second(x)=>{return true;} };",
            "E2001",
        ),
        (
            "let c=choose(1); let r=&c; match r { _=>{return 0;} };",
            "E0002",
        ),
    ] {
        write(
            &root,
            "main.cappu",
            &format!("{PUBLIC_CASES}\nfn main()->u32{{{body}}}"),
        );
        rejection(&root, code);
    }
    for (from, to) in [
        ("Second: right", "First: right"),
        ("Second: right", "Second: left"),
        ("Second: right", "Second: missing"),
        (", Empty: empty", ""),
    ] {
        write(
            &root,
            "main.cappu",
            &format!("{}\nfn main(){{}}", PUBLIC_CASES.replace_source(from, to)),
        );
        rejection(&root, "E2015");
    }
    let aliases = PUBLIC_CASES
        .replace_source("First: left", "Some: left")
        .replace_source("Empty: empty", "None: empty");
    for pattern in ["Option.Some(x)", "Option.None"] {
        write(
            &root,
            "main.cappu",
            &format!(
                "{aliases}\nfn main()->u32{{match choose(1){{{pattern}=>{{return 1;}},_=>{{return 0;}}}};}}"
            ),
        );
        rejection(&root, "E2004");
    }
    write(
        &root,
        "main.cappu",
        &format!(
            "{aliases}\n{}",
            r"
            fn read(c:Choice)->u32 {
                match c {Some(x)=>{return x;},Second(x)=>{return x;},None=>{return 0;}};
            }
            fn builtin(c:Option<u32>)->u32 {
                match c {Option.Some(x)=>{return x;},Option.None=>{return 0;}};
            }
            fn main()->u32 {return read(choose(1))+read(choose(6))+builtin(Some(2))+builtin(None);}
            ",
        ),
    );
    let (vm, _) = traced_project(&root.join("cappu.toml"));
    assert!(vm.status.success(), "{vm:?}");
    assert!(String::from_utf8_lossy(&vm.stdout).contains(r#""value":42"#));
    let private =
        PUBLIC_CASES.replace_source("pub match { First: left, Second: right, Empty: empty }", "");
    write(
        &root,
        "main.cappu",
        &format!("{private}\nfn main()->u32{{match choose(1) {{_=>{{return 0;}}}};}}"),
    );
    assert!(rejection(&root, "E0002")
        .diagnostic
        .message
        .contains("no public match table"));
    write(
        &root,
        "main.cappu",
        "class Plain { value:u32, pub match { Case:value } } fn main() {}",
    );
    rejection(&root, "E2015");
}

#[test]
fn every_normal_return_must_establish_the_public_case() {
    let root = project(&[("cappu.toml", "[modules]\nmain='main.cappu'")]);
    for (signature, body, code) in [
        (
            "fn unknown()->Choice ensures case Missing",
            "return choose(6);",
            "E2016",
        ),
        (
            "fn no_match_table()->u32 ensures case Empty",
            "return 0;",
            "E2016",
        ),
        (
            "fn unknown_case(n:usize)->Choice ensures case Empty",
            "return choose(n);",
            "E3016",
        ),
        (
            "fn one_wrong_exit(flag:bool)->Choice ensures case Empty",
            "if flag{return Choice{tag:6,payload:Payload{empty:()}};} return Choice{tag:1,payload:Payload{left:4}};",
            "E3016",
        ),
        (
            "fn duplicate()->Choice ensures case Empty ensures case First",
            "return choose(6);",
            "E2016",
        ),
    ] {
        write(
            &root,
            "main.cappu",
            &format!("{PUBLIC_CASES}\n{signature}{{{body}}}\nfn main(){{}}"),
        );
        rejection(&root, code);
    }
    write(
        &root,
        "main.cappu",
        &format!(
            "{PUBLIC_CASES}\n{}",
            r"
            fn confirmed()->Choice ensures case Empty {
                if false {return Choice{tag:1,payload:Payload{left:5}};}
                return Choice{tag:6,payload:Payload{empty:()}};
            }
            fn main()->u32 { match confirmed(){Empty=>{return 42;}}; }
            ",
        ),
    );
    let (vm, _) = traced_project(&root.join("cappu.toml"));
    assert!(vm.status.success(), "{vm:?}");
    assert!(String::from_utf8_lossy(&vm.stdout).contains(r#""value":42"#));
}

#[test]
fn same_type_cases_select_by_name_and_wildcard_covers_remaining_cases() {
    let source = format!(
        "{PUBLIC_CASES}\n{}",
        r"
        fn read(choice:Choice)->u32 {
            match choice {
                First(n)=>{return n;},
                Second(n)=>{return n;},
                _=>{return 0;},
            };
        }
        fn known()->u32 {
            let choice=Choice{tag:6,payload:Payload{empty:()}};
            match choice { Empty=>{return 0;} };
        }
        fn main()->u32 { return read(choose(1))+read(choose(3))+read(choose(6))+known(); }
    "
    );
    let root = project(&[
        ("cappu.toml", "[modules]\nmain='main.cappu'"),
        ("main.cappu", &source),
    ]);
    let (vm, _) = traced_project(&root.join("cappu.toml"));
    assert!(vm.status.success(), "{vm:?}");
    assert!(String::from_utf8_lossy(&vm.stdout).contains(r#""value":42"#));
}

#[test]
fn tagged_match_evaluates_once_and_cleans_the_remainder_before_the_arm() {
    let root = project(&[
        ("cappu.toml", "[modules]\nmain='main.cappu'"),
        (
            "main.cappu",
            r"
            class Side { drop(&mut self) { let _=heap_reserve::<u32>(); } }
            class Note { drop(&mut self) { let _=heap_reserve::<u8>(); } }
            type Payload = union { note:Note, empty:void };
            class Choice {
                side:Side, priv tag:u8, priv payload:Payload,
                invariant((self.tag==4 && active(self.payload.note))
                    || (self.tag==5 && active(self.payload.empty)))
                pub match { Keep:note, Empty:empty }
            }
            fn make(count:&mut u32, include:bool)->Choice {
                *count=*count+1;
                if include {return Choice{side:Side{},tag:4,payload:Payload{note:Note{}}};}
                return Choice{side:Side{},tag:5,payload:Payload{empty:()}};
            }
            fn main()->u32 {
                let mut count=0u32;
                match make(&mut count,true) {
                    Keep(note)=>{
                        let _=heap_reserve::<usize>();
                        return 41+count;
                    },
                    Empty=>{return count;},
                };
            }
        ",
        ),
    ]);
    let (vm, native) = traced_project(&root.join("cappu.toml"));
    assert!(vm.status.success(), "{vm:?}");
    assert!(String::from_utf8_lossy(&vm.stdout).contains(r#""value":42"#));
    let expected =
        expected_heap_trace(&[(4, 4), (size_of::<usize>(), align_of::<usize>()), (1, 1)]);
    assert_eq!(heap_trace(&vm), expected);
    assert_eq!(heap_trace(&native), expected);
}
