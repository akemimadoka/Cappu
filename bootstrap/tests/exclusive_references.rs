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
    let output = common::directory("exclusive references")
        .join(format!("program{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native(
            "exclusive.cappu",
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
fn resource_config() -> Config {
    Config {
        bindings: BTreeMap::from([
            ("issue".into(), HostOp::Issue),
            ("release".into(), HostOp::Consume),
        ]),
        ..Config::default()
    }
}
const RESOURCE: &str = "linear concept A {} class Ticket {}
extern fn issue() -> Ticket +A; extern fn release(t: Ticket ~A);";

#[test]
fn exclusive_parameters_reborrow_for_calls_and_resume_after_shared_reads() {
    parity(
        "fn bump(p: &mut usize) { *p = *p + 1; }
fn read(p: &usize) -> usize { return *p; }
fn twice(p: &mut usize) -> usize {
    bump(p); let first = read(p); bump(&mut *p); return first;
}
fn main() -> usize {
    let mut value: usize = 3;
    let first = twice(&mut value);
    let second = read(&mut value);
    return first + second;
}",
        Config::default(),
        Value::Integer(9, IntTy::Usize),
    );
}

#[test]
fn mutable_field_and_embedded_subobject_updates_change_the_original_storage() {
    parity(
        "type Point = { x: usize, y: usize };
type Outer = { tag: usize, ..Point };
fn swap(p: &mut Point) { let old = p.x; p.x = p.y; (*p).y = old; }
fn main() -> usize {
    let mut outer = Outer { tag: 1, Point: Point { x: 2, y: 7 } };
    swap(&mut outer.Point); outer.tag = 4;
    return outer.x * 10 + outer.y + outer.tag;
}",
        Config::default(),
        Value::Integer(76, IntTy::Usize),
    );
}

#[test]
fn disjoint_fields_allow_exclusive_and_shared_reborrows_together() {
    parity(
        "type Pair = { x: usize, y: usize };
fn add(a: &mut usize, b: &usize) { *a = *a + *b; }
fn both(a: &mut usize, b: &mut usize) { *a = *a + 1; *b = *b + 2; }
fn update(p: &mut Pair) {
    add(&mut p.x, &p.y);
    both(&mut p.x, &mut (*p).y);
}
fn main() -> usize {
    let mut pair = Pair { x: 3, y: 5 }; update(&mut pair);
    return pair.x + pair.y;
}",
        Config::default(),
        Value::Integer(16, IntTy::Usize),
    );
}

#[test]
fn overlapping_exclusive_arguments_block_reads_and_other_borrows() {
    for source in [
        "fn f(a: &mut i32, b: &mut i32) {} fn main() { let mut x = 1; f(&mut x, &mut x); }",
        "fn f(a: &i32, b: &mut i32) {} fn main() { let mut x = 1; f(&x, &mut x); }",
        "fn f(a: &mut i32, b: &i32) {} fn main() { let mut x = 1; f(&mut x, &x); }",
        "fn f(a: &mut i32, b: i32) {} fn main() { let mut x = 1; f(&mut x, x); }",
        "type Pair = { x: i32, y: i32 };
fn f(a: &mut i32, b: Pair) {} fn main() {
    let mut p = Pair { x: 1, y: 2 }; f(&mut p.x, p);
}",
    ] {
        rejects(source, "E3006");
    }
}

#[test]
fn reborrowed_paths_freeze_overlapping_parent_access() {
    for source in [
        "type Pair = { x: i32, y: i32 }; fn f(a: &mut i32, b: &mut i32) {}
fn bad(p: &mut Pair) { f(&mut p.x, &mut (*p).x); }",
        "type Pair = { x: i32, y: i32 }; fn f(a: &mut i32, n: i32) {}
fn bad(p: &mut Pair) { f(&mut p.x, p.x); }",
        "type Pair = { x: i32, y: i32 }; fn f(a: &mut i32, b: &mut Pair) {}
fn bad(p: &mut Pair) { f(&mut p.x, p); }",
    ] {
        rejects(source, "E3006");
    }
}

#[test]
fn exclusive_access_requires_a_mutable_owner_or_parent_reference() {
    for source in [
        "fn f(p: &mut i32) {} fn main() { let x = 1; f(&mut x); }",
        "fn f(p: &i32) { *p = 3; }",
        "fn g(p: &mut i32) {} fn f(p: &i32) { g(&mut *p); }",
        "type Pair = { x: i32 }; fn f(p: &Pair) { p.x = 3; }",
        "type Pair = { x: i32 }; fn main() { let p = Pair { x: 1 }; p.x = 2; }",
    ] {
        rejects(source, "E2007");
    }
    rejects(
        "type XY = { x: i32, y: i32 }; type YX = { y: i32, x: i32 };
fn f(p: &mut XY) {} fn main() { let mut p = YX { y: 1, x: 2 }; f(&mut p); }",
        "E2001",
    );
}

#[test]
fn updating_copy_fields_keeps_noncopy_owner_identity_and_linear_obligations() {
    let source = format!(
        "{RESOURCE}
type Owned = {{ n: usize, ticket: Ticket +A }};
fn advance(p: &mut Owned) {{ p.n = p.n + 1; }}
fn main() -> usize {{
    let mut owner = Owned {{ n: 8, ticket: issue() }};
    advance(&mut owner); release(owner.ticket); return owner.n;
}}"
    );
    let outcome = parity(&source, resource_config(), Value::Integer(9, IntTy::Usize));
    assert_eq!(outcome.consumed, [0]);
    rejects(
        &format!(
            "{RESOURCE}
type Owned = {{ n: usize, ticket: Ticket +A }};
fn advance(p: &mut Owned) {{ p.n = p.n + 1; }}
fn main() {{ let mut owner = Owned {{ n: 8, ticket: issue() }}; advance(&mut owner); }}"
        ),
        "E3002",
    );
}

#[test]
fn disjoint_owned_moves_and_partial_owner_updates_keep_the_remaining_storage() {
    let source = format!(
        "{RESOURCE}
type Owned = {{ n: usize, ticket: Ticket +A }};
fn update(n: &mut usize, ticket: Ticket ~A) {{ *n = 11; release(ticket); }}
fn main() -> usize {{
    let mut owner = Owned {{ n: 3, ticket: issue() }};
    update(&mut owner.n, owner.ticket);
    owner.n = owner.n + 1;
    return owner.n;
}}"
    );
    assert_eq!(
        parity(&source, resource_config(), Value::Integer(12, IntTy::Usize)).consumed,
        [0]
    );
    rejects(
        &format!(
            "{RESOURCE}
type Owned = {{ n: usize, ticket: Ticket +A }};
fn wipe(owner: Owned) -> usize
ensures ownership {{ consume owner.ticket ~A; }}
{{ release(owner.ticket); return owner.n; }}
fn main() {{ let mut owner = Owned {{ n: 3, ticket: issue() }}; owner.n = wipe(owner); }}"
        ),
        "E3001",
    );
}

#[test]
fn mutable_calls_invalidate_old_copy_payload_facts_in_resource_records() {
    let source = format!(
        "{RESOURCE}
type State = {{ pending: Option<i32>, ticket: Ticket +A }};
fn clear(p: &mut State) {{ p.pending = None; }}
fn main() -> i32 {{
    let mut cursor = State {{ pending: Some(7), ticket: issue() }};
    clear(&mut cursor);
    let mut n = 0;
    match cursor.pending {{ Some(value) => {{ n = value; }}, None => {{ n = 9; }}, }};
    release(cursor.ticket); return n;
}}"
    );
    assert_eq!(
        parity(&source, resource_config(), Value::Integer(9, IntTy::I32)).consumed,
        [0]
    );
}

#[test]
fn copy_updates_in_loops_preserve_the_same_resource_shape() {
    let source = format!(
        "{RESOURCE}
type Cursor = {{ pending: Option<i32>, ticket: Ticket +A }};
fn clear(p: &mut Cursor) {{ p.pending = None; }}
fn main() -> i32 {{
    let mut cursor = Cursor {{ pending: Some(7), ticket: issue() }};
    let mut index: usize = 0;
    while index < 2 {{ clear(&mut cursor); index = index + 1; }}
    let mut result = 0;
    match cursor.pending {{ Some(value) => {{ result = value; }}, None => {{ result = 9; }}, }};
    release(cursor.ticket);
    return result;
}}"
    );
    assert_eq!(
        parity(&source, resource_config(), Value::Integer(9, IntTy::I32)).consumed,
        [0]
    );
    parity(
        "type Cursor = { position: usize };
fn main() -> usize {
    let mut cursor = Cursor { position: 0 };
    while cursor.position < 3 { cursor.position = cursor.position + 1; }
    return cursor.position;
}",
        Config::default(),
        Value::Integer(3, IntTy::Usize),
    );
    let source = format!(
        "{RESOURCE}
type Data = {{ position: usize }};
type Cursor = {{ data: Data, ticket: Ticket +A }};
fn walk(input: Cursor)
ensures ownership {{ consume input.ticket ~A; }}
{{
    let mut cursor = input;
    while cursor.data.position < 2 {{ cursor.data.position = cursor.data.position + 1; }}
    release(cursor.ticket);
}}
fn main() {{ walk(Cursor {{ data: Data {{ position: 0 }}, ticket: issue() }}); }}"
    );
    assert_eq!(
        parity(&source, resource_config(), Value::Unit).consumed,
        [0]
    );
}

#[test]
fn mutable_calls_preserve_known_absence_of_unchanged_resource_payloads() {
    parity(
        &format!(
            "{RESOURCE}
type State = {{ pending: Option<Ticket +A>, count: usize }};
fn advance(p: &mut State) {{ p.count = p.count + 1; }}
fn main() -> usize {{
    let mut cursor = State {{ pending: None, count: 1 }};
    advance(&mut cursor); return cursor.count;
}}"
        ),
        resource_config(),
        Value::Integer(2, IntTy::Usize),
    );
}

#[test]
fn noncopy_replacement_and_escaping_exclusive_references_remain_explicit_boundaries() {
    // Overwriting a referent that still carries an obligation would drop
    // it; `replace` hands the old value back (§2.3.1, L96 ⑤).
    let overwrite = format!("{RESOURCE} fn replace(p: &mut Ticket +A) {{ *p = issue(); }}");
    let error = compile(&overwrite).unwrap_err();
    assert_eq!(
        (error.category, error.code),
        (Category::InvalidProgram, "E3002")
    );
    for source in [
        format!("{RESOURCE} fn take(p: &mut Ticket +A) -> Ticket +A {{ return *p; }}"),
        "fn escape(p: &mut i32) -> &mut i32 { return p; }".into(),
        "fn main() { let mut x = 1; let mut stored = &mut x; }".into(),
        "fn f(p: &mut void) {}".into(),
        "extern fn f(p: &mut i32);".into(),
    ] {
        assert_eq!(
            compile(&source).unwrap_err().category,
            Category::Unsupported,
            "{source}"
        );
    }
}

#[test]
fn zero_storage_copy_fields_can_be_updated_without_inventing_a_native_address() {
    parity(
        "type Empty = {}; type Outer = { empty: Empty, n: usize };
fn reset(p: &mut Outer) { p.empty = Empty {}; p.n = 2; }
fn main() -> usize {
    let mut outer = Outer { empty: Empty {}, n: 0 };
    reset(&mut outer); return outer.n;
}",
        Config::default(),
        Value::Integer(2, IntTy::Usize),
    );
}

#[test]
fn store_evaluates_the_rhs_before_writing_and_matches_native_fuel_positions() {
    let source = "type State = { n: usize };
fn next(p: &mut State) -> usize { p.n = p.n + 1; return p.n; }
fn update(p: &mut State) { (*p).n = next(p) + 1; }
fn main() -> usize {
    let mut cursor = State { n: 1 }; update(&mut cursor); return cursor.n;
}";
    let (program, output) = artifact(source, &Config::default());
    let mut completed = false;
    for fuel in 0..180 {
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
                assert_eq!(value.value, Value::Integer(3, IntTy::Usize));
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
fn exclusive_reborrows_survive_frame_growth_and_loop_iterations() {
    let mut source = "fn bump0(p: &mut usize) { *p = *p + 1; }\n".to_owned();
    for index in 1..48 {
        source.push_str(&format!(
            "fn bump{index}(p: &mut usize) {{ bump{}(p); }}\n",
            index - 1
        ));
    }
    source.push_str(
        "fn main() -> usize {
        let mut n: usize = 0; let mut i: usize = 0;
        while i < 3 { bump47(&mut n); i = i + 1; } return n;
    }",
    );
    parity(&source, Config::default(), Value::Integer(3, IntTy::Usize));
}

#[test]
fn exclusive_storage_is_outside_both_current_coq_source_profiles() {
    let source = "fn bump(p: &mut i32) { *p = *p + 1; }";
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
