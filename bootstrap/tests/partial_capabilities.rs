#[path = "common/mutation.rs"]
mod mutation;
use mutation::SourceMutation;

mod common;

use cappu_bootstrap::{
    compile,
    native::BuildConfig,
    runtime::{Config, HostOp, Outcome, Value},
    Category,
};
use std::{collections::BTreeMap, fs, path::PathBuf, process::Command};

// Declaration order intentionally differs from capability ledger order.
const PRELUDE: &str = "linear concept B {} linear concept A {} class Ticket {}
extern fn issue() -> Ticket +A +B;
extern fn optional() -> Option<Ticket +A +B>;
extern fn issue_b() -> Ticket +B;
extern fn strip(t: Ticket ~A +B) -> Ticket +B;
extern fn release(t: Ticket ~B);
extern fn shell(t: Ticket ~A ~B) -> Ticket;
extern fn clear(t: Ticket ~A ~B);";

fn config() -> Config {
    Config {
        bindings: BTreeMap::from([
            ("issue".into(), HostOp::Issue),
            ("optional".into(), HostOp::Issue),
            ("issue_b".into(), HostOp::Issue),
            ("strip".into(), HostOp::Consume),
            ("release".into(), HostOp::Consume),
            ("shell".into(), HostOp::Consume),
            ("clear".into(), HostOp::Consume),
        ]),
        ..Config::default()
    }
}
fn artifact(source: &str, cfg: &Config) -> (cappu_bootstrap::CheckedProgram, PathBuf) {
    let program = compile(source).unwrap();
    let output = common::directory("partial capabilities")
        .join(format!("program{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native(
            "partial.cappu",
            &output,
            &BuildConfig {
                bindings: cfg.bindings.clone(),
                ..BuildConfig::default()
            },
        )
        .unwrap();
    (program, output)
}
fn run_pair(
    program: &cappu_bootstrap::CheckedProgram,
    output: &std::path::Path,
    mut cfg: Config,
    bits: &str,
) -> Outcome {
    cfg.choices = bits.bytes().map(|c| c == b'1').collect();
    let expected = program.run("main", cfg).unwrap();
    let actual = Command::new(output)
        .args(["--choices", bits])
        .output()
        .unwrap();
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
fn parity(body: &str) -> Outcome {
    let cfg = config();
    let (program, output) = artifact(&format!("{PRELUDE}\n{body}"), &cfg);
    run_pair(&program, &output, cfg, "")
}
fn events(entries: &[(usize, &str)]) -> Vec<(usize, String)> {
    entries
        .iter()
        .map(|(id, cap)| (*id, (*cap).into()))
        .collect()
}
fn rejects(body: &str, code: &str) {
    let error = compile(&format!("{PRELUDE}\n{body}")).unwrap_err();
    assert_eq!(error.category, Category::InvalidProgram, "{error:?}");
    assert_eq!(error.code, code, "{error:?}");
}

#[test]
fn partial_consumption_keeps_original_identity_and_remaining_capability() {
    let result = parity("fn main() -> Ticket +B { return strip(issue()); }");
    assert_eq!(result.value, Value::Resource(0));
    assert!(result.consumed.is_empty());
    assert_eq!(result.capabilities_consumed, events(&[(0, "A")]));
    assert_eq!(
        result.issued[0]
            .capabilities
            .iter()
            .cloned()
            .collect::<Vec<_>>(),
        ["A", "B"]
    );
}

#[test]
fn sequential_steps_discharge_each_original_capability_once() {
    let result = parity(
        "fn step(t: Ticket ~A +B) -> Ticket +B { return strip(t); }
fn main() { let t = step(issue()); release(t); }",
    );
    assert_eq!(result.consumed, [0]);
    assert_eq!(result.capabilities_consumed, events(&[(0, "A"), (0, "B")]));
}

#[test]
fn capless_opaque_shells_can_be_returned_moved_or_dropped() {
    for body in [
        "fn main() -> Ticket { return shell(issue()); }",
        "fn main() { let empty = shell(issue()); let moved = empty; }",
        "type Empty = { ticket: Ticket }; fn main() -> Empty { return Empty { ticket: shell(issue()) }; }",
    ] {
        let result = parity(body);
        assert_eq!(result.consumed, [0]);
        assert_eq!(result.capabilities_consumed, events(&[(0, "A"), (0, "B")]));
    }
    rejects(
        "fn main() { let empty = shell(issue()); let moved = empty; let again = empty; }",
        "E3001",
    );
}

#[test]
fn aggregate_partial_routes_keep_independent_conditional_identities() {
    let source = format!(
        "{PRELUDE}
type Before = {{ first: Ticket +A +B, second: Option<Ticket +A +B> }};
type After = {{ optional: Option<Ticket +B>, required: Ticket +B }};
fn step(p: Before) -> After
ensures ownership {{
    consume p.first ~A; consume p.second.Some ~A;
    return.required <- p.first; return.optional.Some <- p.second.Some;
}} {{
    let first = strip(p.first);
    match p.second {{
        Some(second) => {{ return After {{ optional: Some(strip(second)), required: first }}; }},
        None => {{ return After {{ optional: None, required: first }}; }},
    }};
}}
fn main() -> After {{ return step(Before {{ first: issue(), second: optional() }}); }}"
    );
    let cfg = config();
    let (program, output) = artifact(&source, &cfg);
    for bits in ["0", "1"] {
        let result = run_pair(&program, &output, cfg.clone(), bits);
        assert!(result.consumed.is_empty());
        let expected = if bits == "1" {
            events(&[(0, "A"), (1, "A")])
        } else {
            events(&[(0, "A")])
        };
        assert_eq!(result.capabilities_consumed, expected);
        let optional = if bits == "1" {
            Value::Some(Box::new(Value::Resource(1)))
        } else {
            Value::None
        };
        assert_eq!(
            result.value,
            Value::Record(vec![
                ("optional".into(), Some(optional)),
                ("required".into(), Some(Value::Resource(0)))
            ])
        );
    }
}

#[test]
fn nested_optional_partial_steps_compose_with_conditional_cleanup() {
    let wrapper = "fn step(p: Option<Option<Ticket +A +B>>) -> Option<Option<Ticket +B>>
ensures ownership { consume p.Some.Some ~A; return.Some.Some <- p.Some.Some; } {
    match p {
        Some(inner) => { match inner {
            Some(t) => { return Some(Some(strip(t))); },
            None => { return Some(None); },
        }; },
        None => { return None; },
    };
}
fn clean(p: Option<Option<Ticket +B>>)
ensures ownership { consume p.Some.Some ~B; } {
    match p {
        Some(inner) => { match inner { Some(t) => { release(t); }, None => {}, }; },
        None => {},
    };
}";
    for input in ["Some(optional())", "None"] {
        let source = format!("{PRELUDE}\n{wrapper}\nfn main() {{ clean(step({input})); }}");
        let cfg = config();
        let (program, output) = artifact(&source, &cfg);
        for bits in if input == "None" {
            vec![""]
        } else {
            vec!["0", "1"]
        } {
            let result = run_pair(&program, &output, cfg.clone(), bits);
            assert_eq!(
                result.capabilities_consumed,
                if bits == "1" {
                    events(&[(0, "A"), (0, "B")])
                } else {
                    vec![]
                }
            );
            assert_eq!(result.consumed.len(), usize::from(bits == "1"));
        }
    }
}

#[test]
fn explicit_partial_consumption_is_equivalent_to_the_parameter_shorthand() {
    let source = "linear concept B {} linear concept A {} class Ticket {}
extern fn issue() -> Ticket +A +B;
extern fn strip(t: Ticket +A +B) -> Ticket +B
ensures ownership { consume t ~A; return <- t; };
fn main() -> Ticket +B { return strip(issue()); }";
    let cfg = Config {
        bindings: BTreeMap::from([
            ("issue".into(), HostOp::Issue),
            ("strip".into(), HostOp::Consume),
        ]),
        ..Config::default()
    };
    let (program, output) = artifact(source, &cfg);
    assert_eq!(
        run_pair(&program, &output, cfg, "").capabilities_consumed,
        events(&[(0, "A")])
    );
}

#[test]
fn preservation_cannot_be_satisfied_by_swapping_or_minting_remaining_objects() {
    rejects(
        "type Pair = { left: Ticket +B, right: Ticket +B };
fn wrong(a: Ticket ~A +B, b: Ticket ~A +B) -> Pair
ensures ownership { return.left <- a; return.right <- b; } {
    let left = strip(a); let right = strip(b);
    return Pair { left: right, right: left };
}",
        "E3004",
    );
    rejects(
        "fn wrong(t: Ticket ~A +B) -> Ticket +B { clear(t); return issue_b(); }",
        "E3004",
    );
    rejects(
        "fn wrong(t: Ticket ~A +B) -> Ticket +B { release(strip(t)); return issue_b(); }",
        "E3004",
    );
}

#[test]
fn capabilities_cannot_be_implicitly_erased_consumed_twice_or_left_unfulfilled() {
    rejects(
        "fn wrong(t: Ticket ~A +B) -> Ticket +B { return t; }",
        "E2001",
    );
    rejects(
        "fn main() { let t = issue(); let left = strip(t); let again = strip(t); release(left); release(again); }",
        "E3001",
    );
    rejects("fn main() { release(issue()); }", "E2001");
    rejects(
        "fn wrong(p: Option<Ticket +A +B>) ensures ownership { consume p.Some ~A ~B; } {
    match p { Some(t) => { let b = strip(t); }, None => {}, };
}",
        "E3002",
    );
    rejects(
        "fn wrong(p: Option<Ticket +A +B>) -> Option<Ticket +B>
ensures ownership { consume p.Some ~A; return.Some <- p.Some; } {
    match p { Some(t) => { clear(t); return Some(issue_b()); }, None => { return None; }, };
}",
        "E3004",
    );
}

#[test]
fn unreachable_partial_calls_have_types_but_no_capability_effects() {
    let result = parity(
        "fn step(t: Ticket ~A +B) -> Ticket +B {
    if false { let never = strip(t); }
    return strip(t);
}
fn main() -> Ticket +B { return step(issue()); }",
    );
    assert_eq!(result.capabilities_consumed, events(&[(0, "A")]));
}

