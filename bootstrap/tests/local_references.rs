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
    let output = common::directory("local references")
        .join(format!("program{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native(
            "locals.cappu",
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
fn shared_locals_and_copies_end_at_their_last_use() {
    parity(
        "fn main() -> i32 {
    let mut x = 3; let p = &x; let q = p;
    let first = *p + *q; x = 9; return first + x;
}",
        Config::default(),
        Value::Integer(15, IntTy::I32),
    );
    rejects(
        "fn main() -> i32 { let mut x = 3; let p = &x; let q = p; x = 9; return *q; }",
        "E3006",
    );
}

#[test]
fn exclusive_local_moves_transfer_the_descriptor_and_preserve_the_owner() {
    parity(
        "fn bump(p: &mut i32) { *p = *p + 1; }
fn main() -> i32 {
    let mut x = 3; let p = &mut x; let q = p;
    bump(q); *q = *q + 1; x = x + 1; return x;
}",
        Config::default(),
        Value::Integer(6, IntTy::I32),
    );
    rejects(
        "fn main() { let mut x = 1; let p = &mut x; let q = p; *p = 2; *q = 3; }",
        "E3001",
    );
    rejects(
        "fn main() -> i32 { let mut x = 1; let p = &mut x; x = 2; return *p; }",
        "E3006",
    );
}

#[test]
fn shared_children_freeze_exclusive_parents_until_the_childs_last_use() {
    parity(
        "fn main() -> i32 {
    let mut x = 3; let parent = &mut x;
    let child = &*parent; let copy = child;
    let first = *copy; *parent = 8; return first + *parent;
}",
        Config::default(),
        Value::Integer(11, IntTy::I32),
    );
    rejects(
        "fn main() -> i32 {
    let mut x = 3; let parent = &mut x; let child = &*parent;
    *parent = 8; return *child;
}",
        "E3006",
    );
}

#[test]
fn disjoint_local_reborrows_share_the_original_parent_permission() {
    parity(
        "type Pair = { a: i32, b: i32 };
fn main() -> i32 {
    let mut pair = Pair { a: 2, b: 3 }; let parent = &mut pair;
    let left = &mut parent.a; let right = &mut parent.b;
    *left = *left + 4; *right = *right + 5;
    parent.a = parent.a + parent.b;
    return pair.a;
}",
        Config::default(),
        Value::Integer(14, IntTy::I32),
    );
    rejects(
        "type Pair = { a: i32, b: i32 };
fn main() { let mut pair = Pair { a: 2, b: 3 }; let parent = &mut pair;
let left = &mut parent.a; parent.a = 4; *left = 5; }",
        "E3006",
    );
}

#[test]
fn last_use_inside_a_statement_releases_the_owner_for_later_operands() {
    let source = format!(
        "{RESOURCE}
fn inspect(p: &Ticket +Live) -> i32 {{ return 2; }}
fn finish(n: i32, t: Ticket ~Live) -> i32 {{ release(t); return n; }}
fn main() -> i32 {{
    let t = issue(); let p = &t;
    return finish(inspect(p), t);
}}"
    );
    assert_eq!(
        parity(&source, cfg(), Value::Integer(2, IntTy::I32)).consumed,
        [0]
    );
    parity(
        "fn change(p: &mut i32) -> i32 { *p = 5; return *p; }
fn main() -> i32 { let mut x = 2; let p = &x; return *p + change(&mut x); }",
        Config::default(),
        Value::Integer(7, IntTy::I32),
    );
}

#[test]
fn evaluated_reference_arguments_remain_borrowed_until_the_call_returns() {
    rejects(
        &format!(
            "{RESOURCE}
fn observe(p: &Ticket +Live, done: void) {{}}
fn main() {{ let t = issue(); let p = &t; observe(p, release(t)); }}"
        ),
        "E3006",
    );
    rejects(
        "fn f(p: &mut i32, n: i32) {}
fn main() { let mut x = 1; let p = &mut x; f(p, x); }",
        "E3006",
    );
}

#[test]
fn branch_liveness_releases_unused_references_on_the_other_edge() {
    for flag in ["true", "false"] {
        let source = format!(
            "fn choose(flag: bool) -> i32 {{
    let mut x = 2; let p = &x;
    if flag {{ x = 7; return x; }} else {{ return *p; }}
}}
fn main() -> i32 {{ return choose({flag}); }}"
        );
        parity(
            &source,
            Config::default(),
            Value::Integer(if flag == "true" { 7 } else { 2 }, IntTy::I32),
        );
    }
    rejects(
        "fn choose(flag: bool) -> i32 {
let mut x = 2; let p = &x; if flag { x = 7; } return *p;
}",
        "E3006",
    );
}

