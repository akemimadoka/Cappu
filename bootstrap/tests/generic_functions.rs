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
use std::{collections::BTreeMap, process::Command};
const RELAY: &str = "fn relay<T>(value:T)->T { return value; }";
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
    let p = compile(source).unwrap();
    let output = common::directory("generic functions")
        .join(format!("program{}", std::env::consts::EXE_SUFFIX));
    p.build_native(
        "generics.cappu",
        &output,
        &BuildConfig {
            bindings: cfg.bindings.clone(),
            ..BuildConfig::default()
        },
    )
    .unwrap();
    let choices: String = cfg
        .choices
        .iter()
        .map(|b| if *b { '1' } else { '0' })
        .collect();
    let expected = p.run("main", cfg).unwrap();
    let native = Command::new(output)
        .args(["--choices", &choices])
        .output()
        .unwrap();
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
    let error = compile(source).unwrap_err();
    assert_eq!(error.category, Category::InvalidProgram, "{error:?}");
    assert_eq!(error.code, code, "{error:?}");
}

#[test]
fn ordinary_calls_infer_complete_scalars_and_accept_explicit_arguments() {
    let src=format!("{RELAY} fn main()->u32 {{ let a:u32=relay(7); let b=relay::<u32>(11); let c=relay(true); if c {{ return a+b; }} return 0; }}");
    assert_eq!(
        parity(&src, Config::default()).value,
        Value::Integer(18, IntTy::U32)
    );
}
#[test]
fn nested_definitions_forward_opaque_types_and_option_payloads() {
    let src=format!("{RELAY} fn wrap<T>(x:T)->Option<T> {{return Some(relay(x));}} fn again<U>(x:U)->Option<U>{{return wrap(x);}} fn main()->Option<i32>{{return relay(again(7));}}");
    assert_eq!(
        parity(&src, Config::default()).value,
        Value::Some(Box::new(Value::Integer(7, IntTy::I32)))
    );
}
#[test]
fn full_aggregate_ownership_expands_to_each_original_resource_leaf() {
    let src=format!("{RESOURCE} {RELAY} fn wrap<T>(x:T)->Option<T>{{return Some(x);}} type Pair = {{left:Ticket +Live,right:Ticket +Live}}; fn main() {{let q=wrap(relay(Pair {{left:issue(),right:issue()}})); match q{{Some(p)=>{{release(p.right);release(p.left);}},None=>{{}},}};}}");
    assert_eq!(parity(&src, config()).consumed, [1, 0]);
}
#[test]
fn optional_ownership_routes_keep_each_original_presence_trace() {
    let src=format!("{RESOURCE} {RELAY} extern fn optional()->Option<Ticket +Live>; fn again<T>(p:Option<T>)->Option<T> {{match p {{Some(x)=>{{return Some(relay(x));}},None=>{{return None;}},}};}} fn main()->Option<Ticket +Live>{{return again(optional());}}");
    for bit in [false, true] {
        let mut cfg = config();
        cfg.bindings.insert("optional".into(), HostOp::Issue);
        cfg.choices = vec![bit];
        let result = parity(&src, cfg);
        assert_eq!(
            result.value,
            if bit {
                Value::Some(Box::new(Value::Resource(0)))
            } else {
                Value::None
            }
        );
        assert!(result.consumed.is_empty());
    }
}
#[test]
fn generic_exchange_works_for_linear_copy_and_affine_storage() {
    let exchange="fn exchange<T>(slot:&mut T,new:T)->T ensures ownership { return <- slot; slot <- new; } {return replace(slot,new);}";
    let src=format!("{RESOURCE} {exchange} fn main()->usize {{let mut t=issue(); let old=exchange(&mut t,issue());release(old); release(t);let mut x:usize=3;let y=exchange(&mut x,5); return x+y;}}");
    let result = parity(&src, config());
    assert_eq!(result.consumed, [0, 1]);
    assert_eq!(result.value, Value::Integer(8, IntTy::Usize));
    let src=format!("{RESOURCE} {exchange} extern fn strip(t:Ticket ~Live)->Ticket; fn main()->Ticket {{let mut t=strip(issue());return exchange(&mut t,strip(issue()));}}");
    let mut cfg = config();
    cfg.bindings.insert("strip".into(), HostOp::Consume);
    let result = parity(&src, cfg);
    assert_eq!(result.consumed, [0, 1]);
    assert_eq!(result.value, Value::Resource(0));
}
#[test]
fn copy_and_allow_drop_bounds_are_checked_without_erasing_capabilities() {
    let src="fn discard<T:allow drop>(x:T){} fn read<T:Copy>(p:&T)->T {return *p;} fn main()->usize{let n:usize=9;discard(read(&n));return read(&n);}";
    assert_eq!(
        parity(src, Config::default()).value,
        Value::Integer(9, IntTy::Usize)
    );
    rejects(
        &format!("{RESOURCE} fn discard<T:allow drop>(x:T){{}} fn main(){{discard(issue());}}"),
        "E2013",
    );
    rejects(&format!("{RESOURCE} fn duplicate<T:Copy>(x:T)->T{{let y=x;return y;}} fn main()->Ticket +Live{{return duplicate(issue());}}"),"E2013");
    rejects(&format!("{RESOURCE} fn discard<T:allow drop>(x:T){{}} fn main(){{let n:Option<Ticket +Live>=None;discard(n);}}"),"E2013");
}
#[test]
fn unused_generic_definitions_still_reject_discard_and_duplicate_moves() {
    rejects("fn bad<T>(x:T){} fn main()->i32{return 0;}", "E2009");
    rejects(
        "fn bad<T>(x:T)->T{let y=x;let z=x;return y;} fn main()->i32{return 0;}",
        "E3001",
    );
}
#[test]
fn opaque_parameters_cannot_be_constructed_or_inspected_using_an_instance() {
    rejects(
        "fn bad<T:Copy>()->T{return T {};} fn main()->i32{return bad::<i32>();}",
        "E2013",
    );
    rejects(
        "fn bad<T:Copy>(x:T)->T{return x+1;} fn main()->i32{return bad(7);}",
        "E2001",
    );
    rejects(
        "type S = {x:i32}; fn bad<T:Copy>(x:T)->i32{return x.x;} fn main()->i32{return bad(S{x:1});}",
        "E2008",
    );
}
#[test]
fn inference_uses_result_context_defaults_and_explicit_nested_types() {
    let src=format!("{RELAY} fn main()->Option<u32>{{let a:Option<u32>=relay(None);let b=relay::<Option<u32>>(Some(13));match a{{Some(v)=>{{return Some(v);}},None=>{{return b;}},}};}}");
    assert_eq!(
        parity(&src, Config::default()).value,
        Value::Some(Box::new(Value::Integer(13, IntTy::U32)))
    );
    rejects(&format!("{RELAY} fn main(){{let x=relay(None);}}"), "E2012");
    rejects(
        &format!("{RELAY} fn main()->i32{{return relay::<u32>(1);}}"),
        "E2012",
    );
    rejects(
        &format!("{RELAY} fn main()->i32{{return relay::<i32,u32>(1);}}"),
        "E2012",
    );
    rejects(
        "fn f(x:i32)->i32{return x;}fn main()->i32{return f::<i32>(1);}",
        "E2012",
    );
}
#[test]
fn returned_borrow_sources_compose_with_generic_copy_readers() {
    let src="type Pair = {a:i32,b:i32}; fn view<T>(p:&T)->&T ensures borrows{return <- p;} {return p;} fn read<T:Copy>(p:&T)->T{return *p;} fn main()->i32{let p=Pair{a:4,b:6};let q=view(&p);return read(&q.a)+read(&q.b);}";
    assert_eq!(
        parity(src, Config::default()).value,
        Value::Integer(10, IntTy::I32)
    );
}
#[test]
fn exclusive_copy_parameters_can_be_forwarded_to_generic_functions() {
    // The enclosing `&mut` parameter refers to Copy storage, which has no
    // tracked state for the generic call to write back.
    const MID: &str = "type P = {x:i32,y:i32}; fn mid<T>(p:&mut T)->&mut T ensures borrows{return <- p;}{return p;} fn swap<T:allow drop>(p:&mut T,v:T){let old=replace(p,v);}";
    for (body, expected) in [
        ("fn w(a:&mut i32)->&i32 ensures borrows{return <- a;}{return mid(a);} fn main()->i32{let mut n=4;let r=w(&mut n);return *r;}", 4),
        ("fn w(a:&mut i32)->&mut i32 ensures borrows{return <- a;}{let r=mid::<i32>(a);return r;} fn main()->i32{let mut n=4;let r=w(&mut n);*r=5;return n;}", 5),
        ("fn w(a:&mut i32){let r=mid(a);*r=7;*a=*a+2;} fn main()->i32{let mut n=4;w(&mut n);return n;}", 9),
        ("fn w(a:&mut P){let r=mid(&mut a.y);*r=7;mid(a);a.x=3;} fn main()->i32{let mut p=P{x:1,y:2};w(&mut p);return p.x*10+p.y;}", 37),
        ("fn w(a:&mut i32){swap(a,8);} fn main()->i32{let mut n=4;w(&mut n);return n;}", 8),
    ] {
        let result = parity(&format!("{MID} {body}"), Config::default());
        assert_eq!(result.value, Value::Integer(expected, IntTy::I32), "{body}");
    }
    rejects(
        &format!("{MID} fn w(a:&mut i32){{let r=mid(a);*a=2;*r=7;}} fn main(){{}}"),
        "E3006",
    );
}
#[test]
fn reference_bearing_arguments_and_type_changing_recursion_remain_unsupported() {
    for src in [
        format!("{RELAY} fn main(){{let x=1;let p=relay(&x);}}"),
        "fn f<T>(x:T)->T{return f::<Option<T>>(Some(x));}".into(),
    ] {
        let e = compile(&src).unwrap_err();
        assert_eq!(e.category, Category::Unsupported, "{e:?}");
    }
}
#[test]
fn both_formal_profiles_explicitly_exclude_generic_definitions() {
    let src = format!("{RELAY} fn main()->i32{{return relay(7);}}");
    for e in [
        emit_coq(&src, &BTreeMap::new()).unwrap_err(),
        emit_call_coq(&src, &BTreeMap::new()).unwrap_err(),
    ] {
        assert_eq!(e.category, Category::Unsupported, "{e:?}");
    }
    // Exporters bypass the ownership checker, so malformed ordinary call
    // syntax must also be rejected by their shared name-resolution stage.
    let invalid="linear concept Live {} class Ticket {} extern fn keep(t:Ticket +Live)->Ticket +Live; fn forward(t:Ticket +Live)->Ticket +Live{return keep::<i32>(t);}";
    rejects(invalid, "E2012");
    for e in [
        emit_coq(invalid, &BTreeMap::new()).unwrap_err(),
        emit_call_coq(invalid, &BTreeMap::new()).unwrap_err(),
    ] {
        assert_eq!(e.category, Category::InvalidProgram, "{e:?}");
        assert_eq!(e.code, "E2012", "{e:?}");
    }
}

