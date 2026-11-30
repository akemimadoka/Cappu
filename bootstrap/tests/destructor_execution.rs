use cappu_bootstrap::{
    compile,
    runtime::{Config, HostOp, Value},
    IntTy,
};
use std::{collections::BTreeMap, path::Path};

fn observer() -> Config {
    Config {
        bindings: BTreeMap::from([("observe".into(), HostOp::Observe)]),
        ..Config::default()
    }
}

fn run(source: &str, value: Value, events: &[usize]) {
    let program = compile(source).unwrap();
    let mut actual = Vec::new();
    let result = program
        .run_with_observations("main", observer(), &mut actual)
        .unwrap();
    assert_eq!(result.value, value);
    assert_eq!(actual, events);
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
        let program = compile(&fixture(case)).unwrap();
        let mut actual = Vec::new();
        let error = program
            .run_with_observations("main", observer(), &mut actual)
            .unwrap_err();
        assert_eq!(error.code, "E4010", "{case}: {error:?}");
        assert_eq!(actual, events, "{case}");
    }
    let source = format!(
        "{NOTE}
        class Bomb{{field:usize,drop(&mut self){{observe(9);let zero:i32=0;1/zero;}}}}
        fn main()->Note{{let bomb=Bomb{{field:1}};return note(8);}}"
    );
    let mut actual = Vec::new();
    let error = compile(&source)
        .unwrap()
        .run_with_observations("main", observer(), &mut actual)
        .unwrap_err();
    assert_eq!(error.code, "E4010");
    assert_eq!(actual, [9]);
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
        match present {{Some(_)=>{{observe(4);}},None=>{{}},}}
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
    let program = compile(&source).unwrap();
    let error = program
        .run(
            "main",
            Config {
                fuel: 500,
                ..observer()
            },
        )
        .unwrap_err();
    assert_eq!(error.code, "E4004", "{error:?}");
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
