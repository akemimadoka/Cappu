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
const RESOURCE:&str="linear concept Live{} class Ticket{} extern fn issue()->Ticket +Live; extern fn release(t:Ticket ~Live);";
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
    let out =
        common::directory("nominal data").join(format!("program{}", std::env::consts::EXE_SUFFIX));
    p.build_native(
        "data.cappu",
        &out,
        &BuildConfig {
            bindings: cfg.bindings.clone(),
            ..BuildConfig::default()
        },
    )
    .unwrap();
    let expected = p.run("main", cfg).unwrap();
    let actual = Command::new(out).output().unwrap();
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
    let e = compile(source).unwrap_err();
    assert_eq!(e.category, Category::InvalidProgram, "{e:?}");
    assert_eq!(e.code, code, "{e:?}");
}

#[test]
fn ordinary_data_classes_construct_read_update_and_move() {
    let src="class Counter{pub count:usize,pub ready:bool} fn inc(p:&mut Counter){p.count=p.count+1;} fn pass(x:Counter)->Counter{return x;} fn main()->usize{let mut c=Counter{count:4,ready:true};inc(&mut c);let d=pass(c);if d.ready{return d.count;}return 0;}";
    assert_eq!(
        parity(src, Config::default()).value,
        Value::Integer(5, IntTy::Usize)
    );
}

