mod common;
use cappu_bootstrap::{
    compile, emit_call_coq, emit_coq,
    native::BuildConfig,
    runtime::{Config, HostOp, Outcome, Value},
    Category, IntTy,
};
use std::{collections::BTreeMap, path::PathBuf, process::Command};

fn artifact(source: &str, cfg: &Config) -> (cappu_bootstrap::CheckedProgram, PathBuf) {
    let program = compile(source).unwrap();
    let output = common::directory("returned references")
        .join(format!("program{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native(
            "returns.cappu",
            &output,
            &BuildConfig {
                bindings: cfg.bindings.clone(),
                ..BuildConfig::default()
            },
        )
        .unwrap();
    (program, output)
}
fn parity(source: &str, cfg: Config, value: Value) -> Outcome {
    let (program, output) = artifact(source, &cfg);
    let expected = program.run("main", cfg).unwrap();
    assert_eq!(expected.value, value);
    let actual = Command::new(output).output().unwrap();
    assert!(
        actual.status.success(),
        "{}",
        String::from_utf8_lossy(&actual.stderr)
    );
    assert_eq!(
        String::from_utf8(actual.stdout).unwrap().trim(),
        expected.to_json()
    );
    expected
}
fn rejects(source: &str, code: &str) {
    let error = compile(source).unwrap_err();
    assert_eq!(error.category, Category::InvalidProgram, "{error:?}");
    assert_eq!(error.code, code, "{error:?}");
}
fn cfg() -> Config {
    Config {
        bindings: BTreeMap::from([
            ("issue".into(), HostOp::Issue),
            ("release".into(), HostOp::Consume),
        ]),
        ..Config::default()
    }
}
const RESOURCE: &str = "linear concept Live {} class Ticket {}
extern fn issue() -> Ticket +Live; extern fn release(t: Ticket ~Live);";

#[test]
fn shared_return_sources_lock_the_owner_until_the_returned_views_last_use() {
    parity(
        "type Pair = { x: i32, y: i32 };
fn first(p: &Pair) -> &i32 ensures borrows { return <- p.x; } { return &p.x; }
fn main() -> i32 {
    let mut pair = Pair { x: 3, y: 4 };
    let view = first(&pair); let copy = view; let before = *copy;
    pair.x = 8; return before + pair.x;
}",
        Config::default(),
        Value::Integer(11, IntTy::I32),
    );
    rejects("type Pair = { x: i32, y: i32 };
fn first(p: &Pair) -> &i32 ensures borrows { return <- p.x; } { return &p.x; }
fn main() -> i32 { let mut pair = Pair { x: 1, y: 2 }; let view = first(&pair); pair.x = 7; return *view; }",
        "E3006");
}

#[test]
fn exclusive_return_sources_update_original_subobjects_and_resume_the_parent() {
    parity(
        "type Point = { x: usize, y: usize }; type Outer = { tag: usize, ..Point };
fn first(p: &mut Outer) -> &mut usize
ensures borrows { return <- p.Point.x; } { return &mut p.x; }
fn main() -> usize {
    let mut outer = Outer { tag: 1, Point: Point { x: 2, y: 3 } };
    let parent = &mut outer; let view = first(parent); *view = 8;
    parent.Point.y = 9; return outer.x + outer.y;
}",
        Config::default(),
        Value::Integer(17, IntTy::Usize),
    );
    rejects(
        "type Pair = { x: i32, y: i32 };
fn first(p: &mut Pair) -> &mut i32 ensures borrows { return <- p.x; } { return &mut p.x; }
fn main() { let mut p = Pair { x: 1, y: 2 }; let view = first(&mut p); p.y = 8; *view = 9; }",
        "E3006",
    );
}

#[test]
fn return_contracts_are_checked_for_every_exit_and_unused_definition() {
    for source in [
        "fn bad(p: &i32) -> &i32 ensures borrows { return <- p; } { let local = 3; return &local; }",
        "fn bad(p: &i32, q: &i32) -> &i32 ensures borrows { return <- p; } { return q; }",
        "type Pair = { x: i32, y: i32 };
fn bad(p: &Pair) -> &i32 ensures borrows { return <- p.x; } { return &p.y; }",
        "type Pair = { x: i32, y: i32 };
fn bad(p: &Pair, flag: bool) -> &i32 ensures borrows { return <- p.x; } {
if flag { return &p.x; } else { return &p.y; }
}",
        "fn bad(p: &mut i32) -> &mut i32 ensures borrows { return <- p; } {
let mut local = 3; return &mut local;
}",
    ] { rejects(source, "E3010"); }
}

