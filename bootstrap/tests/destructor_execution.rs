mod common;

use cappu_bootstrap::{
    compile,
    native::BuildConfig,
    runtime::{Config, HostOp, Value},
    CheckedProgram, IntTy,
};
use std::{collections::BTreeMap, path::Path, process::Command};

fn observer() -> Config {
    Config {
        bindings: BTreeMap::from([("observe".into(), HostOp::Observe)]),
        ..Config::default()
    }
}

fn native(program: &CheckedProgram, fuel: usize) -> std::process::Output {
    let output = common::directory("destructor replay")
        .join(format!("program{}", std::env::consts::EXE_SUFFIX));
    let artifact = program
        .build_native(
            "destructor.cappu",
            &output,
            &BuildConfig {
                bindings: observer().bindings,
                ..BuildConfig::default()
            },
        )
        .unwrap();
    Command::new(artifact.executable)
        .args(["--fuel", &fuel.to_string()])
        .output()
        .unwrap()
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
fn run(source: &str, value: Value, expected_events: &[usize]) {
    let program = compile(source).unwrap();
    let config = observer();
    let native = native(&program, config.fuel);
    let mut actual_events = Vec::new();
    let result = program
        .run_with_observations("main", config, &mut actual_events)
        .unwrap();
    assert_eq!(result.value, value);
    assert_eq!(actual_events, expected_events);
    assert!(
        native.status.success(),
        "{}",
        String::from_utf8_lossy(&native.stderr)
    );
    assert_eq!(
        String::from_utf8_lossy(&native.stdout).trim(),
        result.to_json()
    );
    assert_eq!(events(&native), expected_events);
}

fn trap(source: &str, fuel: usize, code: &str, expected_events: &[usize]) {
    let program = compile(source).unwrap();
    let native = native(&program, fuel);
    let mut actual_events = Vec::new();
    let error = program
        .run_with_observations("main", Config { fuel, ..observer() }, &mut actual_events)
        .unwrap_err();
    assert_eq!(error.code, code, "{error:?}");
    assert_eq!(actual_events, expected_events);
    assert_eq!(native.status.code(), Some(3));
    assert!(native.stdout.is_empty());
    let diagnostic = format!(":{}:{}: error[{code}]:", error.span.line, error.span.column);
    let stderr = String::from_utf8_lossy(&native.stderr);
    assert!(stderr.contains(&diagnostic), "{stderr}");
    assert_eq!(events(&native), expected_events);
}

fn fixture(name: &str) -> String {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/planned/destruction");
    std::fs::read_to_string(root.join(format!("{name}.cappu"))).unwrap()
}

#[test]
fn original_normal_exit_fixtures_execute_with_expected_destructor_order() {
    for (case, value, events) in [
        (
            "scope_order",
            Value::Integer(6, IntTy::Usize),
            &[4, 5, 3, 2, 1][..],
        ),
        ("return_parameters", Value::Unit, &[3, 2, 1]),
        ("partial_struct", Value::Unit, &[1, 2]),
        ("temporaries_assignment", Value::Unit, &[1, 2, 8, 3]),
        ("zero_storage", Value::Unit, &[0]),
        ("variant_decomposition", Value::Unit, &[1]),
        ("conditional_enabled", Value::Unit, &[10]),
    ] {
        run(&fixture(case), value, events);
    }
}

#[test]
fn trap_abandons_pending_returns_members_and_outer_frames() {
    for (case, events) in [("trap_expression", &[][..]), ("trap_destructor", &[9][..])] {
        trap(&fixture(case), observer().fuel, "E4010", events);
    }
    let source = format!(
        "{NOTE}
        class Bomb{{field:usize,drop(&mut self){{observe(9);let zero:i32=0;1/zero;}}}}
        fn main()->Note{{let bomb=Bomb{{field:1}};return note(8);}}"
    );
    trap(&source, observer().fuel, "E4010", &[9]);
}

const NOTE: &str = "
extern fn observe(tag:usize);
class Note { tag:usize, drop(&mut self) {observe(self.tag);} }
fn note(tag:usize)->Note {return Note{tag:tag};}
fn discard<T:allow drop>(value:T) {}
";

#[test]
fn rhs_residual_temporaries_wait_until_full_expression_finishes() {
    run(
        &format!(
            "{NOTE}
      fn log(tag:usize)->usize{{observe(tag);return tag;}}
      fn add(a:usize,b:usize)->usize{{return a+b;}}
      fn main()->usize{{return add(note(1).tag,log(2));}}
    "
        ),
        Value::Integer(3, IntTy::Usize),
        &[2, 1],
    );
    run(
        &format!(
            "{NOTE}
      fn main()->i32{{let value = note(1).tag; return 7;}}
    "
        ),
        Value::Integer(7, IntTy::I32),
        &[1],
    );
}

#[test]
fn destructor_body_runs_before_revised_members_and_replace_transfers_old_value() {
    run(&format!("{NOTE}
      class Outer {{ child:Note, drop(&mut self) {{observe(9);let old=replace(&mut self.child,note(3));discard(old);}} }}
      fn main(){{let owner=Outer{{child:note(2)}};}}
    "),Value::Unit,&[9,2,3]);
}

#[test]
fn return_moves_value_before_cleanup_and_discard_runs_at_receiver_exit() {
    run(
        &format!(
            "{NOTE}
      fn produce()->Note{{let first=note(1); let second=note(2); return second;}}
      fn main(){{let result=produce(); observe(3); discard(result);}}
    "
        ),
        Value::Unit,
        &[1, 3, 2],
    );
}

#[test]
fn scope_cleanup_uses_declarations_and_keeps_reinitialized_outer_slot_alive() {
    run(&format!("{NOTE}
      fn main(){{let mut outer=note(1);discard(outer);{{outer=note(2);let outer=note(3);}} observe(4);}}
    "),Value::Unit,&[1,3,4,2]);
}

#[test]
fn cleanup_respects_runtime_moves_and_only_active_option_payloads() {
    run(
        &format!(
            "{NOTE}
      fn main(){{
        let a=note(1);
        if note(2).tag == 2 {{discard(a);}}
        let empty:Option<Note> = None;
        let present:Option<Note> = Some(note(3));
        match present {{Some(_)=>{{observe(4);}},None=>{{}},}};
      }}
    "
        ),
        Value::Unit,
        &[2, 1, 3, 4],
    );
}

#[test]
fn hidden_cleanup_calls_are_bounded_by_vm_fuel() {
    let source = format!(
        "{NOTE}
        class Recur {{ tag:usize, drop(&mut self) {{ let another=Recur{{tag:1}}; }} }}
        fn main(){{let root=Recur{{tag:0}};}}
    "
    );
    trap(&source, 500, "E4004", &[]);
    trap(&source, observer().fuel, "E4005", &[]);
}

#[test]
fn a_destructor_cannot_move_its_entire_receiver_via_replace_or_a_helper() {
    let direct = "class C{tag:usize,drop(&mut self){let old=replace(self,C{tag:2});}} fn main(){}";
    let via_helper = "class C{tag:usize,drop(&mut self){let old=exchange(self,C{tag:2});}} fn exchange(p:&mut C,incoming:C)->C{return replace(p,incoming);} fn main(){}";
    for source in [direct, via_helper] {
        let error = compile(source).unwrap_err();
        assert_eq!(error.code, "E3012", "{error:?}");
    }
}

#[test]
fn short_circuit_retains_only_reached_cleanup_temporaries() {
    run(
        &format!(
            "{NOTE}
      fn note_bool(tag:usize)->bool{{observe(tag);return true;}}
      fn diverge(){{let linger=note(5);while true{{}}}}
      fn main(){{
        let skipped= false && note(8).tag==8;
        let reached= true && note(2).tag==2 && note_bool(3);
        observe(4);
      }}
    "
        ),
        Value::Unit,
        &[3, 2, 4],
    );
}

#[test]
fn partial_temporary_cleanup_preserves_siblings_in_reverse_order() {
    run(
        &format!(
            "{NOTE}
      type Triple = {{a:Note,b:Note,c:Note}};
      fn main(){{
        let selected=Triple{{c:note(3),a:note(1),b:note(2)}}.b;
        observe(4);
        discard(selected);
      }}
    "
        ),
        Value::Unit,
        &[3, 1, 4, 2],
    );
}

#[test]
fn unselected_assignment_paths_keep_precise_initialization_flags() {
    run(
        &format!(
            "{NOTE}
      type Pair = {{a:Note,b:Note}};
      fn update(change:bool){{
        let mut owner=Pair{{a:note(1),b:note(2)}};
        if change{{discard(owner.a);}}
        owner=Pair{{a:note(3),b:note(4)}};
      }}
      fn main(){{update(true);update(false);}}
    "
        ),
        Value::Unit,
        &[1, 2, 4, 3, 2, 1, 4, 3],
    );
}

#[test]
fn recursive_cleanup_through_source_calls_reports_total_depth_before_overflow() {
    use std::fmt::Write;
    let mut source = format!("{NOTE} class Recur{{drop(&mut self){{step0();}}}}");
    for i in 0..100 {
        write!(source, "fn step{i}(){{step{}();}}", i + 1).unwrap();
    }
    source.push_str("fn step100(){let next=Recur{};} fn main(){let first=Recur{};}");
    let program = compile(&source).unwrap();
    let error = program.run("main", observer()).unwrap_err();
    assert!(
        error.message.contains("source call depth limit"),
        "{error:?}"
    );
    trap(&source, observer().fuel, "E4005", &[]);
}

#[test]
fn native_cleanup_limits_independent_paths_before_emitting_artifacts() {
    use std::fmt::Write;
    let mut source = "class Nested0{drop(&mut self){}}".to_owned();
    for i in 1..=11 {
        let child = i - 1;
        write!(
            source,
            "type Nested{i} = {{a:Nested{child},b:Nested{child}}};"
        )
        .unwrap();
    }
    source.push_str("fn discard(x:Nested11){} fn main(){}");
    let program = compile(&source).unwrap();
    let error = program
        .emit_c11("main", &BTreeMap::new(), "cleanup-limit.cappu")
        .unwrap_err();
    assert_eq!(error.category, cappu_bootstrap::Category::Unsupported);
    assert!(error.message.contains("1024"), "{error:?}");
}