#[test]
fn generic_callers_cannot_assume_an_undeclared_copy_or_drop_bound() {
    rejects("fn copy<T:Copy>(x:T)->T{return x;} fn bad<U>(x:U)->U{return copy(x);} fn main()->i32{return 0;}","E2013");
    rejects("fn discard<T:allow drop>(x:T){} fn bad<U>(x:U)->U{discard(x);return x;} fn main()->i32{return 0;}","E2013");
    rejects(
        "fn bad<T>(x:T)->T{if false{let y:bool=x;}return x;} fn main()->i32{return 0;}",
        "E2001",
    );
}

#[test]
fn complete_mutable_type_parameters_support_drop_bound_replacement() {
    let src="fn update<T:allow drop>(p:&mut T,new:T){let old=replace(p,new);} fn forward<U:allow drop>(p:&mut U,new:U){update(p,new);} fn main()->usize{let mut n:usize=1;forward(&mut n,12);return n;}";
    assert_eq!(
        parity(src, Config::default()).value,
        Value::Integer(12, IntTy::Usize)
    );
    let src=format!("{RESOURCE} extern fn strip(t:Ticket ~Live)->Ticket; fn update<T:allow drop>(p:&mut T,new:T){{let old=replace(p,new);}} fn main()->Ticket{{let mut t=strip(issue());update(&mut t,strip(issue()));return t;}}");
    let mut cfg = config();
    cfg.bindings.insert("strip".into(), HostOp::Consume);
    let result = parity(&src, cfg);
    assert_eq!(result.value, Value::Resource(1));
    assert_eq!(result.consumed, [0, 1]);
}

