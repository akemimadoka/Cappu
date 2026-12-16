mod common;

use cappu_bootstrap::{
    compile, emit_call_coq, emit_coq,
    native::BuildConfig,
    runtime::{Config, HostOp, Outcome, Value},
    Category,
};
use std::{collections::BTreeMap, path::PathBuf, process::Command};

fn artifact(source: &str, cfg: &Config) -> (cappu_bootstrap::CheckedProgram, PathBuf) {
    let program = compile(source).unwrap();
    let output = common::directory("shared references")
        .join(format!("program{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native(
            "shared.cappu",
            &output,
            &BuildConfig {
                bindings: cfg.bindings.clone(),
                ..BuildConfig::default()
            },
        )
        .unwrap();
    (program, output)
}
fn parity(source: &str, cfg: Config) -> Outcome {
    let (program, output) = artifact(source, &cfg);
    let expected = program.run("main", cfg).unwrap();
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
fn rejects(source: &str, code: &str) {
    let error = compile(source).unwrap_err();
    assert_eq!(error.category, Category::InvalidProgram, "{error:?}");
    assert_eq!(error.code, code, "{error:?}");
}

#[test]
fn scalar_reads_forward_shared_parameters_without_copying_the_owner() {
    let result = parity("fn read(p: &usize) -> usize { return *p; }
fn forward(p: &usize) -> usize { return read(p) + read(p); }
fn main() -> usize { let mut x: usize = 7; let first = forward(&x); x = 9; return first + read(&x); }",
        Config::default());
    assert_eq!(
        result.value,
        Value::Integer(23, cappu_bootstrap::IntTy::Usize)
    );
}

#[test]
fn exact_record_references_use_real_embedded_subobject_layouts() {
    let result = parity(
        "type Point = { x: i32, y: i32 };
type Same = { x: i32, y: i32 };
type Outer = { tag: u32, ..Point, end: usize };
fn sum(p: &Point) -> i32 { return p.x + (*p).y; }
fn main() -> i32 {
    let outer = Outer { tag: 3, Point: Point { x: 11, y: 17 }, end: 5 };
    let same = Same { x: 2, y: 4 };
    return sum(&outer.Point) + sum(&same);
}",
        Config::default(),
    );
    assert_eq!(
        result.value,
        Value::Integer(34, cappu_bootstrap::IntTy::I32)
    );
}

#[test]
fn field_reborrows_keep_the_original_storage_and_read_copy_fields_only() {
    let result = parity(
        "type Pair = { left: usize, right: usize };
fn read(p: &usize) -> usize { return *p; }
fn sum(p: &Pair) -> usize { return read(&p.left) + read(&(*p).right); }
fn main() -> usize { let pair = Pair { left: 5, right: 8 }; return sum(&pair); }",
        Config::default(),
    );
    assert_eq!(
        result.value,
        Value::Integer(13, cappu_bootstrap::IntTy::Usize)
    );
}

#[test]
fn borrowed_reads_of_copy_structures_and_options_preserve_values() {
    let result = parity(
        "type Pair = { a: i32, b: i32 };
fn copy(p: &Pair) -> Pair { return *p; }
fn maybe(p: &Option<i32>) -> i32 { match *p { Some(x) => { return x; }, None => { return 0; }, }; }
fn main() -> i32 {
    let pair = Pair { a: 2, b: 3 };
    let copied = copy(&pair);
    let some = Some(9);
    let none: Option<i32> = None;
    return copied.a + copied.b + maybe(&some) + maybe(&none);
}",
        Config::default(),
    );
    assert_eq!(
        result.value,
        Value::Integer(14, cappu_bootstrap::IntTy::I32)
    );
}

#[test]
fn reordered_fields_and_capability_names_do_not_become_exact_references() {
    rejects(
        "type XY = { x: i32, y: i32 }; type YX = { y: i32, x: i32 };
fn read(p: &XY) -> i32 { return p.x; }
fn main() -> i32 { let value = YX { y: 1, x: 2 }; return read(&value); }",
        "E2001",
    );
    rejects("linear concept A {} fn wrong(p: &A) {}", "E1003");
    rejects("fn wrong(p: i32) -> i32 { return *p; }", "E2001");
}

#[test]
fn one_owner_can_satisfy_multiple_readonly_capability_requirements() {
    let cfg = Config {
        bindings: BTreeMap::from([
            ("issue".into(), HostOp::Issue),
            ("release".into(), HostOp::Consume),
        ]),
        ..Config::default()
    };
    let result = parity(
        "linear concept A {} linear concept B {} class Ticket {}
extern fn issue() -> Ticket +A +B; extern fn release(t: Ticket ~A ~B);
fn inspect(a: &Ticket +A, b: &Ticket +B) -> i32 { return 6; }
fn main() -> i32 { let t = issue(); let n = inspect(&t, &t); release(t); return n; }",
        cfg,
    );
    assert_eq!(result.consumed, [0]);
    assert_eq!(
        result.capabilities_consumed,
        [(0, "A".into()), (0, "B".into())]
    );
}

#[test]
fn shared_resource_records_allow_copy_reads_and_reborrows_without_owning_the_ticket() {
    let result = parity(
        &format!(
            "{RESOURCE}
type Owned = {{ count: usize, ticket: Ticket +A }};
fn inspect(p: &Ticket +A) -> usize {{ return 1; }}
fn read(p: &Owned) -> usize {{ return p.count + inspect(&p.ticket); }}
fn main() -> usize {{
    let value = Owned {{ count: 8, ticket: issue() }};
    let count = read(&value);
    release(value.ticket);
    return count;
}}"
        ),
        resource_config(),
    );
    assert_eq!(
        result.value,
        Value::Integer(9, cappu_bootstrap::IntTy::Usize)
    );
    assert_eq!(result.consumed, [0]);
    rejects(
        &format!(
            "{RESOURCE}
type Owned = {{ ticket: Ticket +A }};
fn steal(p: &Owned) -> Ticket +A {{ return p.ticket; }}"
        ),
        "E3005",
    );
    rejects(
        &format!(
            "{RESOURCE}
linear concept B {{}}
fn inspect(p: &Ticket +A +B) {{}}
fn main() {{ let t = issue(); inspect(&t); release(t); }}"
        ),
        "E2001",
    );
}

#[test]
fn initialized_siblings_remain_borrowable_after_a_partial_move() {
    let result = parity(
        &format!(
            "{RESOURCE}
type Pair = {{ left: Ticket +A, right: Ticket +A, count: usize }};
fn inspect(p: &Ticket +A, n: &usize) -> usize {{ return *n; }}
fn main() -> usize {{
    let pair = Pair {{ left: issue(), right: issue(), count: 7 }};
    release(pair.left);
    let count = inspect(&pair.right, &pair.count);
    release(pair.right);
    return count;
}}"
        ),
        resource_config(),
    );
    assert_eq!(
        result.value,
        Value::Integer(7, cappu_bootstrap::IntTy::Usize)
    );
    assert_eq!(result.consumed, [0, 1]);
}

#[test]
fn references_survive_frame_growth_and_repeated_calls_without_stale_slot_identity() {
    let mut source = "fn read0(p: &usize) -> usize { return *p; }\n".to_owned();
    for index in 1..48 {
        source.push_str(&format!(
            "fn read{index}(p: &usize) -> usize {{ return read{}(p); }}\n",
            index - 1
        ));
    }
    source.push_str(
        "fn main() -> usize {
        let mut count: usize = 1;
        let mut total: usize = 0;
        while count < 4 { total = total + read47(&count); count = count + 1; }
        return total;
    }",
    );
    let result = parity(&source, Config::default());
    assert_eq!(
        result.value,
        Value::Integer(6, cappu_bootstrap::IntTy::Usize)
    );
}

#[test]
fn a_later_argument_cannot_move_a_place_borrowed_by_an_earlier_argument() {
    rejects(
        &format!(
            "{RESOURCE}
fn observe(p: &Ticket +A, done: void) {{}}
fn main() {{ let t = issue(); observe(&t, release(t)); }}"
        ),
        "E3006",
    );
    rejects(
        &format!(
            "{RESOURCE}
type Pair = {{ left: Ticket +A, right: Ticket +A }};
fn observe(p: &Ticket +A, pair: Pair)
ensures ownership {{ consume pair.left ~A; consume pair.right ~A; }}
{{ release(pair.left); release(pair.right); }}
fn main() {{ let pair = Pair {{ left: issue(), right: issue() }}; observe(&pair.left, pair); }}"
        ),
        "E3006",
    );
}

#[test]
fn disjoint_fields_can_move_and_inner_calls_end_their_own_borrows() {
    let result = parity(
        &format!(
            "{RESOURCE}
type Pair = {{ left: Ticket +A, right: Ticket +A }};
fn inspect(p: &Ticket +A) -> i32 {{ return 1; }}
fn observe(p: &Ticket +A, t: Ticket ~A) {{ release(t); }}
fn finish(n: i32, t: Ticket ~A) {{ release(t); }}
fn main() {{
    let pair = Pair {{ left: issue(), right: issue() }};
    observe(&pair.left, pair.right);
    finish(inspect(&pair.left), pair.left);
}}"
        ),
        resource_config(),
    );
    assert_eq!(result.consumed, [1, 0]);
}

#[test]
fn borrowing_never_moves_linear_payloads_or_repairs_uninitialized_places() {
    rejects(
        &format!(
            "{RESOURCE}
fn steal(p: &Ticket +A) -> Ticket +A {{ return *p; }}"
        ),
        "E3005",
    );
    rejects(
        &format!(
            "{RESOURCE}
fn inspect(p: &Ticket +A) {{}}
fn main() {{ let t = issue(); release(t); inspect(&t); }}"
        ),
        "E3001",
    );
    rejects(&format!("{RESOURCE}
type Pair = {{ left: Ticket +A, right: Ticket +A }};
fn inspect(p: &Pair) {{}}
fn main() {{ let p = Pair {{ left: issue(), right: issue() }}; release(p.left); inspect(&p); release(p.right); }}"), "E3001");
}

#[test]
fn unimplemented_reference_storage_forms_have_a_distinct_category() {
    for source in [
        "fn escape(p: &i32) -> &i32 { return p; }",
        "fn main() { let x = 1; let mut p = &x; }",
        "class Bad { pub value: &i32 } fn main() {}",
        "fn main() { let x = 1; let p = Some(Some(&x)); }",
        "fn read(p: &i32) -> i32 { return *p; } fn main() -> i32 { return read(&(1 + 2)); }",
        "fn f(p: &mut i32) { let mut stored = p; }",
        "type Empty = {}; fn f(p: &Empty) {}",
    ] {
        assert_eq!(
            compile(source).unwrap_err().category,
            Category::Unsupported,
            "{source}"
        );
    }
}

#[test]
fn references_keep_zero_storage_fields_logical_without_borrowing_their_address() {
    let result = parity(
        "type Empty = {}; type Outer = { n: i32, empty: Empty };
fn read(p: &Outer) -> Empty { return p.empty; }
fn main() -> Empty { let x = Outer { n: 3, empty: Empty {} }; return read(&x); }",
        Config::default(),
    );
    assert_eq!(result.value, Value::Record(vec![]));
}

#[test]
fn every_reference_expression_preserves_interpreter_and_native_fuel_positions() {
    let source = "type Point = { x: usize, y: usize };
fn read(p: &usize) -> usize { return *p; }
fn sum(p: &Point) -> usize { return read(&(*p).x) + p.y; }
fn main() -> usize { let p = Point { x: 2, y: 3 }; return sum(&p); }";
    let cfg = Config::default();
    let (program, output) = artifact(source, &cfg);
    let mut succeeded = false;
    for fuel in 0..100 {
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
                assert!(
                    actual.status.success(),
                    "{}",
                    String::from_utf8_lossy(&actual.stderr)
                );
                assert_eq!(
                    String::from_utf8(actual.stdout).unwrap().trim(),
                    value.to_json()
                );
                succeeded = true;
                break;
            }
            Err(error) => {
                assert_eq!(error.code, "E4004");
                assert_eq!(actual.status.code(), Some(3));
                let expected = format!(":{}:{}: error[E4004]", error.span.line, error.span.column);
                assert!(String::from_utf8_lossy(&actual.stderr).contains(&expected));
            }
        }
    }
    assert!(succeeded);
}

#[test]
fn borrowed_storage_is_an_explicit_boundary_of_both_current_coq_profiles() {
    let source = "type Point = { x: i32 }; fn read(p: &Point) -> i32 { return p.x; }";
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