#[test]
fn affine_classes_without_cleanup_support_whole_value_replacement() {
    let source = "class Counter{value:i32} fn main()->i32{let mut value=Counter{value:1};value=Counter{value:42};return value.value;}";
    assert_eq!(
        parity(source, Config::default()).value,
        Value::Integer(42, IntTy::I32)
    );
    rejects(
        "class Counter{value:i32} fn main()->i32{let mut c=Counter{value:1};let view=&c;c=Counter{value:2};return view.value;}",
        "E3006",
    );
    rejects(
        &[RESOURCE, "fn overwrite(x:Owned<Ticket +Live>,y:Owned<Ticket +Live>)->Owned<Ticket +Live> ensures ownership {consume x.payload ~Live;return.payload <- y.payload;} {let mut old=x;old=y;return old;} fn main(){}"].concat(),
        "E3002",
    );
}
#[test]
fn identical_class_and_struct_fields_do_not_establish_type_equality() {
    for src in [
 "class A{value:i32} class B{value:i32} fn f(x:A)->A{return x;} fn main()->B{return f(B{value:1});}",
 "class A{value:i32} type B = {value:i32}; fn f(x:&A){}fn main(){let b=B{value:1};f(&b);}",
 "class A{value:i32} type B = {value:i32}; fn f(x:&B){}fn main(){let a=A{value:1};f(&a);}",
 ]{rejects(src,"E2001");}
}
#[test]
fn nominal_values_do_not_implicitly_gain_copy_from_their_fields() {
    rejects(
        "class Counter{value:usize} fn main(){let a=Counter{value:1};let b=a;let c=a;}",
        "E3001",
    );
    rejects(
        "class Counter{value:usize} fn copy<T:Copy>(x:T){}fn main(){copy(Counter{value:1});}",
        "E2013",
    );
    let src="class Counter{value:usize} fn discard<T:allow drop>(x:T){}fn main(){discard(Counter{value:1});}";
    assert_eq!(parity(src, Config::default()).value, Value::Unit);
}
#[test]
fn generic_nominal_classes_keep_complete_arguments_and_field_ownership() {
    let src=format!("{RESOURCE} class Cell<T>{{value:T}} fn wrap<T>(x:T)->Cell<T>{{return Cell::<T>{{value:x}};}} fn unwrap<T>(x:Cell<T>)->T{{return x.value;}}fn main(){{let t=unwrap(wrap(issue()));release(t);}}");
    assert_eq!(parity(&src, config()).consumed, [0]);
}
#[test]
fn phantom_nominal_arguments_are_distinct_and_available_for_inference() {
    let src="class Marker<T>{tag:usize} fn tag<T>(p:&Marker<T>)->usize{return p.tag;} fn main()->usize{let p=Marker::<i32>{tag:7};return tag(&p);}";
    assert_eq!(
        parity(src, Config::default()).value,
        Value::Integer(7, IntTy::Usize)
    );
    rejects(
        "class Marker<T>{tag:usize} fn f(p:Marker<bool>){} fn main(){f(Marker::<i32>{tag:1});}",
        "E2001",
    );
    rejects(
        "class A<T>{value:T} class B<T>{value:T} fn f(p:A<i32>){} fn main(){f(B::<i32>{value:1});}",
        "E2001",
    );
}
#[test]
fn phantom_nominal_arguments_preserve_linear_type_qualifiers_without_owning_values() {
    let src=format!("{RESOURCE} class Marker<T>{{tag:usize}} fn main()->usize{{let p=Marker::<Ticket +Live>{{tag:13}};return p.tag;}}");
    let result = parity(&src, config());
    assert_eq!(result.value, Value::Integer(13, IntTy::Usize));
    assert!(result.issued.is_empty());
    rejects(&format!("{RESOURCE} class Marker<T>{{tag:usize}} fn f(p:Marker<Ticket>){{}} fn main(){{f(Marker::<Ticket +Live>{{tag:1}});}}"),"E2001");
}
#[test]
fn exact_affine_data_storage_can_be_replaced_without_linear_leaf_routes() {
    let src="class Counter{value:usize} fn exchange(p:&mut Counter,x:Counter)->Counter{return replace(p,x);} fn main()->usize{let mut c=Counter{value:4};let old=exchange(&mut c,Counter{value:9});return old.value+c.value;}";
    assert_eq!(
        parity(src, Config::default()).value,
        Value::Integer(13, IntTy::Usize)
    );
}
#[test]
fn linear_data_fields_still_require_public_identity_routes() {
    let src=format!("{RESOURCE} class Cell<T>{{value:T}} fn exchange<T>(p:&mut Cell<T>,incoming:T)->T ensures ownership{{return <- p.value;p.value <- incoming;}}{{return replace(&mut p.value,incoming);}} fn main(){{let mut c=Cell::<Ticket +Live>{{value:issue()}};let old=exchange(&mut c,issue());release(old);release(c.value);}}");
    assert_eq!(parity(&src, config()).consumed, [0, 1]);
    rejects(
        &format!(
            "{RESOURCE} class Cell{{value:Ticket +Live}} fn main(){{let c=Cell{{value:issue()}};}}"
        ),
        "E3002",
    );
}
#[test]
fn data_classes_embed_real_subobjects_without_inheritance_or_erasing_their_identity() {
    let src="type XY = {x:i32,y:i32}; class Outer{tag:bool,..XY} fn read(p:&XY)->i32{return p.x+p.y;}fn main()->i32{let p=Outer{tag:true,XY:XY{x:3,y:5}};return read(&p.XY);}";
    assert_eq!(
        parity(src, Config::default()).value,
        Value::Integer(8, IntTy::I32)
    );
}
#[test]
fn nominal_partial_moves_keep_remaining_resource_obligations() {
    let src=format!("{RESOURCE} class Pair{{left:Ticket +Live,right:Ticket +Live}} fn main(){{let p=Pair{{left:issue(),right:issue()}};release(p.right);release(p.left);}}");
    assert_eq!(parity(&src, config()).consumed, [1, 0]);
    rejects(&src.replace_source("release(p.left);", ""), "E3002");
}
#[test]
fn nominal_type_depth_includes_non_stored_identity_arguments() {
    // Each source expression is shallow and the call graph is acyclic. Only
    // the instantiated nominal identity grows; a parser-depth guard cannot
    // substitute for checking this type graph.
    let mut src="class Marker<T>{tag:usize} fn layer<T>(p:&T)->Marker<T>{return Marker::<T>{tag:0};} fn main(){let v0:usize=0;".to_owned();
    for i in 1..131 {
        src.push_str(&format!("let v{i}=layer(&v{});", i - 1));
    }
    src.push('}');
    let error = compile(&src).unwrap_err();
    assert_eq!(error.category, Category::Unsupported, "{error:?}");
    assert!(error.message.contains("depth"), "{error:?}");
}
#[test]
fn data_classes_do_not_use_legacy_issue_bindings_as_constructors() {
    let p=compile("class Counter{value:usize} extern fn create()->Counter;fn main()->Counter{return create();}").unwrap();
    let cfg = Config {
        bindings: BTreeMap::from([("create".into(), HostOp::Issue)]),
        ..Config::default()
    };
    assert_eq!(p.run("main", cfg).unwrap_err().code, "E4001");
}
#[test]
fn unsupported_class_features_keep_explicit_scope_diagnostics() {
    for src in [
        "class C{value:usize,invariant(true)}",
        "linear concept Live {} class C{priv(Live) value:usize}",
        "class C extends B{value:usize}",
        "class C{fn f(){}}",
        "class C<T>{}",
        "linear concept C<T>{}",
    ] {
        let error = compile(src).unwrap_err();
        assert_eq!(error.category, Category::Unsupported, "{src}: {error:?}");
    }
    let error =
        compile("linear concept Live{}class C{value:usize} fn main(x:C +Live){}").unwrap_err();
    assert_eq!(error.category, Category::Unsupported, "{error:?}");
}
#[test]
fn ordinary_data_layouts_remain_outside_both_formal_source_profiles() {
    let src = "class C{value:usize}fn main()->usize{return C{value:17}.value;}";
    compile(src).unwrap();
    for e in [
        emit_coq(src, &BTreeMap::new()).unwrap_err(),
        emit_call_coq(src, &BTreeMap::new()).unwrap_err(),
    ] {
        assert_eq!(e.category, Category::Unsupported, "{e:?}");
    }
}

#[test]
fn zero_storage_data_classes_move_without_an_invented_object_header() {
    let src="class Zero{unit:void} fn pass(x:Zero)->Zero{return x;} fn main()->Zero{return pass(Zero{unit:()});}";
    assert_eq!(
        parity(src, Config::default()).value,
        Value::Record(vec![("unit".into(), Some(Value::Unit))])
    );
    assert_eq!(
        parity(
            "class Zero{unit:void} fn main()->Option<Zero>{return Some(Zero{unit:()});}",
            Config::default()
        )
        .value,
        Value::Some(Box::new(Value::Record(vec![(
            "unit".into(),
            Some(Value::Unit)
        )])))
    );
    rejects(
        "class Zero{unit:void} fn main(){let a=Zero{unit:()};let b=a;let c=a;}",
        "E3001",
    );
    let error =
        compile("class Zero{unit:void} fn main(){let a=Zero{unit:()};let p=&a;}").unwrap_err();
    assert_eq!(error.category, Category::Unsupported, "{error:?}");
}
