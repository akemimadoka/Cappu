use cappu_bootstrap::{
    compile,
    native::BuildConfig,
    runtime::{Config, HostOp, Outcome, Value},
    Category,
};
use std::{
    collections::BTreeMap,
    fs,
    path::PathBuf,
    process::Command,
    sync::atomic::{AtomicUsize, Ordering},
};

const PRELUDE: &str = "linear concept Live {} class Ticket {}
extern fn issue() -> Ticket +Live; extern fn release(ticket: Ticket ~Live);";

fn directory() -> PathBuf {
    static NEXT: AtomicUsize = AtomicUsize::new(0);
    let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../build/partial records")
        .join(format!(
            "{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
    fs::create_dir_all(&dir).unwrap();
    fs::canonicalize(dir).unwrap()
}

fn bindings() -> BTreeMap<String, HostOp> {
    BTreeMap::from([
        ("issue".into(), HostOp::Issue),
        ("release".into(), HostOp::Consume),
    ])
}

fn artifact(
    source: &str,
    bindings: BTreeMap<String, HostOp>,
) -> (cappu_bootstrap::CheckedProgram, PathBuf) {
    let program = compile(source).unwrap();
    let output = directory().join(format!("program{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native(
            "partial.cappu",
            &output,
            &BuildConfig {
                bindings,
                ..BuildConfig::default()
            },
        )
        .unwrap();
    (program, output)
}

fn parity(source: &str) -> Outcome {
    let (program, output) = artifact(source, bindings());
    let expected = program
        .run(
            "main",
            Config {
                bindings: bindings(),
                ..Config::default()
            },
        )
        .unwrap();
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

fn rejects(body: &str, code: &str) {
    let source = if body.starts_with(PRELUDE) {
        body.to_owned()
    } else {
        format!("{PRELUDE}\n{body}")
    };
    let error = compile(&source).unwrap_err();
    assert_eq!(error.category, Category::InvalidProgram, "{error:?}");
    assert_eq!(error.code, code, "{error:?}");
}

#[test]
fn moving_one_field_preserves_sibling_access_and_all_resource_identities() {
    let source = format!(
        "{PRELUDE}
struct Pair {{ count: usize, left: Ticket +Live, right: Ticket +Live }}
fn main() -> Ticket +Live {{
 let pair = Pair {{ count: 42, left: issue(), right: issue() }};
 let first = pair.left; pair.count; pair.count; release(first);
 return pair.right;
}}"
    );
    let outcome = parity(&source);
    assert_eq!(outcome.value, Value::Resource(1));
    assert_eq!(outcome.consumed, [0]);
}

#[test]
fn partial_values_cannot_be_read_whole_or_hide_remaining_obligations() {
    for (tail, code) in [
        ("pair.left;", "E3001"),
        ("pair;", "E3001"),
        ("let moved = pair;", "E3001"),
        ("pair.count;", "E3002"),
    ] {
        rejects(
            &format!(
                "struct Pair {{ count: usize, left: Ticket +Live, right: Ticket +Live }}
fn main() {{ let pair = Pair {{ count: 1, left: issue(), right: issue() }};
release(pair.left); {tail} }}"
            ),
            code,
        );
    }
    for (source, code) in [
        (include_str!("m1/field_leak.cappu"), "E3002"),
        (include_str!("m1/field_after_move.cappu"), "E3001"),
    ] {
        assert_eq!(compile(source).unwrap_err().code, code);
    }
}

#[test]
fn embedded_and_explicit_paths_refer_to_the_same_nested_member() {
    let source = format!(
        "{PRELUDE}
struct Base {{ pending: Ticket +Live, count: usize }}
struct Outer {{ ..Base, extra: Ticket +Live }}
fn main() -> usize {{
 let outer = Outer {{ Base: Base {{ pending: issue(), count: 7 }}, extra: issue() }};
 release(outer.pending); release(outer.extra);
 return outer.Base.count + outer.count;
}}"
    );
    assert_eq!(parity(&source).consumed, [0, 1]);
    rejects(
        &source.replace("release(outer.extra);", "release(outer.Base.pending);"),
        "E3001",
    );
    rejects(
        &source.replace("release(outer.extra);", "let base = outer.Base;"),
        "E3001",
    );
}

#[test]
fn known_absent_members_can_drop_but_noncopy_records_still_move() {
    let source = format!("{PRELUDE}
struct Package {{ pending: Option<Ticket +Live>, nested: Option<Option<Ticket +Live>>, count: usize }}
fn main() -> usize {{
 let package = Package {{ pending: None, nested: Some(None), count: 9 }};
 package.pending; return package.count;
}}");
    let outcome = parity(&source);
    assert!(outcome.issued.is_empty());
    assert!(outcome.to_json().contains("\"value\":9"));
    rejects(
        &source.replace("package.pending;", "let moved = package; moved;"),
        "E3001",
    );
}

#[test]
fn option_wrapping_and_pattern_binding_keep_record_member_states() {
    let source = format!(
        "{PRELUDE}
struct Pair {{ left: Ticket +Live, right: Ticket +Live }}
fn main() -> Ticket +Live {{
 let wrapped = Some(Pair {{ left: issue(), right: issue() }});
 match wrapped {{ Some(pair) => {{ release(pair.left); return pair.right; }} }}
}}"
    );
    assert_eq!(parity(&source).consumed, [0]);
    rejects(
        &source.replace("return pair.right;", "return issue();"),
        "E3002",
    );
    let absent = format!(
        "{PRELUDE}
struct Box {{ item: Option<Ticket +Live> }}
fn main() {{ match Some(Box {{ item: None }}) {{ Some(box) => {{ box; }} }} }}"
    );
    assert!(parity(&absent).issued.is_empty());
}

#[test]
fn input_origins_survive_storage_extraction_and_optional_payloads() {
    let source = format!(
        "{PRELUDE}
struct Box {{ item: Ticket +Live }}
fn cleanup(ticket: Ticket ~Live) {{ let box = Box {{ item: ticket }}; release(box.item); }}
fn relay(ticket: Ticket +Live) -> Ticket +Live {{
 let wrapped = Some(Box {{ item: ticket }});
 match wrapped {{ Some(box) => {{ return box.item; }} }}
}}
fn main() -> Ticket +Live {{ cleanup(issue()); return relay(issue()); }}"
    );
    let outcome = parity(&source);
    assert_eq!(outcome.value, Value::Resource(1));
    assert_eq!(outcome.consumed, [0]);
    rejects(
        &source.replace("return box.item;", "release(box.item); return issue();"),
        "E3004",
    );
}

#[test]
fn temporary_projection_checks_every_discarded_sibling() {
    let source = format!(
        "{PRELUDE}
struct Box {{ item: Ticket +Live, count: usize }}
fn make() -> Box {{ return Box {{ item: issue(), count: 7 }}; }}
fn main() -> Ticket +Live {{ return make().item; }}"
    );
    assert_eq!(parity(&source).value, Value::Resource(0));
    rejects(
        &source.replace(
            "fn main() -> Ticket +Live { return make().item; }",
            "fn main() -> usize { return make().count; }",
        ),
        "E3002",
    );
    let direct = format!(
        "{PRELUDE}
struct Box {{ item: Option<Ticket +Live>, count: usize }}
fn main() -> usize {{ return (Box {{ item: None, count: 7 }}).count; }}"
    );
    assert!(parity(&direct).issued.is_empty());
}

#[test]
fn branch_join_preserves_per_field_moves_and_live_siblings() {
    let source = format!(
        "{PRELUDE}
struct Pair {{ left: Ticket +Live, right: Ticket +Live }}
fn work(flag: bool) {{
 let pair = Pair {{ left: issue(), right: issue() }};
 if flag {{ release(pair.left); }} else {{ release(pair.left); }}
 release(pair.right);
}}
fn main() {{ work(false); work(true); }}"
    );
    assert_eq!(parity(&source).consumed, [0, 1, 2, 3]);
    rejects(
        &source.replace("else { release(pair.left); }", "else {}"),
        "E3003",
    );
    let absent = format!(
        "{PRELUDE}
struct Pair {{ absent: Option<Ticket +Live>, right: Ticket +Live }}
fn work(flag: bool) {{
 let pair = Pair {{ absent: None, right: issue() }};
 if flag {{ pair.absent; }} else {{}}
 release(pair.right);
}}
fn main() {{ work(true); work(false); }}"
    );
    assert_eq!(parity(&absent).consumed, [0, 1]);
}

#[test]
fn loop_backedges_include_field_moves_and_allow_fresh_cleanup() {
    let source = format!(
        "{PRELUDE}
struct Pair {{ item: Ticket +Live, count: usize }}
fn main() -> usize {{
 let mut index: usize = 0;
 while index < 3 {{
  let pair = Pair {{ item: issue(), count: index }};
  index = pair.count + 1; release(pair.item);
 }}
 return index;
}}"
    );
    assert_eq!(parity(&source).consumed, [0, 1, 2]);
    rejects("struct Box { item: Ticket +Live }
fn work(flag: bool) { let box = Box { item: issue() }; while flag { release(box.item); } release(box.item); }", "E3003");
}

#[test]
fn m1_pipeline_executes_all_four_data_and_resource_traces() {
    let source = include_str!("m1/pipeline.cappu");
    let bindings = BTreeMap::from([
        ("acquire".into(), HostOp::Issue),
        ("release".into(), HostOp::Consume),
    ]);
    let (program, output) = artifact(source, bindings.clone());
    for (bits, count, consumed, pending) in [
        ("00", 0, vec![], "\"pending\":{\"None\":true}"),
        ("01", 1, vec![], "\"pending\":{\"Some\":{\"resource\":0}}"),
        ("10", 1, vec![0], "\"pending\":{\"None\":true}"),
        ("11", 2, vec![0], "\"pending\":{\"Some\":{\"resource\":1}}"),
    ] {
        let result = program
            .run(
                "main",
                Config {
                    bindings: bindings.clone(),
                    choices: bits.chars().map(|c| c == '1').collect(),
                    ..Config::default()
                },
            )
            .unwrap();
        assert_eq!(result.issued.len(), count);
        assert_eq!(result.consumed, consumed);
        let json = result.to_json();
        assert!(json.contains("\"counts\":{\"attempts\":4,\"completed\":8}"));
        assert!(json.contains(pending));
        let native = Command::new(&output)
            .args(["--choices", bits])
            .output()
            .unwrap();
        assert!(
            native.status.success(),
            "{}",
            String::from_utf8_lossy(&native.stderr)
        );
        assert_eq!(String::from_utf8(native.stdout).unwrap().trim(), json);
    }
}

#[test]
fn direct_place_lowering_preserves_fuel_checks_at_every_source_expression() {
    let source = "struct Base { count: usize } struct Outer { ..Base }
fn main() -> usize { let value = Outer { Base: Base { count: 7 } }; return value.Base.count + value.count; }";
    let (program, output) = artifact(source, BTreeMap::new());
    let minimum = (1..200)
        .find(|fuel| {
            program
                .run(
                    "main",
                    Config {
                        fuel: *fuel,
                        ..Config::default()
                    },
                )
                .is_ok()
        })
        .unwrap();
    for fuel in [0, minimum - 1, minimum, minimum + 1] {
        let expected = program.run(
            "main",
            Config {
                fuel,
                ..Config::default()
            },
        );
        let native = Command::new(&output)
            .args(["--fuel", &fuel.to_string()])
            .output()
            .unwrap();
        match expected {
            Ok(outcome) => {
                assert!(native.status.success());
                assert_eq!(
                    String::from_utf8(native.stdout).unwrap().trim(),
                    outcome.to_json()
                );
            }
            Err(error) => {
                assert_eq!(error.code, "E4004");
                assert_eq!(native.status.code(), Some(3));
                assert!(String::from_utf8_lossy(&native.stderr).contains("E4004"));
            }
        }
    }
}

#[test]
fn aggregate_input_routes_remain_explicitly_unsupported() {
    let source = format!(
        "{PRELUDE}
struct Box {{ item: Ticket +Live }} fn relay(value: Box) -> Box {{ return value; }}"
    );
    assert_eq!(
        compile(&source).unwrap_err().category,
        Category::Unsupported
    );
}

#[test]
fn partial_place_states_do_not_eagerly_expand_shared_noncopy_type_graphs() {
    let mut source = "class Opaque {} struct T0 { item: Opaque }\n".to_owned();
    let levels = usize::BITS - 7;
    for index in 1..=levels {
        source.push_str(&format!(
            "struct T{index} {{ left: T{}, right: T{} }}\n",
            index - 1,
            index - 1
        ));
    }
    source.push_str(&format!(
        "fn split(value: T{levels}) {{ value{}.item; }} fn main() {{}}",
        ".left".repeat(levels as usize)
    ));
    let input = directory().join("shared-owned.cappu");
    fs::write(&input, source).unwrap();
    let mut child = Command::new(env!("CARGO_BIN_EXE_cappu"))
        .arg("check")
        .arg(input)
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
            panic!("ownership checking must keep shared type graphs lazy");
        }
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    let result = child.wait_with_output().unwrap();
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
}
