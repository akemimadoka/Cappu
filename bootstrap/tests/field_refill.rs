//! B9: ordinary assignment to a non-Copy field (spec §2.3.1, L67 / L68). The
//! right-hand side is evaluated first; a still-initialized old value is then
//! cleaned up before the new value is stored in the fixed location, while a
//! field that was moved out is simply refilled. Both backends must agree on
//! the cleanup trace.
mod common;

use cappu_bootstrap::{
    compile,
    native::BuildConfig,
    runtime::{Config, HostOp, Value},
    CheckedProgram, IntTy,
};
use std::{collections::BTreeMap, process::Command};

const PRELUDE: &str = "extern fn observe(tag: usize);
class Note { pub tag: usize, drop(&mut self) { observe(self.tag); } }
fn note(tag: usize) -> Note { return Note { tag: tag }; }
fn sink(n: Note) {}
type Pair = { a: Note, b: Note };
fn pair(x: usize, y: usize) -> Pair { return Pair { a: note(x), b: note(y) }; }
";

/// Bindings must name declared externs, so tickets are bound only when the
/// source declares them.
fn config(source: &str) -> Config {
    let mut bindings = BTreeMap::from([("observe".into(), HostOp::Observe)]);
    if source.contains("extern fn issue") {
        bindings.insert("issue".into(), HostOp::Issue);
        bindings.insert("release".into(), HostOp::Consume);
    }
    Config {
        bindings,
        ..Config::default()
    }
}

fn native(program: &CheckedProgram, config: Config) -> std::process::Output {
    let output =
        common::directory("field refill").join(format!("program{}", std::env::consts::EXE_SUFFIX));
    let artifact = program
        .build_native(
            "refill.cappu",
            &output,
            &BuildConfig {
                bindings: config.bindings,
                ..BuildConfig::default()
            },
        )
        .unwrap();
    Command::new(artifact.executable).output().unwrap()
}

fn events(output: &std::process::Output) -> Vec<usize> {
    String::from_utf8_lossy(&output.stderr)
        .lines()
        .filter_map(|line| {
            line.strip_prefix("observe[")?
                .strip_suffix(']')?
                .parse()
                .ok()
        })
        .collect()
}

/// Run `body` after the prelude on both backends and compare the trace.
fn trace(body: &str, expected: &[usize]) -> String {
    let source = format!("{PRELUDE}{body}");
    let program = compile(&source).unwrap();
    let mut observed = Vec::new();
    let result = program
        .run_with_observations("main", config(&source), &mut observed)
        .unwrap();
    assert_eq!(result.value, Value::Integer(0, IntTy::Usize), "{body}");
    assert_eq!(observed, expected, "interpreter: {body}");
    let native = native(&program, config(&source));
    assert!(
        native.status.success(),
        "{body}: {}",
        String::from_utf8_lossy(&native.stderr)
    );
    assert_eq!(
        String::from_utf8_lossy(&native.stdout).trim(),
        result.to_json()
    );
    assert_eq!(events(&native), expected, "native: {body}");
    result.to_json()
}

fn rejects(body: &str, code: &str) {
    let error = compile(&format!("{PRELUDE}{body}")).unwrap_err();
    assert_eq!(error.code, code, "{body}: {error:?}");
}

#[test]
fn moved_fields_are_refilled_and_live_fields_replaced() {
    // Refill after a move: no old value is cleaned up; scope exit cleans the
    // fields in reverse declaration order.
    trace(
        "fn main() -> usize { let mut p = pair(1, 2); sink(p.a); observe(7);
         p.a = note(3); observe(8); return 0; }",
        &[1, 7, 8, 2, 3],
    );
    // Replacing a live field cleans the old value at the assignment.
    trace(
        "fn main() -> usize { let mut p = pair(1, 2); p.a = note(3); observe(7); return 0; }",
        &[1, 7, 2, 3],
    );
    // A refilled aggregate can be moved as a whole again.
    trace(
        "fn main() -> usize { let mut p = pair(1, 2); sink(p.a); p.a = note(3);
         let q = p; observe(7); return 0; }",
        &[1, 7, 2, 3],
    );
}

#[test]
fn conditional_moves_select_the_cleanup_at_run_time() {
    for (moved, expected) in [("true", [1, 7, 8, 2, 3]), ("false", [7, 1, 8, 2, 3])] {
        trace(
            &format!(
                "fn main() -> usize {{ let c = {moved}; let mut p = pair(1, 2);
                 if c {{ sink(p.a); }} observe(7); p.a = note(3); observe(8); return 0; }}"
            ),
            &expected,
        );
    }
    trace(
        "fn main() -> usize { let mut p = pair(1, 2); let mut i = 0usize;
         while i < 3 { sink(p.a); p.a = note(10 + i); i = i + 1; }
         observe(7); return 0; }",
        &[1, 10, 11, 7, 2, 12],
    );
}