#[test]
fn capability_ledgers_have_no_machine_word_limit_and_sort_each_step() {
    let all = (0..70).map(|n| format!(" +C{n:02}")).collect::<String>();
    let remaining = (1..70).map(|n| format!(" +C{n:02}")).collect::<String>();
    let consumed = (1..70).map(|n| format!(" ~C{n:02}")).collect::<String>();
    let mut source = String::from("class Ticket {}\n");
    for n in (0..70).rev() {
        source.push_str(&format!("linear concept C{n:02} {{}}\n"));
    }
    source.push_str(&format!(
        "extern fn issue() -> Ticket{all};
extern fn strip(t: Ticket ~C00{remaining}) -> Ticket{remaining};
extern fn release(t: Ticket{consumed});
fn main() {{ release(strip(issue())); }}"
    ));
    let cfg = Config {
        bindings: BTreeMap::from([
            ("issue".into(), HostOp::Issue),
            ("strip".into(), HostOp::Consume),
            ("release".into(), HostOp::Consume),
        ]),
        ..Config::default()
    };
    let (program, output) = artifact(&source, &cfg);
    let result = run_pair(&program, &output, cfg, "");
    assert_eq!(result.consumed, [0]);
    assert_eq!(
        result.capabilities_consumed,
        (0..70).map(|n| (0, format!("C{n:02}"))).collect::<Vec<_>>()
    );
}

