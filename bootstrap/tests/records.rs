use cappu_bootstrap::{
    compile, emit_coq,
    native::BuildConfig,
    runtime::{Config, HostOp},
    Category,
};
use std::{
    collections::BTreeMap,
    fs,
    path::PathBuf,
    process::Command,
    sync::atomic::{AtomicUsize, Ordering},
};

fn directory() -> PathBuf {
    static NEXT: AtomicUsize = AtomicUsize::new(0);
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../build/record tests")
        .join(format!(
            "{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
    fs::create_dir_all(&path).unwrap();
    fs::canonicalize(path).unwrap()
}
fn parity(source: &str, config: Config) -> (String, String) {
    let program = compile(source).unwrap();
    let expected = program.run("main", config.clone()).unwrap().to_json();
    let output = directory().join(format!("native{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native(
            "records.cappu",
            &output,
            &BuildConfig {
                bindings: config.bindings,
                ..BuildConfig::default()
            },
        )
        .unwrap();
    let native = Command::new(&output).output().unwrap();
    assert!(
        native.status.success(),
        "{}",
        String::from_utf8_lossy(&native.stderr)
    );
    assert_eq!(String::from_utf8(native.stdout).unwrap().trim(), expected);
    (
        expected,
        fs::read_to_string(output.with_extension("c")).unwrap(),
    )
}

#[test]
fn transparent_aliases_share_exact_ordered_shape() {
    let source = "struct XY { x: i32, y: u32 } struct Same { x: i32, y: u32 }
fn read(point: XY) -> u32 { return point.y; }
fn main() -> u32 { return read(Same { y: 4294967295, x: -1 }); }";
    assert!(parity(source, Config::default())
        .0
        .contains(r#""value":4294967295"#));
    let reordered = source.replace(
        "struct Same { x: i32, y: u32 }",
        "struct Same { y: u32, x: i32 }",
    );
    assert_eq!(compile(&reordered).unwrap_err().code, "E2001");
}

#[test]
fn records_return_copy_and_compute_fields_without_losing_declaration_order() {
    let source = "struct Point { x: i32, y: u32 }
fn make() -> Point { return Point { y: 42, x: 7 }; }
fn main() -> Point { let point = make(); let copy = point; point.x; copy.y; return point; }";
    let (outcome, c) = parity(source, Config::default());
    assert!(outcome.contains(r#""value":{"x":7,"y":42}"#));
    assert!(c.contains("Cappu field offset mismatch"));
}

#[test]
fn real_subobjects_preserve_tail_padding_and_promote_fields() {
    let source = "struct Outer { lead: bool, ..Base, tail: bool }
struct Base { large: u32, small: bool }
fn main() -> u32 {
 let value = Outer { tail: false, Base: Base { small: true, large: 123 }, lead: false };
 return value.large + value.Base.large;
}";
    let (outcome, c) = parity(source, Config::default());
    assert!(outcome.contains(r#""value":246"#));
    assert!(
        c.contains("== 16, \"Cappu struct size mismatch\""),
        "outer includes Base tail padding"
    );
}

#[test]
fn empty_records_and_unit_fields_have_no_invented_c_storage() {
    for (source, expected) in [
        ("struct Empty {} fn main() -> Empty { return Empty {}; }", r#""value":{}"#),
        ("struct Unit { item: void } fn main() -> Unit { return Unit { item: () }; }", r#""value":{"item":null}"#),
        ("struct Empty {} fn main() -> Option<Empty> { return Some(Empty {}); }", r#""value":{"Some":{}}"#),
        ("struct Empty {} fn pass(value: Empty) -> Empty { return value; } fn main() -> Empty { return pass(Empty {}); }", r#""value":{}"#),
    ] {
        let (outcome, c) = parity(source, Config::default());
        assert!(outcome.contains(expected), "{outcome}");
        assert!(c.contains("typedef void cp_t"), "zero-sized values use erased logical types");
    }
    let bad = "struct Empty {} fn pass(value: Empty) {} fn main() { pass(()); }";
    assert_eq!(
        compile(bad).unwrap_err().code,
        "E2001",
        "erasure must not erase source type identity"
    );
}

#[test]
fn ghost_fields_erase_storage_but_keep_constructor_effects() {
    let source = "linear concept Live {} class Ticket {}
extern fn issue() -> Ticket +Live; extern fn release(t: Ticket ~Live);
struct Ghost { item: void } struct Data { marker: Ghost, count: usize }
fn touch() { release(issue()); }
fn main() -> Data { return Data { marker: Ghost { item: touch() }, count: 42 }; }";
    let config = Config {
        bindings: BTreeMap::from([
            ("issue".into(), HostOp::Issue),
            ("release".into(), HostOp::Consume),
        ]),
        ..Config::default()
    };
    let (outcome, _) = parity(source, config);
    assert!(outcome.contains(r#""value":{"marker":{"item":null},"count":42}"#));
    assert!(outcome.contains(r#""consumed":[0]"#));
}

#[test]
fn record_literals_in_condition_arguments_and_optional_payloads_are_unambiguous() {
    let source = "struct Flag { ready: bool }
fn ready(value: Flag) -> bool { return value.ready; }
fn main() -> bool {
 if ready(Flag { ready: true }) {
  match Some(Flag { ready: true }) { Some(flag) => { return flag.ready; }, None => {}, }
 }
 return false;
}";
    assert!(parity(source, Config::default())
        .0
        .contains(r#""value":true"#));
}

#[test]
fn invalid_fields_promotions_and_finite_layouts_are_diagnosed() {
    for source in [
        "struct Point { x: i32 } fn main() { Point {}; }",
        "struct Point { x: i32 } fn main() { Point { x: 1, x: 2 }; }",
        "struct Point { x: i32 } fn main() { Point { y: 1 }; }",
        "struct Point { x: i32 } fn main() { let p = Point { x: 1 }; p.y; }",
        "struct A { x: i32 } struct B { x: u32 } struct C { ..A, ..B }",
    ] {
        assert_eq!(
            compile(source).unwrap_err().category,
            Category::InvalidProgram,
            "{source}"
        );
    }
    assert_eq!(
        compile("struct A { next: Option<A> }").unwrap_err().code,
        "E1004"
    );
    assert_eq!(
        compile("struct A { b: B } struct B { a: A }")
            .unwrap_err()
            .code,
        "E1004"
    );
    assert_eq!(
        compile("class Ticket {} fn main() { Ticket {}; }")
            .unwrap_err()
            .code,
        "E1003"
    );
}

#[test]
fn backend_rejects_a_c_compiler_layout_that_disagrees_with_the_frontend() {
    let source = "struct Padded { flag: bool, number: i32 }
fn main() -> Padded { return Padded { flag: true, number: 7 }; }";
    let program = compile(source).unwrap();
    let output = directory().join(format!("packed{}", std::env::consts::EXE_SUFFIX));
    let error = program
        .build_native(
            "packed.cappu",
            &output,
            &BuildConfig {
                cc_args: vec!["-fpack-struct=1".into()],
                ..BuildConfig::default()
            },
        )
        .unwrap_err();
    assert_eq!(error.category, Category::Build);
    assert!(error.message.contains("mismatch"));
    assert!(!output.exists());
}

#[test]
fn record_proofs_and_noncopy_places_remain_explicit_scope_boundaries() {
    assert_eq!(
        emit_coq(
            "struct Empty {} fn main() -> Empty { return Empty {}; }",
            &BTreeMap::new()
        )
        .unwrap_err()
        .category,
        Category::Unsupported
    );
    assert_eq!(
        compile(include_str!("m1/field_leak.cappu"))
            .unwrap_err()
            .category,
        Category::Unsupported
    );
}

#[test]
fn constructor_effects_follow_source_order_while_storage_follows_declaration_order() {
    let source = "linear concept Live {} class Left {} class Right {}
extern fn issue_left() -> Left +Live; extern fn issue_right() -> Right +Live;
extern fn release_left(t: Left ~Live); extern fn release_right(t: Right ~Live);
struct Pair { left: i32, right: i32 }
fn left() -> i32 { release_left(issue_left()); return 1; }
fn right() -> i32 { release_right(issue_right()); return 2; }
fn main() -> Pair { return Pair { right: right(), left: left() }; }";
    let config = Config {
        bindings: BTreeMap::from([
            ("issue_left".into(), HostOp::Issue),
            ("issue_right".into(), HostOp::Issue),
            ("release_left".into(), HostOp::Consume),
            ("release_right".into(), HostOp::Consume),
        ]),
        ..Config::default()
    };
    let (outcome, _) = parity(source, config);
    assert!(outcome.contains(r#""value":{"left":1,"right":2}"#));
    assert!(outcome.contains(r#""id":0,"type":"Right""#));
    assert!(outcome.contains(r#""id":1,"type":"Left""#));
}

#[test]
fn shared_alias_graph_is_checked_as_a_graph_instead_of_an_expanded_tree() {
    let mut source = "struct T0 { value: bool }\n".to_owned();
    for index in 1..(usize::BITS - 3) {
        source.push_str(&format!(
            "struct T{index} {{ left: T{}, right: T{} }}\n",
            index - 1,
            index - 1
        ));
    }
    source.push_str("fn main() {}\n");
    let input = directory().join("shared.cappu");
    fs::write(&input, source).unwrap();
    let mut child = Command::new(env!("CARGO_BIN_EXE_cappu"))
        .arg("check")
        .arg(&input)
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .spawn()
        .unwrap();
    let deadline = std::time::Instant::now() + std::time::Duration::from_secs(10);
    loop {
        if child.try_wait().unwrap().is_some() {
            break;
        }
        if std::time::Instant::now() >= deadline {
            child.kill().unwrap();
            let _ = child.wait();
            panic!("small shared type graph must not require exponential validation");
        }
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    let output = child.wait_with_output().unwrap();
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
}