#[test]
fn constant_and_short_circuit_dead_uses_do_not_extend_borrows() {
    parity(
        "fn main() -> i32 {
    let mut x = 1; let p = &x; let unused = &x;
    if false { let n = *p; } x = 5;
    let stop = false && (*unused == 1); return x;
}",
        Config::default(),
        Value::Integer(5, IntTy::I32),
    );
}

#[test]
fn loop_liveness_keeps_backedge_uses_and_releases_after_the_loop() {
    parity(
        "fn main() -> i32 {
    let mut x = 2; let p = &x; let mut i: usize = 0; let mut total = 0;
    while i < 3 { total = total + *p; i = i + 1; }
    x = 7; return total + x;
}",
        Config::default(),
        Value::Integer(13, IntTy::I32),
    );
    rejects(
        "fn main() {
let mut x = 2; let p = &x; let mut i: usize = 0;
while i < 3 { let n = *p; x = 4; i = i + 1; }
}",
        "E3006",
    );
    rejects(
        "fn main() { let mut x: usize = 0; let p = &x; while *p < 3 { x = x + 1; } }",
        "E3006",
    );
    let mut nested = "fn nested(flag: bool) -> i32 { let x = 2; let p = &x;".to_owned();
    for _ in 0..40 {
        nested.push_str("while flag {");
    }
    nested.push_str("let n = *p;");
    for _ in 0..40 {
        nested.push('}');
    }
    nested.push_str("return *p; } fn main() -> i32 { return nested(false); }");
    parity(&nested, Config::default(), Value::Integer(2, IntTy::I32));
}

#[test]
fn references_created_each_iteration_do_not_escape_or_accumulate_loans() {
    parity(
        "fn bump(p: &mut usize) { *p = *p + 1; }
fn main() -> usize {
    let mut x: usize = 0; let mut i: usize = 0;
    while i < 3 { let p = &mut x; bump(p); i = i + 1; }
    return x;
}",
        Config::default(),
        Value::Integer(3, IntTy::Usize),
    );
}

#[test]
fn named_resource_views_keep_original_obligations_and_block_early_consumption() {
    let source = format!(
        "{RESOURCE}
type Owned = {{ n: i32, ticket: Ticket +Live }};
fn inspect(p: &Ticket +Live) -> i32 {{ return 1; }}
fn main() -> i32 {{
    let owner = Owned {{ n: 7, ticket: issue() }};
    let p = &owner; let q = &p.ticket;
    let n = p.n + inspect(q); release(owner.ticket); return n;
}}"
    );
    assert_eq!(
        parity(&source, cfg(), Value::Integer(8, IntTy::I32)).consumed,
        [0]
    );
    rejects(
        &format!(
            "{RESOURCE}
fn inspect(p: &Ticket +Live) {{}}
fn main() {{ let t = issue(); let p = &t; release(t); inspect(p); }}"
        ),
        "E3006",
    );
    rejects(
        &format!(
            "{RESOURCE}
fn main() {{ let t = issue(); let p = &t; }}"
        ),
        "E3002",
    );
}

#[test]
fn unused_reference_locals_do_not_permanently_freeze_their_owner() {
    parity(
        "fn main() -> i32 { let mut x = 1; let unused = &mut x; x = 4; return x; }",
        Config::default(),
        Value::Integer(4, IntTy::I32),
    );
}

#[test]
fn local_shadowing_tracks_resolved_storage_and_restores_outer_bindings() {
    parity(
        "fn main() -> i32 {
    let mut x = 1; let p = &x;
    { let mut x = 3; let p = &mut x; *p = 5; }
    let before = *p; x = 7; return before + x;
}",
        Config::default(),
        Value::Integer(8, IntTy::I32),
    );
}

#[test]
fn stored_returned_and_reassignable_reference_values_remain_explicit_boundaries() {
    for source in [
        "fn main() { let x = 1; let p = Some(Some(&x)); }",
        "fn main() { let x = 1; let mut p = &x; }",
        "fn bad(p: &i32) -> &i32 { let q = p; return q; }",
        "class Bad { pub p: &mut i32 }",
        "fn main() { let p = &(1 + 2); }",
    ] {
        assert_eq!(
            compile(source).unwrap_err().category,
            Category::Unsupported,
            "{source}"
        );
    }
}