#[test]
fn generic_mutable_views_cannot_authorize_erasing_hidden_capabilities() {
    let src=format!("{RESOURCE} extern fn strip(t:Ticket ~Live)->Ticket; fn update<T:allow drop>(p:&mut T,new:T){{let old=replace(p,new);}} fn narrow(p:&mut Ticket)->&mut Ticket ensures borrows{{return <- p;}}{{return p;}} fn main(){{let mut t=issue();let p=narrow(&mut t);update(p,strip(issue()));release(t);}}");
    rejects(&src, "E2001");
    let src=format!("{RESOURCE} extern fn strip(t:Ticket ~Live)->Ticket; fn update<T:allow drop>(p:&mut T,new:T){{let old=replace(p,new);}} fn main(){{let mut t=issue();update::<Ticket>(&mut t,strip(issue()));release(t);}}");
    rejects(&src, "E2012");
}

#[test]
fn specialization_keys_distinguish_capabilities_and_canonical_layouts() {
    let src=format!("{RESOURCE} linear concept Extra {{}} extern fn extra()->Ticket +Live +Extra; extern fn all(t:Ticket ~Live ~Extra); {RELAY} type A = {{x:i32,y:i32}}; type B = {{y:i32,x:i32}}; type Same = {{x:i32,y:i32}}; fn main()->i32{{let a=relay(A{{x:2,y:9}});let b=relay(B{{y:7,x:4}});let c=relay(Same{{x:3,y:8}});release(relay(issue()));all(relay(extra()));return a.x+b.x+c.x;}}");
    let mut cfg = config();
    cfg.bindings.insert("extra".into(), HostOp::Issue);
    cfg.bindings.insert("all".into(), HostOp::Consume);
    let result = parity(&src, cfg);
    assert_eq!(result.value, Value::Integer(9, IntTy::I32));
    assert_eq!(result.consumed, [0, 1]);
    let program = compile(&src).unwrap();
    assert_eq!(program.function_count(),9,"equivalent transparent layouts share an instance; capabilities and field order distinguish instances");
    let ir = program.emit_ir().unwrap();
    assert!(
        !ir.contains("$type:"),
        "opaque ownership witness escaped into executable IR"
    );
}

