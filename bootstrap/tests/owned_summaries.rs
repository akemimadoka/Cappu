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

const PRELUDE: &str = "linear concept Live {} class Ticket {}
extern fn issue() -> Ticket +Live; extern fn release(ticket: Ticket ~Live);";
const PAIR: &str = "struct Pair { left: Ticket +Live, right: Ticket +Live }";

fn directory() -> PathBuf {
    static NEXT: AtomicUsize = AtomicUsize::new(0);
    let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../build/owned summaries")
        .join(format!(
            "{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
    fs::create_dir_all(&dir).unwrap();
    fs::canonicalize(dir).unwrap()
}
fn config() -> Config {
    Config {
        bindings: BTreeMap::from([
            ("issue".into(), HostOp::Issue),
            ("release".into(), HostOp::Consume),
        ]),
        ..Config::default()
    }
}
fn artifact(source: &str, config: &Config) -> (cappu_bootstrap::CheckedProgram, PathBuf) {
    let program = compile(source).unwrap();
    let output = directory().join(format!("program{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native(
            "summaries.cappu",
            &output,
            &BuildConfig {
                bindings: config.bindings.clone(),
                ..BuildConfig::default()
            },
        )
        .unwrap();
    (program, output)
}
fn parity(source: &str) -> cappu_bootstrap::runtime::Outcome {
    let cfg = config();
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
fn rejects(body: &str, code: &str) {
    let error = compile(&format!("{PRELUDE}\n{body}")).unwrap_err();
    assert_eq!(error.category, Category::InvalidProgram, "{error:?}");
    assert_eq!(error.code, code, "{error:?}");
}

#[test]
fn aggregate_calls_compose_consumption_and_exact_original_identity_routes() {
    let result = parity(include_str!("../examples/owned_aggregates.cappu"));
    assert_eq!(result.consumed, [0, 2]);
    assert_eq!(result.issued.len(), 4);
    assert!(result
        .to_json()
        .contains("\"value\":{\"left\":{\"resource\":1},\"right\":{\"resource\":3}}"));
}

#[test]
fn explicit_host_consumption_uses_the_normalized_public_contract() {
    let source = "linear concept Live {} class Ticket {}
extern fn issue() -> Ticket +Live;
extern fn release(t: Ticket +Live) ensures ownership { consume t ~Live; };
fn main() { release(issue()); }";
    assert_eq!(parity(source).consumed, [0]);
}

#[test]
fn same_type_inputs_cannot_swap_routes_or_replace_an_original() {
    let prefix = format!(
        "{PAIR}
fn combine(a: Ticket +Live, b: Ticket +Live) -> Pair
 ensures ownership {{ return.left <- a; return.right <- b; }}"
    );
    rejects(
        &format!("{prefix} {{ return Pair {{ left: b, right: a }}; }}"),
        "E3004",
    );
    rejects(
        &format!("{prefix} {{ release(a); return Pair {{ left: issue(), right: b }}; }}"),
        "E3004",
    );
    rejects(
        &format!("{prefix} {{ release(b); return Pair {{ left: a, right: issue() }}; }}"),
        "E3004",
    );
    rejects(&format!("{PAIR} fn combine(a: Ticket +Live, b: Ticket +Live) -> Pair {{ return Pair {{ left: a, right: b }}; }}"), "E2009");
}

#[test]
fn nested_optional_aggregate_cleanup_joins_absence_and_consumption() {
    let source = format!("{PRELUDE} {PAIR}
fn clean(value: Option<Option<Pair>>) ensures ownership {{
 consume value.Some.Some.left ~Live; consume value.Some.Some.right ~Live;
}} {{
 match value {{ Some(inner) => {{ match inner {{ Some(pair) => {{ release(pair.right); release(pair.left); }}, None => {{}}, }} }}, None => {{}}, }}
}}
fn main() {{ clean(None); clean(Some(None)); clean(Some(Some(Pair {{ left: issue(), right: issue() }}))); }}");
    assert_eq!(parity(&source).consumed, [1, 0]);
    rejects(
        &source
            .strip_prefix(PRELUDE)
            .unwrap()
            .replace("release(pair.left);", "pair.left;"),
        "E3002",
    );
}

#[test]
fn consumption_of_one_field_does_not_discharge_another_fields_obligation() {
    rejects(
        &format!(
            "{PAIR}
fn wrong(pair: Pair) ensures ownership {{ consume pair.left ~Live; consume pair.right ~Live; }}
{{ release(pair.left); pair.right; }}"
        ),
        "E3002",
    );
    rejects(&format!("{PAIR}
fn wrong(pair: Pair) -> Ticket +Live ensures ownership {{ consume pair.left ~Live; return <- pair.right; }}
{{ return pair.left; }}"), "E3002");
}

#[test]
fn conflicting_unknown_and_aliased_paths_are_signature_errors() {
    for summary in [
        "return.left <- pair.left; return.right <- pair.left;",
        "return.left <- pair.left; return.left <- pair.right;",
        "return.left <- pair.missing; return.right <- pair.right;",
        "return.left <- missing.left; return.right <- pair.right;",
        "consume pair.left ~Other; return.right <- pair.right;",
        "consume pair.left ~Live; consume pair.left ~Live; return.right <- pair.right;",
        "return.left <- pair.left;",
    ] {
        rejects(&format!("{PAIR} fn bad(pair: Pair) -> Pair ensures ownership {{ {summary} }} {{ return pair; }}"), "E2009");
    }
    rejects("struct Base { item: Ticket +Live } struct Outer { ..Base }
fn bad(value: Outer) ensures ownership { consume value.item ~Live; consume value.Base.item ~Live; } {}", "E2009");
    rejects("struct Data { count: usize } fn bad(value: Data) ensures ownership { consume value.count ~Live; } {}", "E2009");
}

#[test]
fn embedded_paths_and_multiple_capabilities_keep_one_original_identity() {
    let source = "linear concept Live {} linear concept Reserved {} class Ticket {}
extern fn issue() -> Ticket +Live +Reserved; extern fn release(t: Ticket ~Live ~Reserved);
struct Base { item: Ticket +Live +Reserved } struct Outer { ..Base }
fn take(value: Outer) -> Ticket +Live +Reserved ensures ownership { return <- value.item; }
{ return value.Base.item; }
fn main() { release(take(Outer { Base: Base { item: issue() } })); }";
    assert_eq!(parity(source).consumed, [0]);
    rejects(
        "struct Box { item: Ticket +Live }
fn wrong(value: Box) -> Ticket ensures ownership { return <- value.item; } {}",
        "E2009",
    );
}

#[test]
fn independent_optional_routes_run_every_presence_combination() {
    let source = "linear concept Live {} class Ticket {}
extern fn acquire() -> Option<Ticket +Live>; extern fn release(t: Ticket ~Live);
struct Pair { left: Option<Ticket +Live>, right: Option<Ticket +Live> }
fn combine(a: Option<Ticket +Live>, b: Option<Ticket +Live>) -> Pair
ensures ownership { return.left.Some <- a.Some; return.right.Some <- b.Some; }
{ return Pair { left: a, right: b }; }
fn clean(p: Option<Ticket +Live>) ensures ownership { consume p.Some ~Live; }
{ match p { Some(t) => { release(t); }, None => {}, } }
fn main() -> Option<Ticket +Live> { let pair = combine(acquire(), acquire()); clean(pair.left); return pair.right; }";
    let cfg = Config {
        bindings: BTreeMap::from([
            ("acquire".into(), HostOp::Issue),
            ("release".into(), HostOp::Consume),
        ]),
        ..Config::default()
    };
    let (program, output) = artifact(source, &cfg);
    for bits in ["00", "01", "10", "11"] {
        let expected = program
            .run(
                "main",
                Config {
                    choices: bits.chars().map(|c| c == '1').collect(),
                    ..cfg.clone()
                },
            )
            .unwrap();
        let actual = Command::new(&output)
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
        assert_eq!(
            expected.issued.len(),
            bits.bytes().filter(|c| *c == b'1').count()
        );
        assert_eq!(expected.consumed.len(), usize::from(bits.starts_with('1')));
    }
}

#[test]
fn absent_inputs_do_not_force_absent_outputs_or_reveal_private_tags() {
    let source = format!("{PRELUDE}
struct Box {{ pending: Option<Ticket +Live> }}
fn refill(value: Box) -> Box ensures ownership {{ return.pending.Some <- value.pending.Some; }}
{{ match value.pending {{ Some(t) => {{ return Box {{ pending: Some(t) }}; }}, None => {{ return Box {{ pending: Some(issue()) }}; }}, }} }}
fn main() {{ let output = refill(Box {{ pending: None }});
 match output.pending {{ Some(t) => {{ release(t); }}, None => {{}}, }} }}");
    assert_eq!(parity(&source).consumed, [0]);
    rejects(
        &source
            .strip_prefix(PRELUDE)
            .unwrap()
            .replace("Some(t) => { release(t); }, None => {},", "None => {},"),
        "E2004",
    );
    let present = source
        .replace(
            "refill(Box { pending: None })",
            "refill(Box { pending: Some(issue()) })",
        )
        .replace(
            "Some(t) => { release(t); }, None => {},",
            "Some(t) => { release(t); },",
        );
    assert_eq!(parity(&present).consumed, [0]);
}

#[test]
fn incompatible_or_disappearing_return_paths_are_rejected() {
    rejects(
        "fn wrong(t: Ticket +Live) -> Option<Ticket +Live>
ensures ownership { return.Some <- t; } { release(t); return None; }",
        "E3004",
    );
    rejects(
        "linear concept Extra {} fn wrong(t: Ticket +Live) -> Ticket +Live +Extra
ensures ownership { return <- t; } {}",
        "E2009",
    );
    rejects(
        "fn wrong(t: Ticket ~Live) -> Ticket +Live ensures ownership { return <- t; } {}",
        "E2009",
    );
}

#[test]
fn explicit_summaries_are_a_coq_scope_boundary_and_partial_transitions_are_pending() {
    let source = include_str!("../examples/owned_aggregates.cappu");
    assert_eq!(
        emit_coq(source, &config().bindings).unwrap_err().category,
        Category::Unsupported
    );
    let partial = "linear concept A {} linear concept B {} class Ticket {}
fn step(t: Ticket ~A +B) -> Ticket +B ensures ownership { return <- t; } {}";
    assert_eq!(
        compile(partial).unwrap_err().category,
        Category::Unsupported
    );
}

#[test]
fn finite_summary_limit_rejects_shared_linear_graphs_before_expansion() {
    let mut source = format!("{PRELUDE} struct T0 {{ item: Ticket +Live }}\n");
    for index in 1..55 {
        source.push_str(&format!(
            "struct T{index} {{ left: T{}, right: T{} }}\n",
            index - 1,
            index - 1
        ));
    }
    source.push_str("fn relay(value: T54) -> T54 { return value; }");
    let error = compile(&source).unwrap_err();
    assert_eq!(error.category, Category::Unsupported);
    assert!(error.message.contains("256"));
}

#[test]
fn native_contract_guards_detect_wrong_positions_even_when_total_ownership_balances() {
    let source = format!("{PRELUDE} {PAIR}
fn pair(a: Ticket +Live, b: Ticket +Live) -> Pair ensures ownership {{ return.left <- a; return.right <- b; }}
{{ return Pair {{ left: a, right: b }}; }}
fn main() -> Pair {{ return pair(issue(), issue()); }}");
    let program = compile(&source).unwrap();
    let c = program
        .emit_c11("main", &config().bindings, "corrupted.cappu")
        .unwrap();
    // Corrupt only the returned payload after normal checked lowering. Equal
    // resource counts must not hide the swapped identity-to-position relation.
    let swapped = c.replace(".f0 = v0, .f1 = v1", ".f0 = v1, .f1 = v0");
    assert_ne!(c, swapped, "locate the emitted checked constructor");
    let dir = directory();
    let input = dir.join("corrupted.c");
    let output = dir.join(format!("corrupted{}", std::env::consts::EXE_SUFFIX));
    fs::write(&input, swapped).unwrap();
    let compiler =
        std::env::var_os("CC").unwrap_or_else(|| if cfg!(windows) { "gcc" } else { "cc" }.into());
    let built = Command::new(compiler)
        .args(["-std=c11", "-O2"])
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
    assert!(String::from_utf8_lossy(&result.stderr).contains("E4003"));
}