#[test]
fn local_reference_reads_and_writes_keep_native_and_interpreter_fuel_positions() {
    let source = "type Pair = { a: usize, b: usize };
fn main() -> usize {
    let mut pair = Pair { a: 1, b: 2 };
    let p = &mut pair; let q = &mut p.a; *q = *q + 3;
    let r = &p.b; let n = *r; p.b = 7; return pair.a + n;
}";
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
                assert_eq!(value.value, Value::Integer(6, IntTy::Usize));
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
fn typed_shared_views_and_descendants_preserve_transitive_parent_locks() {
    parity(
        "fn main() -> i32 {
let mut x = 3; let parent = &mut x; let view: &i32 = parent;
let before = *view; *parent = 8; return before + x;
}",
        Config::default(),
        Value::Integer(11, IntTy::I32),
    );
    rejects(
        "type Pair = { a: i32, b: i32 };
fn main() {
let mut pair = Pair { a: 1, b: 2 }; let parent = &mut pair;
let child = &mut parent.a; pair.b = 3; *child = 4;
}",
        "E3006",
    );
    rejects(
        "type Pair = { a: i32, b: i32 };
fn f(p: &mut i32, n: i32) {}
fn main() {
let mut pair = Pair { a: 1, b: 2 }; let parent = &mut pair;
f(&mut parent.a, pair.b);
}",
        "E3006",
    );
}

#[test]
fn match_edges_and_early_returns_release_only_unused_borrows() {
    for input in ["Some(())", "None"] {
        let source = format!(
            "fn choose(input: Option<void>) -> i32 {{
let mut x = 2; let p = &x;
match input {{
 Some(_) => {{ x = 7; return x; }},
 None => {{ return *p; }},
}};
}}
fn main() -> i32 {{ return choose({input}); }}"
        );
        parity(
            &source,
            Config::default(),
            Value::Integer(if input == "None" { 2 } else { 7 }, IntTy::I32),
        );
    }
    rejects(
        "fn choose(input: Option<void>) -> i32 {
let mut x = 2; let p = &x;
match input { Some(_) => { x = 7; }, None => {}, };
return *p;
}",
        "E3006",
    );
}

#[test]
fn local_borrows_are_outside_both_current_coq_source_profiles() {
    let source = "fn main() -> i32 { let x = 1; let p = &x; return *p; }";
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

const WEAK: &str = "type P = { x: i32 }; type V = { a: &P }; type H = { m: &mut P };
fn read(p: &P) -> i32 { return p.x; }
fn id(p: &mut P) -> &mut P ensures borrows { return <- p; } { return p; }
fn wrap(p: &mut P) -> V ensures borrows { return.a <- p; } { return V { a: id(p) }; }
";

#[test]
fn exclusive_values_become_shared_where_a_shared_reference_is_expected() {
    for body in [
        "let r: &P = &mut p; let s = r; return read(r) + read(s);",
        "let r: &P = id(&mut p); let s = r; return read(r) + read(s);",
        "let h = H { m: &mut p }; let r: &P = h.m; let s = r; return read(r) + read(s);",
        "let v = V { a: &mut p }; let s = v.a; return read(v.a) + read(s);",
        "let v = V { a: id(&mut p) }; let s = v.a; return read(v.a) + read(s);",
        "let h = H { m: &mut p }; let v = V { a: h.m }; let s = v.a; return read(v.a) + read(s);",
        "let v = wrap(&mut p); let s = v.a; return read(v.a) + read(s);",
        "let o: Option<&P> = Some(&mut p); match o {
            Some(q) => { let s = q; return read(q) + read(s); }, None => { return 0; } };",
    ] {
        parity(
            &format!("{WEAK}fn main() -> i32 {{ let mut p = P {{ x: 3 }}; {body} }}"),
            Config::default(),
            Value::Integer(6, IntTy::I32),
        );
    }
}

#[test]
fn weakened_references_grant_no_writes_and_keep_the_exclusive_borrow() {
    for (body, code) in [
        ("let r: &P = &mut p; r.x = 4; return read(r);", "E2007"),
        ("let r: &P = id(&mut p); r.x = 4; return read(r);", "E2007"),
        (
            "let r: &P = &mut p; let m: &mut P = r; return m.x;",
            "E2001",
        ),
        (
            "let v = V { a: &mut p }; let m = id(v.a); return m.x;",
            "E2001",
        ),
        // The place stays exclusively borrowed while the shared view lives.
        (
            "let r: &P = &mut p; let k = p.x; return k + read(r);",
            "E3006",
        ),
        ("let r: &P = &mut p; p.x = 4; return read(r);", "E3006"),
        // The source leaf is still moved into the shared view.
        (
            "let h = H { m: &mut p }; let v = V { a: h.m }; return read(h.m) + read(v.a);",
            "E3001",
        ),
    ] {
        rejects(
            &format!("{WEAK}fn main() -> i32 {{ let mut p = P {{ x: 3 }}; {body} }}"),
            code,
        );
    }
}