#[test]
fn unit_and_empty_record_instantiations_use_real_zero_storage_layouts() {
    let src =
        format!("{RELAY} type Empty = {{}}; fn main(){{let x=relay(());let y=relay(Empty{{}});}}");
    assert_eq!(parity(&src, Config::default()).value, Value::Unit);
    let error =
        compile("fn borrow<T>(x:T)->T{let p=&x;return x;} fn main(){borrow(());}").unwrap_err();
    assert_eq!(error.category, Category::Unsupported, "{error:?}");
}

#[test]
fn finite_specialization_limit_is_reported_as_unsupported() {
    let mut source = RELAY.to_owned();
    for index in 0..1025 {
        source.push_str(&format!("type S{index} = {{f{index}:i32}};"));
    }
    source.push_str("fn main(){");
    for index in 0..1025 {
        source.push_str(&format!("let x{index}=relay(S{index}{{f{index}:0}});"));
    }
    source.push('}');
    let error = compile(&source).unwrap_err();
    assert_eq!(error.category, Category::Unsupported, "{error:?}");
    assert!(error.message.contains("1024"), "{error:?}");
}

#[test]
fn fixed_generic_scope_rejects_duplicate_names_and_reports_later_forms() {
    rejects("fn f<T,T>(x:T)->T{return x;}", "E1001");
    for source in [
        "fn f<const N:usize>(){}",
        "fn f<T...>(x:T){}",
        "extern fn f<T>(x:T)->T;",
        "class S<T>{}",
    ] {
        let error = compile(source).unwrap_err();
        assert_eq!(error.category, Category::Unsupported, "{error:?}");
    }
}

