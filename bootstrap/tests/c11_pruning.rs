//! The C11 backend emits only functions that the generated program can reach.
mod common;

use cappu_bootstrap::{compile, native::BuildConfig};
use std::{collections::BTreeMap, process::Command};

fn emit(source: &str) -> String {
    compile(source)
        .unwrap()
        .emit_c11("main", &BTreeMap::new(), "pruning.cappu")
        .unwrap()
}

fn run_native(source: &str, name: &str) -> String {
    let output = common::directory(name).join(format!("program{}", std::env::consts::EXE_SUFFIX));
    let artifact = compile(source)
        .unwrap()
        .build_native("pruning.cappu", &output, &BuildConfig::default())
        .unwrap();
    let run = Command::new(artifact.executable).output().unwrap();
    assert!(run.status.success(), "{run:?}");
    String::from_utf8(run.stdout).unwrap()
}

#[test]
fn unreachable_functions_are_not_emitted() {
    let source = "fn unused() -> u32 { return 7; }
fn leaf() -> u32 { return 1; }
fn also_unused() -> u32 { return unused(); }
fn middle() -> u32 { return leaf() + 1; }
fn main() -> u32 { return middle(); }";
    let c = emit(source);
    for kept in ["middle", "leaf", "main"] {
        assert!(
            c.contains(&format!("/* Cappu function {kept} */")),
            "{kept} missing"
        );
    }
    for dropped in ["unused", "also_unused"] {
        assert!(
            !c.contains(&format!("/* Cappu function {dropped} */")),
            "{dropped} emitted"
        );
    }
    assert!(run_native(source, "c11 pruning calls").contains("\"value\":2"));
}

#[test]
fn functions_called_only_from_destructors_are_kept() {
    // `release` is named only by Inner's destructor, which runs through a
    // cleanup helper rather than a direct call in any reachable body.
    let source = "class Inner { drop(&mut self) { release(); } }
class Outer { child: Inner }
fn release() { let _x: u32 = 1; }
fn never() { release(); }
fn discard<T: allow drop>(value: T) {}
fn main() -> u32 { discard(Outer { child: Inner {} }); return 3; }";
    let c = emit(source);
    assert!(c.contains("/* Cappu function release */"));
    assert!(!c.contains("/* Cappu function never */"));
    assert!(run_native(source, "c11 pruning destructors").contains("\"value\":3"));
}

#[test]
fn pruning_keeps_the_interpreted_result() {
    let source = "fn twice(x: u32) -> u32 { return x * 2; }
fn spare(x: u32) -> u32 { return twice(x) + twice(x); }
fn main() -> u32 { let mut i: u32 = 0; let mut sum: u32 = 0;
    while i < 5 { sum = sum + twice(i); i = i + 1; } return sum; }";
    let c = emit(source);
    assert!(!c.contains("/* Cappu function spare */"));
    assert!(run_native(source, "c11 pruning loop").contains("\"value\":20"));
}