#[test]
fn signature_sources_require_a_valid_borrowed_path_and_reference_result() {
    for source in [
        "fn bad(p: &i32) -> i32 ensures borrows { return <- p; } { return *p; }",
        "fn bad(p: &i32) -> &i32 ensures borrows { return <- missing; } { return p; }",
        "fn bad(p: i32) -> &i32 ensures borrows { return <- p; } { return &p; }",
        "fn bad(p: &i32) -> &mut i32 ensures borrows { return <- p; } { return &mut *p; }",
        "type Pair = { x: i32 };
fn bad(p: &Pair) -> &i32 ensures borrows { return <- p.missing; } { return &p.x; }",
        "type Pair = { x: i32 };
fn bad(p: &Pair) -> &bool ensures borrows { return <- p.x; } { return &true; }",
        "fn bad(p: &i32) -> &i32 ensures borrows { return <- p; return <- p; } { return p; }",
        "fn bad(p: &i32) -> &i32 ensures borrows { return <- p; } ensures borrows { return <- p; } { return p; }",
    ] { rejects(source, "E2010"); }
}

#[test]
fn identity_and_nested_source_calls_return_caller_storage_after_frames_unwind() {
    parity(
        "type Pair = { x: i32, y: i32 };
fn identity(p: &Pair) -> &Pair ensures borrows { return <- p; } { return p; }
fn first(p: &Pair) -> &i32 ensures borrows { return <- p.x; } {
    let local = identity(p); let field = &local.x; return field;
}
fn main() -> i32 { let pair = Pair { x: 4, y: 6 }; let view = first(&pair); return *view; }",
        Config::default(),
        Value::Integer(4, IntTy::I32),
    );
}

#[test]
fn temporary_returned_references_support_copy_dereferences_and_field_reads() {
    parity(
        "type Pair = { x: i32, y: i32 };
fn identity(p: &Pair) -> &Pair ensures borrows { return <- p; } { return p; }
fn first(p: &Pair) -> &i32 ensures borrows { return <- p.x; } { return &p.x; }
fn change(p: &mut Pair) -> i32 { p.x = 9; return p.x; }
fn main() -> i32 {
    let mut pair = Pair { x: 3, y: 5 };
    return *first(&pair) + identity(&pair).y + change(&mut pair);
}",
        Config::default(),
        Value::Integer(17, IntTy::I32),
    );
    rejects(
        &format!(
            "{RESOURCE}
fn identity(p: &Ticket +Live) -> &Ticket +Live ensures borrows {{ return <- p; }} {{ return p; }}
fn bad(p: &Ticket +Live) -> Ticket +Live {{ return *identity(p); }}"
        ),
        "E3005",
    );
}

#[test]
fn temporary_reference_arguments_and_returned_aliases_keep_original_resource_locks() {
    rejects(
        &format!(
            "{RESOURCE}
fn identity(p: &Ticket +Live) -> &Ticket +Live ensures borrows {{ return <- p; }} {{ return p; }}
fn observe(p: &Ticket +Live, done: void) {{}}
fn main() {{ let ticket = issue(); observe(identity(&ticket), release(ticket)); }}"
        ),
        "E3006",
    );
    let source = format!(
        "{RESOURCE}
fn identity(p: &Ticket +Live) -> &Ticket +Live ensures borrows {{ return <- p; }} {{ return p; }}
fn inspect(p: &Ticket +Live) -> i32 {{ return 1; }}
fn finish(n: i32, t: Ticket ~Live) -> i32 {{ release(t); return n; }}
fn main() -> i32 {{ let ticket = issue(); return finish(inspect(identity(&ticket)), ticket); }}"
    );
    assert_eq!(
        parity(&source, cfg(), Value::Integer(1, IntTy::I32)).consumed,
        [0]
    );
}