#[test]
fn nested_references_options_and_destructor_owners() {
    trace(
        "type Quad = { x: Pair, y: Note };
         fn main() -> usize { let mut q = Quad { x: pair(1, 2), y: note(3) };
         sink(q.x.a); q.x.a = note(4); observe(7); q.x = pair(5, 6); observe(8); return 0; }",
        &[1, 7, 2, 4, 8, 3, 6, 5],
    );
    trace(
        "fn set(p: &mut Pair) { p.b = note(5); observe(6); }
         fn main() -> usize { let mut p = pair(1, 2); set(&mut p); observe(7); return 0; }",
        &[2, 6, 7, 5, 1],
    );
    trace(
        "type Slot = { o: Option<Note> };
         fn main() -> usize { let mut s = Slot { o: Some(note(1)) }; s.o = None; observe(7);
         s.o = Some(note(2)); observe(8); return 0; }",
        &[1, 7, 8, 2],
    );
    // A field of a complete destructor object is always initialized; the
    // destructor body runs before the remaining members at scope exit.
    trace(
        "class Holder { pub n: Note, pub m: Note, drop(&mut self) { observe(99); } }
         fn main() -> usize { let mut h = Holder { n: note(1), m: note(2) };
         h.n = note(3); observe(7); return 0; }",
        &[1, 7, 99, 2, 3],
    );
}

#[test]
fn a_trap_in_the_new_value_leaves_the_old_value_in_place() {
    let source = format!(
        "{PRELUDE}fn main() -> usize {{ let mut p = pair(1, 2); let z = 0usize;
         p.a = note(3 / z); observe(7); return 0; }}"
    );
    let program = compile(&source).unwrap();
    let mut observed = Vec::new();
    let error = program
        .run_with_observations("main", config(&source), &mut observed)
        .unwrap_err();
    assert_eq!(error.code, "E4010");
    assert!(observed.is_empty(), "{observed:?}");
    let native = native(&program, config(&source));
    assert_eq!(native.status.code(), Some(3));
    assert!(events(&native).is_empty());
}

#[test]
fn stores_into_missing_or_shared_storage_are_rejected() {
    rejects(
        "fn main() -> usize { let mut p = pair(1, 2); let q = p; p.a = note(3); return 0; }",
        "E3001",
    );
    rejects(
        "type Quad = { x: Pair, y: Note };
         fn main() -> usize { let mut q = Quad { x: pair(1, 2), y: note(3) };
         let t = q.x; q.x.a = note(4); return 0; }",
        "E3001",
    );
    // The right-hand side moves the owner before the store.
    rejects(
        "fn take(p: Pair) -> Note { return note(9); }
         fn main() -> usize { let mut p = pair(1, 2); p.a = take(p); return 0; }",
        "E3001",
    );
    rejects(
        "fn main() -> usize { let mut p = pair(1, 2); let r = &p.a; p.a = note(3); return r.tag; }",
        "E3006",
    );
    rejects(
        "fn main() -> usize { let p = pair(1, 2); p.a = note(3); return 0; }",
        "E2007",
    );
    rejects(
        "fn set(p: &Pair) { p.b = note(5); }
         fn main() -> usize { let p = pair(1, 2); set(&p); return 0; }",
        "E2007",
    );
}

const TICKETS: &str = "linear concept Live {} class Ticket {}
extern fn issue() -> Ticket +Live; extern fn release(ticket: Ticket ~Live);
type Tickets = { left: Ticket +Live, right: Ticket +Live };
";

#[test]
fn linear_fields_are_refilled_only_after_their_obligation_ends() {
    // Overwriting a live obligation would drop it (E3002).
    rejects(
        &format!(
            "{TICKETS}fn main() -> usize {{ let mut t = Tickets {{ left: issue(), right: issue() }};
             t.left = issue(); release(t.left); release(t.right); return 0; }}"
        ),
        "E3002",
    );
    let json = trace(
        &format!(
            "{TICKETS}fn main() -> usize {{ let mut t = Tickets {{ left: issue(), right: issue() }};
             release(t.left); t.left = issue(); release(t.left); release(t.right); return 0; }}"
        ),
        &[],
    );
    assert!(json.contains("\"consumed\":[0, 2, 1]"), "{json}");
}
