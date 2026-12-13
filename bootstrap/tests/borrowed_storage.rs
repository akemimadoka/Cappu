#[path = "common/mutation.rs"]
mod mutation;
use mutation::SourceMutation;

mod common;
use cappu_bootstrap::{
    compile, emit_call_coq, emit_coq,
    native::BuildConfig,
    runtime::{Config, HostOp, Outcome, Value},
    Category, IntTy,
};
use std::{collections::BTreeMap, path::PathBuf, process::Command};
const RESOURCE: &str = "linear concept Live {} class Ticket {}
extern fn issue() -> Ticket +Live; extern fn release(t: Ticket ~Live);";
const EXCHANGE: &str =
    "fn exchange(slot: &mut Ticket +Live, incoming: Ticket +Live) -> Ticket +Live
ensures ownership { return <- slot; slot <- incoming; }
{ return replace(slot, incoming); }";
fn cfg() -> Config {
    Config {
        bindings: BTreeMap::from([
            ("issue".into(), HostOp::Issue),
            ("release".into(), HostOp::Consume),
        ]),
        ..Config::default()
    }
}
fn artifact(source: &str, cfg: &Config) -> (cappu_bootstrap::CheckedProgram, PathBuf) {
    let program = compile(source).unwrap();
    let output = common::directory("borrowed storage")
        .join(format!("program{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native(
            "storage.cappu",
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
    let choices: String = cfg
        .choices
        .iter()
        .map(|bit| if *bit { '1' } else { '0' })
        .collect();
    let expected = program.run("main", cfg).unwrap();
    assert_eq!(expected.value, value);
    let actual = Command::new(output)
        .args(["--choices", &choices])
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
fn rejects(source: &str, code: &str) {
    let error = compile(source).unwrap_err();
    assert_eq!(error.category, Category::InvalidProgram, "{error:?}");
    assert_eq!(error.code, code, "{error:?}");
}

#[test]
fn direct_replace_moves_old_and_new_values_without_implicit_consumption() {
    let source = format!(
        "{RESOURCE}
fn main() -> Ticket +Live {{
let mut slot = issue(); let old = replace(&mut slot, issue()); release(old); return slot;
}}"
    );
    let result = parity(&source, cfg(), Value::Resource(1));
    assert_eq!(result.consumed, [0]);
}

#[test]
fn public_storage_routes_preserve_the_two_original_identities() {
    let source=format!("{RESOURCE} {EXCHANGE}
fn main() {{ let mut slot = issue(); let old = exchange(&mut slot, issue()); release(old); release(slot); }}");
    assert_eq!(parity(&source, cfg(), Value::Unit).consumed, [0, 1]);
}

#[test]
fn nested_fields_keep_unmentioned_storage_resources_at_their_original_paths() {
    let source = format!(
        "{RESOURCE}
type Pair = {{ slot: Ticket +Live, keep: Ticket +Live }};
type Outer = {{ tag: usize, ..Pair }};
fn install(p: &mut Outer, incoming: Ticket +Live) -> Ticket +Live
ensures ownership {{ return <- p.slot; p.Pair.slot <- incoming; }}
{{ p.tag = p.tag + 1; return replace(&mut p.slot, incoming); }}
fn main() {{
let mut p = Outer {{ tag: 0, Pair: Pair {{ slot: issue(), keep: issue() }} }};
let old = install(&mut p, issue()); release(old); release(p.keep); release(p.slot);
}}"
    );
    assert_eq!(parity(&source, cfg(), Value::Unit).consumed, [0, 1, 2]);
    let forwarded = source
        .replace_source("fn install(", &format!("{EXCHANGE}\nfn install("))
        .replace_source(
            "return replace(&mut p.slot, incoming)",
            "return exchange(&mut p.slot, incoming)",
        );
    assert_eq!(parity(&forwarded, cfg(), Value::Unit).consumed, [0, 1, 2]);
}

#[test]
fn simultaneous_routes_between_two_borrowed_roots_use_entry_snapshots() {
    let source = format!(
        "{RESOURCE}
fn rotate(a: &mut Ticket +Live, b: &mut Ticket +Live, incoming: Ticket +Live) -> Ticket +Live
ensures ownership {{ return <- b; b <- a; a <- incoming; }}
{{ return replace(b, replace(a, incoming)); }}
fn main() {{
let mut a = issue(); let mut b = issue(); let old = rotate(&mut a, &mut b, issue());
release(old); release(a); release(b);
}}"
    );
    assert_eq!(parity(&source, cfg(), Value::Unit).consumed, [1, 2, 0]);
}

#[test]
fn optional_storage_routes_cover_all_four_old_and_new_presence_traces() {
    let source=format!("{RESOURCE}
extern fn optional() -> Option<Ticket +Live>;
fn exchange_optional(p: &mut Option<Ticket +Live>, incoming: Option<Ticket +Live>) -> Option<Ticket +Live>
ensures ownership {{ return.Some <- p.Some; p.Some <- incoming.Some; }}
{{ return replace(p, incoming); }}
fn clean(value: Option<Ticket +Live>)
ensures ownership {{ consume value.Some ~Live; }}
{{ match value {{ Some(t) => {{ release(t); }}, None => {{}}, }}; }}
fn main() {{ let mut slot = optional(); let old = exchange_optional(&mut slot, optional()); clean(old); clean(slot); }}");
    for old in [false, true] {
        for new in [false, true] {
            let mut config = cfg();
            config.bindings.insert("optional".into(), HostOp::Issue);
            config.choices = vec![old, new];
            let result = parity(&source, config, Value::Unit);
            assert_eq!(result.choices_used, 2);
            assert_eq!(result.issued.len(), usize::from(old) + usize::from(new));
            assert_eq!(
                result.consumed,
                (0..result.issued.len()).collect::<Vec<_>>()
            );
        }
    }
}

#[test]
fn owned_wrappers_keep_public_return_routes_after_storage_exchange() {
    let source = format!(
        "{RESOURCE} {EXCHANGE}
type Pair = {{ old: Ticket +Live, current: Ticket +Live }};
fn wrap(a: Ticket +Live, b: Ticket +Live) -> Pair
ensures ownership {{ return.old <- a; return.current <- b; }}
{{ let mut slot = a; let old = exchange(&mut slot,b); return Pair {{ old: old, current: slot }}; }}
fn main() -> Pair {{ return wrap(issue(),issue()); }}"
    );
    let result = parity(
        &source,
        cfg(),
        Value::Record(vec![
            ("old".into(), Some(Value::Resource(0))),
            ("current".into(), Some(Value::Resource(1))),
        ]),
    );
    assert!(result.consumed.is_empty());
}

#[test]
fn exact_storage_interfaces_reject_hidden_extra_capabilities() {
    let source = format!(
        "{RESOURCE} {EXCHANGE}
linear concept Extra {{}} extern fn wide() -> Ticket +Live +Extra;
fn main() {{ let mut slot = wide(); let old = exchange(&mut slot,issue()); release(old); }}"
    );
    rejects(&source, "E2001");
    let source=format!("{RESOURCE} {EXCHANGE}
fn bad(p: &mut Ticket +Live, incoming: Ticket +Live) -> Ticket +Live {{ return exchange(p,incoming); }}");
    rejects(&source, "E2011");
}

#[test]
fn narrowed_returned_views_cannot_authorize_whole_storage_replacement() {
    let source=format!("{RESOURCE}
linear concept Extra {{}} extern fn wide() -> Ticket +Live +Extra;
fn view(p: &mut Ticket +Live) -> &mut Ticket +Live ensures borrows {{ return <- p; }} {{ return p; }}
fn main() {{ let mut slot = wide(); let p = view(&mut slot); let old = replace(p,issue()); release(old); }}");
    rejects(&source, "E2001");
}

#[test]
fn storage_contracts_reject_missing_old_routes_and_wrong_destinations() {
    for source in [
        format!("{RESOURCE} fn bad(p: &mut Ticket +Live, incoming: Ticket +Live)
ensures ownership {{ p <- incoming; }} {{ let old = replace(p,incoming); release(old); }}"),
        format!("{RESOURCE} fn bad(p: &Ticket +Live, incoming: Ticket +Live) -> Ticket +Live
ensures ownership {{ return <- p; }} {{ return incoming; }}"),
        format!("{RESOURCE} fn bad(a: &mut Ticket +Live, b: &mut Ticket +Live, incoming: Ticket +Live) -> Ticket +Live
ensures ownership {{ return <- a; a <- incoming; b <- incoming; }} {{ return replace(a,incoming); }}"),
    ] { rejects(&source,"E2009"); }
    let wrong = format!(
        "{RESOURCE}
fn bad(p: &mut Ticket +Live, incoming: Ticket +Live) -> Ticket +Live
ensures ownership {{ return <- p; p <- incoming; }}
{{ let old = replace(p,issue()); release(incoming); return old; }}"
    );
    rejects(&wrong, "E3004");
}

#[test]
fn consuming_old_storage_and_installing_new_storage_is_explicit() {
    let source = format!(
        "{RESOURCE}
fn renew(p: &mut Ticket +Live, incoming: Ticket +Live)
ensures ownership {{ consume p ~Live; p <- incoming; }}
{{ let old = replace(p,incoming); release(old); }}
fn main() {{ let mut p = issue(); renew(&mut p,issue()); release(p); }}"
    );
    assert_eq!(parity(&source, cfg(), Value::Unit).consumed, [0, 1]);
}

#[test]
fn borrowed_partial_consumption_keeps_the_old_remainder_separate_from_new_storage() {
    let source="linear concept A {} linear concept B {} class Ticket {}
extern fn issue() -> Ticket +A +B;
extern fn strip(t: Ticket ~A +B) -> Ticket +B; extern fn done(t: Ticket ~B); extern fn release(t: Ticket ~A ~B);
fn renew(p: &mut Ticket +A +B, incoming: Ticket +A +B) -> Ticket +B
ensures ownership { consume p ~A; return <- p; p <- incoming; }
{ let old = replace(p,incoming); return strip(old); }
fn main() { let mut p = issue(); let old = renew(&mut p,issue()); done(old); release(p); }";
    let config = Config {
        bindings: BTreeMap::from([
            ("issue".into(), HostOp::Issue),
            ("strip".into(), HostOp::Consume),
            ("done".into(), HostOp::Consume),
            ("release".into(), HostOp::Consume),
        ]),
        ..Config::default()
    };
    let result = parity(source, config, Value::Unit);
    assert_eq!(result.consumed, [0, 1]);
    assert_eq!(
        result.capabilities_consumed,
        [
            (0, "A".into()),
            (0, "B".into()),
            (1, "A".into()),
            (1, "B".into())
        ]
    );
}

#[test]
fn returned_reference_sources_compose_with_storage_identity_updates() {
    let source=format!("{RESOURCE}
fn install(p: &mut Ticket +Live, incoming: Ticket +Live) -> &Ticket +Live
ensures ownership {{ consume p ~Live; p <- incoming; }}
ensures borrows {{ return <- p; }}
{{ let old = replace(p,incoming); release(old); return p; }}
fn inspect(p: &Ticket +Live) -> i32 {{ return 7; }}
fn main() -> i32 {{ let mut p = issue(); let view = install(&mut p,issue()); let n = inspect(view); release(p); return n; }}");
    assert_eq!(
        parity(&source, cfg(), Value::Integer(7, IntTy::I32)).consumed,
        [0, 1]
    );
}

#[test]
fn replacing_copy_storage_needs_no_linear_route_and_user_functions_can_shadow_the_builtin() {
    parity(
        "fn set(p: &mut i32) -> i32 { return replace(p,7); }
fn main() -> i32 { let mut n = 3; let old = set(&mut n); return old+n; }",
        Config::default(),
        Value::Integer(10, IntTy::I32),
    );
    parity(
        "fn replace(a: i32,b: i32) -> i32 { return a+b; }
fn main() -> i32 { return replace(2,3); }",
        Config::default(),
        Value::Integer(5, IntTy::I32),
    );
}

#[test]
fn replace_checks_mutability_argument_order_and_discarded_old_obligations() {
    rejects("fn main() { let x = 1; let old = replace(&x,2); }", "E2001");
    rejects(
        "fn main() { let mut x = 1; let old = replace(&mut x,true); }",
        "E2001",
    );
    rejects(
        "fn main() { let mut x = 1; let old = replace(&mut x,x); }",
        "E3006",
    );
    rejects(
        &format!(
            "{RESOURCE} fn main() {{ let mut p = issue(); replace(&mut p,issue()); release(p); }}"
        ),
        "E3002",
    );
    rejects(&format!("{RESOURCE} {EXCHANGE} fn main() {{ let mut p = issue(); let old = exchange(&mut p,issue()); release(p); }}"),"E3002");
}

#[test]
fn direct_option_take_preserves_known_empty_storage_without_a_wrapper_postcondition() {
    let source = format!(
        "{RESOURCE}
fn main() {{
let mut slot = Some(issue()); let old = replace(&mut slot,None);
match old {{ Some(t) => {{ release(t); }}, None => {{}}, }};
}}"
    );
    assert_eq!(parity(&source, cfg(), Value::Unit).consumed, [0]);
}

#[test]
fn repeated_exchange_has_matching_native_and_interpreter_fuel_positions() {
    let source = format!(
        "{RESOURCE} {EXCHANGE}
fn main() {{
let mut p = issue(); let mut i: usize = 0;
while i < 2 {{ let old = exchange(&mut p,issue()); release(old); i = i+1; }}
release(p);
}}"
    );
    let (program, output) = artifact(&source, &cfg());
    let mut completed = false;
    for fuel in 0..220 {
        let mut config = cfg();
        config.fuel = fuel;
        let expected = program.run("main", config);
        let actual = Command::new(&output)
            .args(["--fuel", &fuel.to_string()])
            .output()
            .unwrap();
        match expected {
            Ok(value) => {
                assert_eq!(value.consumed, [0, 1, 2]);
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
fn native_storage_guards_use_entry_identities_after_the_slot_is_overwritten() {
    let source = format!(
        "{RESOURCE} {EXCHANGE}
fn main() {{ let mut p = issue(); let old = exchange(&mut p,issue()); release(old); release(p); }}"
    );
    let program = compile(&source).unwrap();
    let generated = program
        .emit_c11("main", &cfg().bindings, "corrupted.cappu")
        .unwrap();
    let old = generated
        .lines()
        .find(|line| line.contains(" = (*tmp"))
        .expect("old storage temporary");
    let old_name = old.split_whitespace().nth(1).unwrap();
    let assignment = generated
        .lines()
        .find(|line| line.starts_with("*tmp") && line.ends_with(" = v1;"))
        .expect("replace store");
    let corrupted = generated.replacen(assignment, &assignment.replace_source("v1", old_name), 1);
    assert_ne!(generated, corrupted);
    let dir = common::directory("borrowed storage guard");
    std::fs::write(dir.join("corrupted.c"), corrupted).unwrap();
    let output = dir.join(format!("corrupted{}", std::env::consts::EXE_SUFFIX));
    let built = Command::new(BuildConfig::default().cc)
        .args(["-std=c11", "-O2", "-Wall", "-Wextra", "-Werror"])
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
    assert!(
        String::from_utf8_lossy(&result.stderr).contains("owned input identity was not preserved")
    );
}

#[test]
fn borrowed_storage_transfers_are_outside_both_current_coq_profiles() {
    let source = format!("{RESOURCE} {EXCHANGE}");
    compile(&source).unwrap();
    assert_eq!(
        emit_coq(&source, &cfg().bindings).unwrap_err().category,
        Category::Unsupported
    );
    assert_eq!(
        emit_call_coq(&source, &cfg().bindings)
            .unwrap_err()
            .category,
        Category::Unsupported
    );
    assert_eq!(
        compile("class Handle {} fn exchange(p: &mut Handle, incoming: Handle) -> Handle { return replace(p,incoming); }")
            .unwrap_err().category,
        Category::Unsupported
    );
}
