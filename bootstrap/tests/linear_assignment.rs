//! Whole-local assignment of linear storage: the replacement is accepted
//! when the old value carries no live obligation, and E3002 otherwise.
mod common;

use cappu_bootstrap::{
    compile,
    native::BuildConfig,
    runtime::{Config, HostOp, Value},
    Category, IntTy,
};
use std::{collections::BTreeMap, process::Command};

const RESOURCE: &str = "linear concept Live {}
class Ticket {}
extern fn issue() -> Ticket +Live;
extern fn release(t: Ticket ~Live);
";

fn config(choices: &[bool]) -> Config {
    Config {
        bindings: BTreeMap::from([
            ("issue".into(), HostOp::Issue),
            ("release".into(), HostOp::Consume),
            ("maybe".into(), HostOp::Issue),
        ]),
        choices: choices.to_vec(),
        ..Config::default()
    }
}

/// Interpreter and the actual native binary agree on every choice trace.
fn parity(body: &str, traces: &[&[bool]]) -> Vec<Value> {
    let source = format!("{RESOURCE}{body}");
    let program = compile(&source).unwrap();
    let binary = common::directory("linear assignment")
        .join(format!("program{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native(
            "assign.cappu",
            &binary,
            &BuildConfig {
                bindings: config(&[]).bindings,
                ..BuildConfig::default()
            },
        )
        .unwrap();
    traces
        .iter()
        .map(|choices| {
            let expected = program.run("main", config(choices)).unwrap();
            let bits: String = choices.iter().map(|b| if *b { '1' } else { '0' }).collect();
            let native = Command::new(&binary)
                .args(["--choices", &bits])
                .output()
                .unwrap();
            assert!(native.status.success(), "{native:?}");
            assert_eq!(
                String::from_utf8_lossy(&native.stdout).trim(),
                expected.to_json()
            );
            assert_eq!(expected.consumed.len(), expected.issued.len());
            expected.value
        })
        .collect()
}

fn rejects(body: &str, category: Category, code: &str) {
    let Err(error) = compile(&format!("{RESOURCE}{body}")) else {
        panic!("accepted {body}");
    };
    assert_eq!((error.category, error.code), (category, code), "{error:?}");
}

#[test]
fn an_empty_or_consumed_linear_slot_can_be_reassigned() {
    let values = parity(
        "extern fn maybe() -> Option<Ticket +Live>;
fn main() -> u32 {
    let mut count: u32 = 0;
    let mut slot: Option<Ticket +Live> = None;
    slot = Some(issue());
    match slot { Some(t) => { release(t); count = count + 1; }, None => {} };
    slot = maybe();
    match slot { Some(t) => { release(t); count = count + 1; }, None => {} };
    let mut ticket = issue();
    release(ticket);
    ticket = issue();
    release(ticket);
    let mut round: u32 = 0;
    let mut held: Option<Ticket +Live> = None;
    while round < 3 {
        held = Some(issue());
        match held { Some(t) => { release(t); count = count + 1; }, None => {} };
        held = None;
        round = round + 1;
    }
    match held { Some(t) => { release(t); count = count + 10; }, None => {} };
    return count;
}",
        &[&[false], &[true]],
    );
    assert_eq!(
        values,
        vec![Value::Integer(4, IntTy::U32), Value::Integer(5, IntTy::U32)]
    );
}

#[test]
fn overwriting_a_live_obligation_is_rejected_as_a_leak() {
    for body in [
        "fn main() { let mut o = Some(issue()); o = None; match o { Some(t) => { release(t); }, None => {} }; }",
        "fn main() { let mut t = issue(); t = issue(); release(t); }",
        // On the path where `maybe` issued a ticket, it is overwritten.
        "extern fn maybe() -> Option<Ticket +Live>; fn main() { let mut o: Option<Ticket +Live> = maybe(); o = Some(issue()); match o { Some(t) => { release(t); }, None => {} }; }",
        // The second iteration overwrites the first ticket.
        "fn main() { let mut o: Option<Ticket +Live> = None; let mut i: u32 = 0; while i < 2 { o = Some(issue()); i = i + 1; } match o { Some(t) => { release(t); }, None => {} }; }",
    ] {
        rejects(body, Category::InvalidProgram, "E3002");
    }
}