#[test]
fn native_guards_reject_omitted_wrong_and_duplicate_capability_steps() {
    let source = format!("{PRELUDE}\nfn main() -> Ticket +B {{ return strip(issue()); }}");
    let c = compile(&source)
        .unwrap()
        .emit_c11("main", &config().bindings, "corrupted.cappu")
        .unwrap();
    let step =
        "cp_consume(ctx, v0.id, (const unsigned char[CP_CAP_STORAGE]){[0]=1}, line, column);";
    assert_eq!(c.matches(step).count(), 1);
    for replacement in [
        String::new(),
        step.replace_source("[0]=1", "[1]=1"),
        format!("{step}\n{step}"),
    ] {
        let dir = common::directory("partial capability fault injection");
        fs::write(
            dir.join("corrupted.c"),
            c.replace_source(step, &replacement),
        )
        .unwrap();
        let output = dir.join(format!("corrupted{}", std::env::consts::EXE_SUFFIX));
        let compiler = std::env::var_os("CC")
            .unwrap_or_else(|| if cfg!(windows) { "gcc" } else { "cc" }.into());
        let built = Command::new(compiler)
            .args(["-std=c11", "-O2", "corrupted.c", "-o"])
            .arg(output.file_name().unwrap())
            .current_dir(&dir)
            .output()
            .unwrap();
        assert!(
            built.status.success(),
            "{}",
            String::from_utf8_lossy(&built.stderr)
        );
        let actual = Command::new(output).output().unwrap();
        assert_eq!(actual.status.code(), Some(3));
        assert!(String::from_utf8_lossy(&actual.stderr).contains("E4003"));
    }
}

#[test]
fn trusted_consume_binding_still_requires_a_direct_resource_transition() {
    let source = "linear concept A {} linear concept B {} class Ticket {}
extern fn issue() -> Ticket +A +B;
extern fn strip(t: Ticket ~A +B) -> Option<Ticket +B>;
fn main() -> Option<Ticket +B> { return strip(issue()); }";
    let program = compile(source).unwrap();
    let cfg = Config {
        bindings: BTreeMap::from([
            ("issue".into(), HostOp::Issue),
            ("strip".into(), HostOp::Consume),
        ]),
        ..Config::default()
    };
    assert_eq!(program.run("main", cfg.clone()).unwrap_err().code, "E4001");
    assert_eq!(
        program
            .emit_c11("main", &cfg.bindings, "invalid.cappu")
            .unwrap_err()
            .code,
        "E4001"
    );
}