#[test]
fn specialization_preserves_native_and_interpreter_fuel_positions() {
    let src=format!("{RESOURCE} {RELAY} fn forward<T>(x:T)->T{{return relay(x);}} fn main()->u32{{let t=forward(issue());release(relay(t));return forward(5u32);}}");
    let program = compile(&src).unwrap();
    let output =
        common::directory("generic fuel").join(format!("program{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native(
            "generics.cappu",
            &output,
            &BuildConfig {
                bindings: config().bindings,
                ..BuildConfig::default()
            },
        )
        .unwrap();
    let mut completed = false;
    for fuel in 0..180 {
        let mut cfg = config();
        cfg.fuel = fuel;
        let expected = program.run("main", cfg);
        let actual = Command::new(&output)
            .args(["--fuel", &fuel.to_string()])
            .output()
            .unwrap();
        match expected {
            Ok(value) => {
                assert!(
                    actual.status.success(),
                    "{}",
                    String::from_utf8_lossy(&actual.stderr)
                );
                assert_eq!(value.consumed, [0]);
                assert_eq!(value.value, Value::Integer(5, IntTy::U32));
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
fn optional_state_precision_follows_the_public_storage_interface() {
    let main = "fn main(){let mut o:Option<Ticket +Live>=None;touch(&mut o);}";
    assert!(compile(&format!(
        "{RESOURCE} fn touch(slot:&mut Option<Ticket +Live>){{}} {main}"
    ))
    .is_ok());
    rejects(
        &format!("{RESOURCE} fn touch<T>(slot:&mut T){{}} {main}"),
        "E3002",
    );
    rejects(&format!("{RESOURCE} fn touch(slot:&mut Option<Ticket +Live>) ensures ownership{{slot.Some <- slot.Some;}}{{}} {main}"),"E3002");
    let cleaned="fn main(){let mut o:Option<Ticket +Live>=None;touch(&mut o);match o{Some(t)=>{release(t);},None=>{},};}";
    assert_eq!(
        parity(
            &format!("{RESOURCE} fn touch<T>(slot:&mut T){{}} {cleaned}"),
            config()
        )
        .issued
        .len(),
        0
    );
    let refill=format!("{RESOURCE}
fn refill(p:&mut Option<Ticket +Live>) ensures ownership{{p.Some <- p.Some;}} {{
 let old=replace(p,None);
 match old {{
  Some(t)=>{{let empty=replace(p,Some(t));return;}},
  None=>{{let empty=replace(p,Some(issue()));return;}},
 }};
}}
fn main(){{let mut o:Option<Ticket +Live>=None;refill(&mut o);match o{{Some(t)=>{{release(t);}},None=>{{}},}};}}");
    let result = parity(&refill, config());
    assert_eq!(result.issued.len(), 1);
    assert_eq!(result.consumed, [0]);
    rejects(
        &refill.replace_source("match o{Some(t)=>{release(t);},None=>{},};", ""),
        "E3002",
    );
}