#[test]
fn only_the_declared_input_remains_borrowed_after_a_multi_input_call() {
    parity(
        "fn choose(p: &i32, q: &i32) -> &i32 ensures borrows { return <- p; } { return p; }
fn main() -> i32 {
    let mut x = 3; let mut y = 5; let view = choose(&x, &y);
    y = 7; let before = *view; x = 9; return before + x + y;
}",
        Config::default(),
        Value::Integer(19, IntTy::I32),
    );
    rejects(
        "fn choose(p: &i32, q: &i32) -> &i32 ensures borrows { return <- p; } { return p; }
fn main() -> i32 { let mut x = 3; let y = 5; let view = choose(&x, &y); x = 7; return *view; }",
        "E3006",
    );
}

#[test]
fn return_summaries_compose_with_owned_consumption_in_either_clause_order() {
    for order in [true, false] {
        let ownership = "ensures ownership { consume ticket ~Live; }";
        let borrowed = "ensures borrows { return <- p; }";
        let clauses = if order {
            format!("{ownership} {borrowed}")
        } else {
            format!("{borrowed} {ownership}")
        };
        let source=format!("{RESOURCE}
fn select(p: &i32, ticket: Ticket +Live) -> &i32 {clauses} {{ release(ticket); return p; }}
fn main() -> i32 {{ let x = 7; let ticket = issue(); let view = select(&x, ticket); return *view; }}");
        assert_eq!(
            parity(&source, cfg(), Value::Integer(7, IntTy::I32)).consumed,
            [0]
        );
    }
}

#[test]
fn returned_capability_views_preserve_extra_capabilities_and_original_identity() {
    let source="linear concept Live {} linear concept Ready {} class Ticket {}
extern fn issue() -> Ticket +Live +Ready; extern fn release(t: Ticket ~Live ~Ready);
fn view(p: &Ticket +Live) -> &Ticket +Live ensures borrows { return <- p; } { return p; }
fn inspect(p: &Ticket +Live) -> i32 { return 3; }
fn main() -> i32 { let ticket = issue(); let borrowed = view(&ticket); let n = inspect(borrowed); release(ticket); return n; }";
    let result = parity(source, cfg(), Value::Integer(3, IntTy::I32));
    assert_eq!(
        result.capabilities_consumed,
        [(0, "Live".into()), (0, "Ready".into())]
    );
}

#[test]
fn return_exits_may_use_different_local_descriptors_for_the_same_source() {
    for flag in ["true", "false"] {
        let source = format!(
            "type Pair = {{ x: i32, y: i32 }};
fn first(p: &Pair, flag: bool) -> &i32 ensures borrows {{ return <- p.x; }} {{
if flag {{ return &p.x; }} else {{ let local = &p.x; return local; }}
}}
fn main() -> i32 {{ let p = Pair {{ x: 7, y: 9 }}; let view = first(&p, {flag}); return *view; }}"
        );
        parity(&source, Config::default(), Value::Integer(7, IntTy::I32));
    }
}

#[test]
fn shared_return_views_weaken_exclusive_access_and_freeze_its_parent() {
    parity(
        "fn shared(p: &mut i32) -> &i32 ensures borrows { return <- p; } { return &mut *p; }
fn main() -> i32 {
    let mut x = 3; let parent = &mut x; let view = shared(parent);
    let first = *view; *parent = 7; return first + x;
}",
        Config::default(),
        Value::Integer(10, IntTy::I32),
    );
    rejects("fn shared(p: &mut i32) -> &i32 ensures borrows { return <- p; } { return p; }
fn main() -> i32 { let mut x = 3; let parent = &mut x; let view = shared(parent); *parent = 7; return *view; }",
        "E3006");
}

#[test]
fn returned_borrows_do_not_implicitly_split_a_parent_across_methods() {
    rejects("type Pair = { x: i32, y: i32 };
fn left(p: &mut Pair) -> &mut i32 ensures borrows { return <- p.x; } { return &mut p.x; }
fn right(p: &mut Pair) -> &mut i32 ensures borrows { return <- p.y; } { return &mut p.y; }
fn main() { let mut pair = Pair { x: 1, y: 2 }; let a = left(&mut pair); let b = right(&mut pair); *a = 3; *b = 4; }",
        "E3006");
}

#[test]
fn incomplete_and_external_reference_interfaces_remain_explicit_boundaries() {
    for source in [
        "fn f(p: &i32) -> &i32 { return p; }",
        "extern fn f(p: &i32) -> &i32 ensures borrows { return <- p; };",
        "fn f(p: &i32) -> Option<&i32> ensures borrows { return.Some <- p; } { return Some(p); }",
        "fn f(p: &i32) -> &i32 ensures borrows { return <- p; } { return p; }
fn main() { let x = 3; let p = &*f(&x); }",
    ] {
        assert_eq!(
            compile(source).unwrap_err().category,
            Category::Unsupported,
            "{source}"
        );
    }
}

#[test]
fn returned_views_survive_deep_unwinding_and_match_native_fuel_positions() {
    let mut source =
        "fn same0(p: &usize) -> &usize ensures borrows { return <- p; } { return p; }\n".to_owned();
    for index in 1..32 {
        source.push_str(&format!("fn same{index}(p: &usize) -> &usize ensures borrows {{ return <- p; }} {{ return same{}(p); }}\n",index-1));
    }
    source
        .push_str("fn main() -> usize { let x: usize = 7; let view = same31(&x); return *view; }");
    parity(&source, Config::default(), Value::Integer(7, IntTy::Usize));
    let source = "type Pair = { x: usize, y: usize };
fn identity(p: &Pair) -> &Pair ensures borrows { return <- p; } { return p; }
fn first(p: &Pair) -> &usize ensures borrows { return <- p.x; } { return &p.x; }
fn main() -> usize { let pair = Pair { x: 3, y: 5 }; return *first(&pair) + identity(&pair).y; }";
    let (program, output) = artifact(source, &Config::default());
    let mut completed = false;
    for fuel in 0..160 {
        let expected = program.run(
            "main",
            Config {
                fuel,
                ..Config::default()
            },
        );
        let actual = Command::new(&output)
            .args(["--fuel", &fuel.to_string()])
            .output()
            .unwrap();
        match expected {
            Ok(value) => {
                assert_eq!(value.value, Value::Integer(8, IntTy::Usize));
                assert!(
                    actual.status.success(),
                    "{}",
                    String::from_utf8_lossy(&actual.stderr)
                );
                assert_eq!(
                    String::from_utf8(actual.stdout).unwrap().trim(),
                    value.to_json()
                );
                completed = true;
                break;
            }
            Err(error) => {
                assert_eq!(error.code, "E4004");
                assert_eq!(actual.status.code(), Some(3));
                let position = format!(":{}:{}: error[E4004]", error.span.line, error.span.column);
                assert!(String::from_utf8_lossy(&actual.stderr).contains(&position));
            }
        }
    }
    assert!(completed);
}

#[test]
fn native_guards_detect_a_wrong_but_valid_same_typed_return_address() {
    let source = "type Pair = { x: i32, y: i32 };
fn first(p: &Pair) -> &i32 ensures borrows { return <- p.x; } { return &p.x; }
fn main() -> i32 { let pair = Pair { x: 3, y: 5 }; let view = first(&pair); return *view; }";
    let program = compile(source).unwrap();
    let generated = program
        .emit_c11("main", &BTreeMap::new(), "corrupted.cappu")
        .unwrap();
    let corrupted = generated.replacen("= &((*v0).f0);", "= &((*v0).f1);", 1);
    assert_ne!(
        generated, corrupted,
        "locate only the returned pointer constructor"
    );
    let dir = common::directory("returned pointer guard");
    std::fs::write(dir.join("corrupted.c"), corrupted).unwrap();
    let output = dir.join(format!("corrupted{}", std::env::consts::EXE_SUFFIX));
    let built = Command::new(BuildConfig::default().cc)
        .args(["-std=c11", "-O2", "-Wall", "-Wextra", "-Werror"])
        .current_dir(&dir)
        .arg("corrupted.c")
        .arg("-o")
        .arg(output.file_name().unwrap())
        .output()
        .unwrap();
    assert!(
        built.status.success(),
        "{}",
        String::from_utf8_lossy(&built.stderr)
    );
    let result = Command::new(output).output().unwrap();
    assert_eq!(result.status.code(), Some(3));
    assert!(String::from_utf8_lossy(&result.stderr)
        .contains("returned reference violates public source path"));
}

#[test]
fn public_reference_returns_are_outside_both_existing_coq_source_profiles() {
    let source = "fn f(p: &i32) -> &i32 ensures borrows { return <- p; } { return p; }";
    compile(source).unwrap();
    assert_eq!(
        emit_coq(source, &BTreeMap::new()).unwrap_err().category,
        Category::Unsupported
    );
    assert_eq!(
        emit_call_coq(source, &BTreeMap::new())
            .unwrap_err()
            .category,
        Category::Unsupported
    );
}
