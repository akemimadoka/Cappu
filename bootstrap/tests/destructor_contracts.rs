use cappu_bootstrap::{compile, emit_call_coq, emit_coq, Category};
use std::{collections::BTreeMap, path::Path};

const RESOURCE: &str = "linear concept Live{} class Ticket{} extern fn issue()->Ticket +Live; extern fn release(t:Ticket ~Live);";
fn rejects(source: &str, code: &str) {
    let error = compile(source).unwrap_err();
    assert_eq!(
        error.category,
        Category::InvalidProgram,
        "{source}: {error:?}"
    );
    assert_eq!(error.code, code, "{source}: {error:?}");
}
fn checked_boundary(source: &str) {
    let program = compile(source).unwrap();
    let error = program
        .emit_c11("main", &BTreeMap::new(), "destructor.cappu")
        .unwrap_err();
    assert_eq!(error.category, Category::Unsupported, "{source}: {error:?}");
    assert!(
        error.message.contains("C11 destructor cleanup"),
        "{source}: {error:?}"
    );
}
#[test]
fn declaration_shape_uniqueness_and_type_conditions_are_checked() {
    for source in [
        "class C{value:usize,drop(&mut self){} drop(&mut self){}}",
        "struct C{value:usize,drop(&mut self){}}",
        "class C<T>{value:T,drop(&mut self) where U:allow drop {}}",
        "class C<T>{value:T,drop(&mut self) where T:allow drop && T:Copy {}}",
        "class C{value:usize,drop(&mut self)->usize {return 1;}}",
        "class C<T>{value:T,drop(&mut self) where T:Other {}}",
    ] {
        rejects(source, "E2014");
    }
}
#[test]
fn a_destructor_cannot_create_its_own_field_drop_precondition() {
    rejects(&format!("{RESOURCE} class Bad{{ticket:Ticket +Live,drop(&mut self){{release(self.ticket);}}}} fn main(){{}}"),"E2014");
    rejects(
        "class Guard<T>{value:T,drop(&mut self){}} fn main(){}",
        "E2014",
    );
    rejects(
        "class Guard<T>{value:Option<T>,drop(&mut self){}} fn main(){}",
        "E2014",
    );
}
#[test]
fn known_empty_values_do_not_enable_an_unavailable_destructor() {
    let header =
        format!("{RESOURCE} class Guard<T>{{value:T,drop(&mut self) where T:allow drop {{}}}}");
    rejects(
        &format!("{header} fn main(){{let g=Guard::<Option<Ticket +Live>>{{value:None}};}}"),
        "E3002",
    );
    rejects(&format!("{header} fn discard<T:allow drop>(x:T){{}} fn main(){{discard(Guard::<Option<Ticket +Live>>{{value:None}});}}"),"E2013");
    rejects("class Item{tag:usize} class Guard<T>{value:T,drop(&mut self) where T:Copy{}} fn main(){let g=Guard::<Item>{value:Item{tag:1}};}","E3002");
}
#[test]
fn custom_destructor_types_forbid_owned_partial_moves_even_on_dead_paths() {
    let header = "class Item{tag:usize} class C{value:Item,drop(&mut self){}}";
    rejects(
        &format!("{header} fn take(x:C)->Item{{return x.value;}}"),
        "E3012",
    );
    rejects(
        &format!("{header} fn take(x:C){{if false{{let y=x.value;}}}}"),
        "E3012",
    );
    rejects(
        &format!("{header} fn main()->Item{{return C{{value:Item{{tag:1}}}}.value;}}"),
        "E3012",
    );
    rejects(&format!("{RESOURCE} class Guard<T>{{value:T,drop(&mut self) where T:allow drop{{}}}} fn take<T>(x:Guard<T>)->T{{return x.value;}}"),"E3012");
}
#[test]
fn borrowed_and_embedded_paths_keep_the_destructor_partial_move_barrier() {
    let header = "class Item{tag:usize} class C{value:Item,drop(&mut self){}}";
    rejects(
        &format!("{header} fn f(p:&mut C){{let x=p.value;}}"),
        "E3012",
    );
    rejects(&format!("{header} fn view(p:&C)->&C ensures borrows{{return <- p;}}{{return p;}} fn f(p:&C){{if false{{let x=view(p).value;}}}}"),"E3012");
    rejects(
        &format!("{header} struct Outer{{..C}} fn f(x:Outer)->Item{{return x.C.value;}}"),
        "E3012",
    );
}
#[test]
fn unused_and_unreachable_destructor_bodies_have_ordinary_type_checks() {
    rejects(
        "class C{tag:usize,drop(&mut self){let invalid:bool=7;}} fn main(){}",
        "E2001",
    );
    rejects(
        "class C{tag:usize,drop(&mut self){if false{return true;}}} fn main(){}",
        "E2001",
    );
    rejects("class C<T>{value:T,drop(&mut self) where T:Copy {let bad:usize=self.value+1;}} fn main(){}","E2001");
}
#[test]
fn refined_bounds_and_shadowed_owner_names_reach_the_cleanup_boundary() {
    checked_boundary("class Guard<T>{value:T,drop(&mut self) where T:allow drop{}} fn main(){let g=Guard::<usize>{value:1};}");
    checked_boundary("fn copy<T:Copy>(x:T)->T{return x;} class C<T:Copy,U:allow drop>{left:T,right:U,drop(&mut self) where T:allow drop && U:Copy {let v=copy(self.left);let w=copy(self.right);}} fn main(){}");
    checked_boundary("class C<C>{value:C,drop(&mut self) where C:Copy {let a=self.value;let b=self.value;}} fn main(){let x=C::<usize>{value:3};}");
    checked_boundary(&format!("{RESOURCE} class Marker<T>{{tag:usize,drop(&mut self){{}}}} fn main(){{let m=Marker::<Ticket +Live>{{tag:1}};}}"));
}
#[test]
fn whole_moves_copy_projections_and_atomic_replacements_remain_legal() {
    checked_boundary("class C{tag:usize,drop(&mut self){}} fn pass(x:C)->C{return x;} fn make()->C{return C{tag:1};} fn main()->usize{let x=pass(make());let tag=make().tag;return x.tag+tag;}");
    checked_boundary("class Item{tag:usize,drop(&mut self){}} struct Outer{value:Item} fn take(x:Outer)->Item{return x.value;} fn main(){}");
    checked_boundary("class C{tag:usize,drop(&mut self){}} fn exchange(p:&mut C,x:C)->C{return replace(p,x);} fn main(){let mut c=C{tag:1};let old=exchange(&mut c,C{tag:2});}");
    checked_boundary("class Zero{drop(&mut self){}} fn main(){let z=Zero{};}");
    checked_boundary("class Item{tag:usize,drop(&mut self){}} class C{value:Item,drop(&mut self){let old=replace(&mut self.value,Item{tag:9});}} fn main(){}");
}
#[test]
fn planned_invalid_cases_are_rejected_and_native_lowering_is_gated() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/planned/destruction");
    for (file, code) in [
        ("partial_custom", "E3012"),
        ("conditional_empty", "E3002"),
        ("linear_destructor", "E2014"),
    ] {
        rejects(
            &std::fs::read_to_string(root.join(format!("{file}.cappu"))).unwrap(),
            code,
        );
    }
    for file in [
        "scope_order",
        "return_parameters",
        "partial_struct",
        "conditional_enabled",
        "zero_storage",
    ] {
        checked_boundary(&std::fs::read_to_string(root.join(format!("{file}.cappu"))).unwrap());
    }
    let source = "class C{tag:usize,drop(&mut self){}} fn main(){}";
    for result in [
        emit_coq(source, &BTreeMap::new()),
        emit_call_coq(source, &BTreeMap::new()),
    ] {
        assert_eq!(result.unwrap_err().category, Category::Unsupported);
    }
}
