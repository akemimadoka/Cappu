//! D065 / L99: `type A = { ... };` and `type U = union { ... };` are the
//! transparent shape declarations; the old `struct` / `union` declarations
//! are rejected with a pointer to the new forms, and `type` is reserved.
mod common;

use cappu_bootstrap::{
    compile,
    native::BuildConfig,
    project::compile_project,
    runtime::{Config, Value},
    shape_declarations, Category, IntTy,
};
use std::{fs, process::Command};

fn rejects(source: &str, category: Category, code: &str) -> String {
    let error = compile(source).unwrap_err();
    assert_eq!((error.category, error.code), (category, code), "{error:?}");
    error.message
}

fn returns(source: &str) -> Value {
    compile(source)
        .unwrap()
        .run("main", Config::default())
        .unwrap()
        .value
}

const SHAPES: &str = "type XY = {x:i32,y:i32};
type W = union {n:u32,f:bool};
type Cell<T> = {value:T};
type Outer = {tag:usize,..XY};
fn sum(p:&XY)->i32{return p.x+p.y;}
fn main()->i32{
    let o=Outer{tag:1,XY:XY{x:2,y:3}};
    let c=Cell::<i32>{value:4};
    let w=W{n:5};
    if w.n==5u32 { return sum(&o.XY)+c.value; }
    return 0;
}";

#[test]
fn type_shapes_run_in_the_vm_and_natively() {
    let program = compile(SHAPES).unwrap();
    let expected = program.run("main", Config::default()).unwrap().to_json();
    assert!(expected.contains("\"value\":9"), "{expected}");

    let path =
        common::directory("type shapes").join(format!("program{}", std::env::consts::EXE_SUFFIX));
    let out = program
        .build_native("type_shapes.cappu", &path, &BuildConfig::default())
        .unwrap();
    let native = Command::new(&out.executable).output().unwrap();
    assert!(native.status.success(), "{native:?}");
    assert_eq!(String::from_utf8(native.stdout).unwrap().trim(), expected);
}

#[test]
fn old_struct_and_union_declarations_point_to_the_new_forms() {
    for (source, keyword, column) in [
        ("struct A {x:i32}\nfn main(){}", "`struct`", 1),
        ("struct Cell<T> {value:T};\nfn main(){}", "`struct`", 1),
        (
            "type B = {y:i32};\nunion U {n:u32,f:bool}\nfn main(){}",
            "`union`",
            1,
        ),
    ] {
        let error = compile(source).unwrap_err();
        assert_eq!(
            (error.category, error.code),
            (Category::InvalidProgram, "E0001"),
            "{error:?}"
        );
        assert_eq!(error.span.column, column, "{error:?}");
        assert!(error.message.starts_with(keyword), "{}", error.message);
        assert!(error.message.contains("type "), "{}", error.message);
    }
    let message = rejects(
        "struct A {x:i32}\nfn main(){}",
        Category::InvalidProgram,
        "E0001",
    );
    assert!(message.contains("class"), "{message}");
}

#[test]
fn old_public_declarations_are_rejected_in_projects() {
    let directory = common::directory("type shapes old pub");
    fs::write(
        directory.join("main.cappu"),
        "pub struct A {x:i32}\nfn main(){}\n",
    )
    .unwrap();
    fs::write(
        directory.join("cappu.toml"),
        "[modules]\n\"main\" = \"main.cappu\"\n",
    )
    .unwrap();
    let Err(error) = compile_project(&directory.join("cappu.toml")) else {
        panic!("old pub struct accepted");
    };
    assert_eq!(error.diagnostic.code, "E0001", "{error:?}");
    // At the declaration start, `pub` included, as F0 reports C5024.
    assert_eq!(
        (error.diagnostic.span.line, error.diagnostic.span.column),
        (1, 1),
        "{error:?}"
    );
    assert!(
        error.diagnostic.message.starts_with("`struct`"),
        "{}",
        error.diagnostic.message
    );
}

#[test]
fn type_is_reserved() {
    for source in [
        "fn main(){let type=1;}",
        "type A = {type:i32}; fn main(){}",
        "fn type(){} fn main(){}",
    ] {
        rejects(source, Category::InvalidProgram, "E0001");
    }
}

#[test]
fn the_migration_locator_still_reads_old_declarations() {
    let source = "struct A {x:i32}\nunion U {n:u32};\ntype B = {y:i32};\nfn main(){}";
    let decls = shape_declarations(source, false).unwrap();
    assert_eq!(
        decls
            .iter()
            .map(|d| (d.union, d.keyword, d.terminated))
            .collect::<Vec<_>>(),
        vec![(false, 0, false), (true, 17, true)]
    );
}

#[test]
fn same_shapes_are_one_type_and_field_order_still_matters() {
    let same = "type XY = {x:i32,y:i32}; type P = {x:i32,y:i32};
        fn f(p:XY)->i32{return p.x+p.y;}
        fn main()->i32{let p=P{x:1,y:2};return f(p);}";
    assert_eq!(returns(same), Value::Integer(3, IntTy::I32));
    let reordered = "type XY = {x:i32,y:i32}; type YX = {y:i32,x:i32};
        fn f(p:&XY)->i32{return p.x;}
        fn main()->i32{let p=YX{y:1,x:2};return f(&p);}";
    let error = compile(reordered).unwrap_err();
    assert_eq!(error.category, Category::InvalidProgram, "{error:?}");
}

#[test]
fn public_type_shapes_cross_modules_as_the_same_shape() {
    let directory = common::directory("type shapes project");
    fs::write(
        directory.join("geo.cappu"),
        "pub type XY = {x:i32,y:i32};\npub fn sum(p:&XY)->i32{return p.x+p.y;}\n",
    )
    .unwrap();
    fs::write(
        directory.join("main.cappu"),
        "import root::geo;\ntype P = {x:i32,y:i32};\nfn main()->i32{let a=geo::XY{x:1,y:2};let b=P{x:3,y:4};return geo::sum(&a)+geo::sum(&b);}\n",
    )
    .unwrap();
    fs::write(
        directory.join("cappu.toml"),
        "[modules]\n\"main\" = \"main.cappu\"\n\"geo\" = \"geo.cappu\"\n",
    )
    .unwrap();
    let project = compile_project(&directory.join("cappu.toml")).unwrap();
    let result = project.program.run("main", Config::default()).unwrap();
    assert_eq!(result.value, Value::Integer(10, IntTy::I32));
}

#[test]
fn non_shape_aliases_are_not_implemented() {
    rejects(
        "type Bytes = Vec<u8>; fn main(){}",
        Category::Unsupported,
        "E0002",
    );
    rejects(
        "type XY = {x:i32}; type Q = XY; fn main(){}",
        Category::Unsupported,
        "E0002",
    );
}

#[test]
fn type_shapes_need_the_equals_sign_and_the_closing_semicolon() {
    rejects(
        "type A {x:i32}; fn main(){}",
        Category::InvalidProgram,
        "E0001",
    );
    rejects(
        "type A = {x:i32} fn main(){}",
        Category::InvalidProgram,
        "E0001",
    );
    rejects(
        "type A = union {x:i32} fn main(){}",
        Category::InvalidProgram,
        "E0001",
    );
}

#[test]
fn self_referencing_type_shapes_have_no_finite_layout() {
    rejects(
        "type Node = {value:i32,next:Option<Owned<Node>>}; fn main(){}",
        Category::InvalidProgram,
        "E1004",
    );
    rejects(
        "type A = {b:B}; type B = {a:A}; fn main(){}",
        Category::InvalidProgram,
        "E1004",
    );
}
