mod common;
use cappu_bootstrap::{
    compile, emit_call_coq, emit_coq,
    native::BuildConfig,
    runtime::{Config, HostOp, Outcome, Value},
    Category, IntTy,
};
use std::{collections::BTreeMap, process::Command};
const RESOURCE:&str="linear concept Live {} class Ticket {} extern fn issue()->Ticket +Live; extern fn release(t:Ticket ~Live);";
fn config() -> Config {
    Config {
        bindings: BTreeMap::from([
            ("issue".into(), HostOp::Issue),
            ("release".into(), HostOp::Consume),
        ]),
        ..Config::default()
    }
}
fn parity(source: &str, cfg: Config) -> Outcome {
    let program = compile(source).unwrap();
    let output = common::directory("generic records")
        .join(format!("program{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native(
            "records.cappu",
            &output,
            &BuildConfig {
                bindings: cfg.bindings.clone(),
                ..BuildConfig::default()
            },
        )
        .unwrap();
    let expected = program.run("main", cfg).unwrap();
    let native = Command::new(output).output().unwrap();
    assert!(
        native.status.success(),
        "{}",
        String::from_utf8_lossy(&native.stderr)
    );
    assert_eq!(
        String::from_utf8(native.stdout).unwrap().trim(),
        expected.to_json()
    );
    expected
}
fn rejects(source: &str, code: &str) {
    let e = compile(source).unwrap_err();
    assert_eq!(e.category, Category::InvalidProgram, "{e:?}");
    assert_eq!(e.code, code, "{e:?}");
}

#[test]
fn ordinary_struct_templates_use_real_ordered_layouts() {
    let src="type Pair<A,B> = {first:A,second:B}; fn main()->usize{let p=Pair::<bool,usize>{first:true,second:19};if p.first{return p.second;}return 0;}";
    assert_eq!(
        parity(src, Config::default()).value,
        Value::Integer(19, IntTy::Usize)
    );
}
#[test]
fn generic_definitions_construct_and_project_nested_templates() {
    let src="type Cell<T> = {value:T}; type Pair<A,B> = {first:Cell<A>,second:Cell<B>}; fn cell<T>(x:T)->Cell<T>{return Cell::<T>{value:x};} fn pair<A,B>(a:A,b:B)->Pair<A,B>{return Pair::<A,B>{first:cell(a),second:cell(b)};} fn main()->i32{let p=pair(4,7);return p.first.value+p.second.value;}";
    assert_eq!(
        parity(src, Config::default()).value,
        Value::Integer(11, IntTy::I32)
    );
}
#[test]
fn generic_fields_carry_every_original_resource_leaf() {
    let src=format!("{RESOURCE} type Cell<T> = {{value:T}}; type Pair<A,B> = {{first:A,second:B}}; fn wrap<T>(x:T)->Cell<T>{{return Cell::<T>{{value:x}};}} fn main(){{let p=wrap(Pair::<Ticket +Live,Ticket +Live>{{first:issue(),second:issue()}});release(p.value.second);release(p.value.first);}}");
    assert_eq!(parity(&src, config()).consumed, [1, 0]);
}
#[test]
fn transparent_template_instances_equal_concrete_ordered_aliases() {
    let src="type Cell<T> = {value:T}; type Number = {value:i32}; type Again<U> = {value:U}; fn read(p:&Number)->i32{return p.value;} fn main()->i32{let a:Again<i32>=Cell::<i32>{value:6};return read(&a);}";
    assert_eq!(
        parity(src, Config::default()).value,
        Value::Integer(6, IntTy::I32)
    );
    rejects("type Pair<A,B> = {left:A,right:B}; type Reversed = {right:i32,left:i32}; fn f(x:Reversed){} fn main(){f(Pair::<i32,i32>{left:1,right:2});}","E2001");
}
#[test]
fn partial_moves_and_borrowed_replacement_preserve_complete_fields() {
    let src=format!("{RESOURCE} type Cell<T> = {{value:T}}; type Pair<A,B> = {{first:A,second:B}}; fn exchange<T>(p:&mut Cell<T>,x:T)->T ensures ownership{{return <- p.value;p.value <- x;}}{{return replace(&mut p.value,x);}} fn main(){{let mut p=Pair::<Cell<Ticket +Live>,Ticket +Live>{{first:Cell::<Ticket +Live>{{value:issue()}},second:issue()}};let incoming=p.second;let old=exchange(&mut p.first,incoming);release(old);release(p.first.value);}}");
    assert_eq!(parity(&src, config()).consumed, [0, 1]);
}
#[test]
fn type_arguments_cannot_erase_capabilities_or_forge_copy_bounds() {
    let src=format!("{RESOURCE} linear concept Extra{{}} extern fn both()->Ticket +Live +Extra; type Cell<T> = {{value:T}}; fn accept(x:Cell<Ticket +Live>) -> Cell<Ticket +Live>{{return x;}} fn main(){{let p=Cell::<Ticket +Live +Extra>{{value:both()}};let q=accept(p);}}");
    rejects(&src, "E2001");
    rejects(&format!("{RESOURCE} type Cell<T:Copy> = {{value:T}}; fn main(){{let p=Cell::<Ticket +Live>{{value:issue()}};}}"),"E2013");
    rejects(&format!("{RESOURCE} type Cell<T:allow drop> = {{value:T}}; fn main(){{let p=Cell::<Option<Ticket +Live>>{{value:None}};}}"),"E2013");
}
#[test]
fn unused_templates_validate_field_types_bounds_and_finite_layouts() {
    rejects("type Bad<T> = {x:Missing}; fn main(){}", "E1002");
    rejects(
        "type CopyCell<T:Copy> = {value:T}; type Bad<U> = {value:CopyCell<U>}; fn main(){}",
        "E2013",
    );
    rejects("type Loop<T> = {next:Loop<T>}; fn main(){}", "E1004");
    rejects(
        "type A<T> = {next:B<T>}; type B<U> = {next:A<Option<U>>}; fn main(){}",
        "E1004",
    );
    rejects("type Duplicate<T> = {value:T,value:bool};", "E1001");
}
#[test]
fn type_constraints_are_definition_time_requirements() {
    let src="type Cell<T:Copy> = {value:T}; fn copy<T:Copy>(p:Cell<T>)->Cell<T>{let q=p;return q;} fn main()->i32{return copy(Cell::<i32>{value:8}).value;}";
    assert_eq!(
        parity(src, Config::default()).value,
        Value::Integer(8, IntTy::I32)
    );
    rejects("type Cell<T:Copy> = {value:T}; fn bad<T>(x:T)->Cell<T>{return Cell::<T>{value:x};} fn main(){}","E2013");
}
#[test]
fn embedded_template_instances_are_real_aligned_subobjects() {
    let src="type Cell<T> = {value:T}; type Outer<T> = {tag:bool,..Cell<T>,end:usize}; fn get<T:Copy>(p:&Outer<T>)->T{return p.value;} fn main()->usize{let p=Outer::<usize>{tag:true,Cell:Cell::<usize>{value:23},end:7};return get(&p)+p.Cell.value;}";
    assert_eq!(
        parity(src, Config::default()).value,
        Value::Integer(46, IntTy::Usize)
    );
}
#[test]
fn zero_storage_and_phantom_arguments_keep_transparent_shape_semantics() {
    let src="type Empty<T> = {}; type Cell<T> = {value:T}; type Same = {}; fn main(){let a:Same=Empty::<usize>{};let b:Empty<bool>=a;let c=Cell::<void>{value:()};}";
    assert_eq!(parity(src, Config::default()).value, Value::Unit);
    rejects(
        "type Phantom<T> = {}; fn main(){let p=Phantom::<Missing>{};}",
        "E1002",
    );
    rejects(
        "type Phantom<T:Copy> = {}; class Handle{} fn main(){let p=Phantom::<Handle>{};}",
        "E2013",
    );
}
#[test]
fn explicit_application_errors_keep_distinct_diagnostics() {
    rejects(
        "type Cell<T> = {value:T}; fn main(){let c=Cell{value:1};}",
        "E2012",
    );
    rejects(
        "type Cell<T> = {value:T}; fn main(){let c=Cell::<i32,bool>{value:1};}",
        "E2012",
    );
    rejects(
        "type Cell = {value:i32}; fn main(){let c=Cell::<i32>{value:1};}",
        "E2012",
    );
    rejects(
        "type Cell<T> = {value:T}; fn main(){let c=Cell::<i32>{other:1};}",
        "E2008",
    );
}
#[test]
fn stored_references_and_nominal_templates_remain_outside_the_subset() {
    for source in [
        "type Cell<T> = {value:T}; fn main(){let x=1;let c=Cell::<&i32>{value:&x};}",
        "class Cell<T>{}",
        "type Cell<const N:usize> = {};",
    ] {
        let e = compile(source).unwrap_err();
        assert_eq!(e.category, Category::Unsupported, "{e:?}");
    }
}
#[test]
fn type_parameter_shadowing_cannot_resolve_back_to_a_global_template() {
    rejects(
        "type T<A> = {value:A}; type Bad<T> = {value:T<i32>};",
        "E1003",
    );
    let error =
        compile("linear concept Live{} class T{} type Bad<T> = {value:T +Live};").unwrap_err();
    assert_eq!(error.category, Category::Unsupported, "{error:?}");
}
#[test]
fn generic_type_templates_remain_explicit_formal_profile_boundaries() {
    for src in [
        "type Cell<T> = {value:T}; fn main()->i32{return Cell::<i32>{value:7}.value;}",
        "type Cell<T> = {value:T}; fn main(){}",
    ] {
        compile(src).unwrap();
        for e in [
            emit_coq(src, &BTreeMap::new()).unwrap_err(),
            emit_call_coq(src, &BTreeMap::new()).unwrap_err(),
        ] {
            assert_eq!(e.category, Category::Unsupported, "{e:?}");
        }
    }
}

#[test]
fn generic_projection_and_optional_fields_keep_original_payloads() {
    let src=format!("{RESOURCE} type Cell<T> = {{value:T}}; fn wrap<T>(x:T)->Cell<T>{{return Cell::<T>{{value:x}};}} fn unwrap<T>(x:Cell<T>)->T{{return x.value;}} fn main(){{let t=unwrap(wrap(Some(issue())));match t{{Some(t)=>{{release(t);}},None=>{{}},}};}}");
    assert_eq!(parity(&src, config()).consumed, [0]);
    rejects(
        "type Cell<T> = {value:T}; fn bad<T>(x:Cell<T>)->Cell<T>{let a=x;let b=x;return a;}",
        "E3001",
    );
}

#[test]
fn shared_template_dags_keep_inference_and_substitution_finite() {
    let mut source = "type N0<T> = {value:T};".to_owned();
    for i in 1..21 {
        source.push_str(&format!(
            "type N{i}<T> = {{left:N{}<T>,right:N{}<T>}};",
            i - 1,
            i - 1
        ));
    }
    source.push_str("fn view<T:Copy>(p:&N20<T>)->&N20<T> ensures borrows{return <- p;}{return p;} fn forward(p:&N20<i32>)->&N20<i32> ensures borrows{return <- p;}{return view(p);} fn main()->i32{return 17;}");
    assert_eq!(
        parity(&source, Config::default()).value,
        Value::Integer(17, IntTy::I32)
    );
}

#[test]
fn template_instantiation_limits_are_reported_without_unbounded_expansion() {
    let mut source = "type Cell<T> = {value:T};".to_owned();
    for i in 0..1025 {
        source.push_str(&format!(
            "type S{i} = {{f{i}:i32}}; type H{i} = {{value:Cell<S{i}>}};"
        ));
    }
    let error = compile(&source).unwrap_err();
    assert_eq!(error.category, Category::Unsupported, "{error:?}");
    assert!(error.message.contains("1024"), "{error:?}");
}
