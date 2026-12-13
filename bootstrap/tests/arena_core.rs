//! D056 unit 2a acceptance: the Stage 0 minimal region core. `Arena<@r>`
//! owners carry rigid brands; `arena_new()` / `arena_reset(..)` open fresh
//! identities at a local binding; brands cannot escape through results,
//! fields, containers, type parameters or outer variables; and destruction
//! frees the whole region with identical VM / C11 behaviour.
mod common;

use std::{
    fs,
    path::PathBuf,
    process::{Command, Output},
};

fn cappu() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_cappu"))
}

fn project(modules: &[(&str, &str)], label: &str) -> PathBuf {
    let dir = common::directory(label);
    let mut manifest = String::from("[modules]\n");
    for (name, source) in modules {
        manifest.push_str(&format!("{name} = \"{name}.cappu\"\n"));
        fs::write(dir.join(format!("{name}.cappu")), source).unwrap();
    }
    fs::write(dir.join("cappu.toml"), manifest).unwrap();
    dir.join("cappu.toml")
}

fn succeed(output: Output, what: &str) -> (String, String) {
    assert!(
        output.status.success(),
        "{what} failed: stdout={} stderr={}",
        String::from_utf8_lossy(&output.stdout),
        String::from_utf8_lossy(&output.stderr)
    );
    (
        String::from_utf8(output.stdout).unwrap().trim().to_owned(),
        String::from_utf8(output.stderr)
            .unwrap()
            .replace("\r\n", "\n"),
    )
}

/// Run on the VM and as an actual C11 binary; stdout and heap trace must match.
fn parity(modules: &[(&str, &str)], label: &str) -> (String, String, String) {
    let manifest = project(modules, label);
    let vm = succeed(
        Command::new(cappu())
            .arg("run")
            .arg(&manifest)
            .args(["--trace-heap", "yes"])
            .output()
            .unwrap(),
        "VM",
    );
    let exe = manifest
        .parent()
        .unwrap()
        .join(format!("app{}", std::env::consts::EXE_SUFFIX));
    succeed(
        Command::new(cappu())
            .arg("build")
            .arg(&manifest)
            .arg("-o")
            .arg(&exe)
            .output()
            .unwrap(),
        "build",
    );
    let native = succeed(
        Command::new(&exe)
            .args(["--trace-heap", "yes"])
            .output()
            .unwrap(),
        "native",
    );
    assert_eq!(native, vm, "VM and C11 stdout / heap trace must match");
    let c = fs::read_to_string(exe.with_extension("c")).unwrap();
    (vm.0, vm.1, c)
}

fn rejects(source: &str, label: &str, code: &str, message: &str) {
    let manifest = project(&[("main", source)], label);
    let output = Command::new(cappu())
        .arg("check")
        .arg(&manifest)
        .output()
        .unwrap();
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(
        !output.status.success() && stderr.contains(&format!("error[{code}]")),
        "{label}: expected {code}, got: {stderr}"
    );
    assert!(
        stderr.contains(message),
        "{label}: expected '{message}', got: {stderr}"
    );
}

const HELPERS: &str = r#"
fn touch<@r>(a: &Arena<@r>) -> i32 { return 1; }
fn same<@r>(a: &Arena<@r>, b: &Arena<@r>) -> i32 { return 2; }
fn id<T>(x: T) -> T { return x; }
fn pass<@p>(a: Arena<@p>) -> Arena<@p> { return a; }
fn mix<@m>(a: Arena<@m>, b: Arena<@m>) -> i32 { return 0; }
class PhantomClass<T> { pub x: i32 }
type PhantomStruct<T> = { x: i32 };
"#;

#[test]
fn arena_brands_reset_and_cleanup_match_on_both_backends() {
    let lib = r#"
pub fn touch<@r>(a: &Arena<@r>) -> i32 { return 1; }
pub fn same<@r>(a: &Arena<@r>, b: &Arena<@r>) -> i32 { return 2; }
pub fn pass<@r>(a: Arena<@r>) -> Arena<@r> { return a; }
pub fn tag<T, @r>(x: T, a: &Arena<@r>) -> T { let n = touch(a); return x; }
pub fn forward<@r>(a: &mut Arena<@r>) -> i32 { return touch(a) + 10; }
pub fn consume<@r>(a: Arena<@r>) -> i32 { return 100; }
pub fn cycle<@r>(a: Arena<@r>) -> i32 {
    let b = arena_reset(a);
    let mut c = arena_reset(b);
    let k = forward(&mut c);
    return consume(c) + k;
}
"#;
    let main = r#"
import root::lib as lib;

fn main() -> i32 {
    let mut total = 0;
    let mut n = 0;
    while n < 3 {
        // One source site, a new region on every iteration.
        let a = arena_new();
        total = total + lib::touch(&a);
        n = n + 1;
    }
    let a = arena_new();
    let mut b = lib::pass(a);
    total = total + lib::same(&b, &b) + lib::tag(5, &b) + lib::forward(&mut b);
    let c = arena_reset(b);
    let d = arena_new();
    return total + lib::touch(&c) + lib::touch(&d) + lib::cycle(d);
}
"#;
    let (stdout, trace, c) = parity(&[("main", main), ("lib", lib)], "arena_core_parity");
    // 3 + 2 + 5 + 11 + 1 + 1 + (100 + 11)
    assert!(
        stdout.contains("\"value\":134"),
        "unexpected stdout: {stdout}"
    );
    // Unit 2a places nothing in a region, so no backing chunk is requested.
    assert!(trace.is_empty(), "unexpected heap events: {trace}");
    let ptr = std::mem::size_of::<usize>();
    assert!(
        c.contains("typedef cp_arena cp_t")
            && c.contains(&format!("== {ptr} && _Alignof(cp_t"))
            && c.contains("Cappu arena layout mismatch"),
        "expected a 1*usize static assertion for Arena<@r>"
    );
    // Brands are static: every Arena<@r> shares one cleanup helper.
    assert_eq!(c.matches("cp_arena_release(ctx, value").count(), 1);
}

#[test]
fn nested_branded_calls_bind_the_caller_brands() {
    let main = r#"
fn pass<@p>(a: Arena<@p>) -> Arena<@p> { return a; }
fn consume<@c>(a: Arena<@c>) -> i32 { return 3; }
fn touch<@r>(a: &Arena<@r>) -> i32 { return 1; }
fn view<@v>(a: &Arena<@v>) -> &Arena<@v> ensures borrows { return <- a; } { return a; }
fn twice<@s>(a: Arena<@s>) -> i32 { return consume(pass(pass(a))); }
fn main() -> i32 {
    let a = arena_new();
    let n = touch(view(&a));
    let b = pass(pass(a));
    return n + consume(pass(b)) + twice(arena_new());
}
"#;
    let (stdout, trace, _) = parity(&[("main", main)], "arena_core_nested");
    assert!(
        stdout.contains("\"value\":7"),
        "unexpected stdout: {stdout}"
    );
    assert!(trace.is_empty(), "unexpected heap events: {trace}");
}

#[test]
fn region_identities_cannot_be_mixed_forged_or_escape() {
    let cases: &[(&str, &str, &str, &str)] = &[
        (
            "mixed_arenas",
            "fn main() -> i32 { let a = arena_new(); let b = arena_new(); return same(&a, &b); }",
            "E2018",
            "is bound to both",
        ),
        (
            "reassign_new",
            "fn main() -> i32 { let mut x = arena_new(); x = arena_new(); return touch(&x); }",
            "E2018",
            "distinct region identities",
        ),
        (
            "reassign_reset",
            "fn main() -> i32 { let mut x = arena_new(); x = arena_reset(x); return touch(&x); }",
            "E2018",
            "distinct region identities",
        ),
        (
            "return_fresh",
            "fn leak<@r>(x: &Arena<@r>) -> Arena<@r> { return arena_new(); }",
            "E2018",
            "distinct region identities",
        ),
        (
            "swap_params",
            "fn f<@r, @s>(a: Arena<@r>, b: &Arena<@s>) -> Arena<@s> { return a; }",
            "E2018",
            "distinct region identities",
        ),
        (
            "forged_result",
            "fn make<@r>() -> Arena<@r> { return arena_new(); }",
            "E2018",
            "cannot let its caller choose",
        ),
        (
            "undeclared_param",
            "fn f(a: &Arena<@r>) -> i32 { return 1; }",
            "E2018",
            "undeclared region brand @r",
        ),
        (
            "undeclared_let",
            "fn main() -> i32 { let a: Arena<@q> = arena_new(); return 0; }",
            "E2018",
            "undeclared region brand @q",
        ),
        (
            "name_fresh",
            "fn g<@r>(x: &Arena<@r>) -> i32 { let a: Arena<@r> = arena_new(); return 0; }",
            "E2018",
            "distinct region identities",
        ),
        (
            "field",
            "type Holder = { a: Arena<@r> };",
            "E2018",
            "Arena<@r> is only accepted directly",
        ),
        (
            "record_brand",
            "type Holder<@r> = { a: i32 };",
            "E2018",
            "only accepted on functions",
        ),
        (
            "option_param",
            "fn f<@r>(o: Option<Arena<@r>>) -> i32 { return 1; }",
            "E2018",
            "Arena<@r> is only accepted directly",
        ),
        (
            "option_value",
            "fn main() -> i32 { let o = Some(arena_new()); return 0; }",
            "E2018",
            "would hide a region brand",
        ),
        (
            "vec_element",
            "fn f<@r>(a: Arena<@r>) -> i32 { let v = vec_new::<Arena<@r>>(); return 0; }",
            "E2018",
            "would hide a region brand",
        ),
        (
            "heap_payload",
            "fn f<@r>(a: Arena<@r>) -> i32 { let s = heap_reserve::<Arena<@r>>(); return 0; }",
            "E2018",
            "would hide a region brand",
        ),
        (
            "type_parameter",
            "fn main() -> i32 { let a = id(arena_new()); return 0; }",
            "E2018",
            "cannot instantiate a type parameter",
        ),
        (
            "nested_mixed",
            "fn main() -> i32 { let a = arena_new(); let b = arena_new(); return mix(pass(a), pass(b)); }",
            "E2018",
            "is bound to both",
        ),
        (
            "phantom_class_undeclared",
            "fn make() -> PhantomClass<Arena<@ghost>> { return PhantomClass::<Arena<@ghost>> { x: 4 }; }",
            "E2018",
            "cannot instantiate a type parameter",
        ),
        (
            "phantom_class_declared",
            "fn make<@r>(a: &Arena<@r>) -> PhantomClass<Arena<@r>> { return PhantomClass::<Arena<@r>> { x: 4 }; }",
            "E2018",
            "cannot instantiate a type parameter",
        ),
        (
            "phantom_struct",
            "fn f<@r>(a: &Arena<@r>, p: PhantomStruct<Arena<@r>>) -> i32 { return p.x; }",
            "E2018",
            "cannot instantiate a type parameter",
        ),
        (
            "phantom_struct_construct_undeclared",
            "fn main() -> i32 { let p = PhantomStruct::<Arena<@ghost>> { x: 4 }; return p.x; }",
            "E2018",
            "cannot instantiate a type parameter",
        ),
        (
            "phantom_struct_construct_declared",
            "fn f<@r>(a: &Arena<@r>) -> i32 { let p = PhantomStruct::<Arena<@r>> { x: 4 }; return p.x; }",
            "E2018",
            "cannot instantiate a type parameter",
        ),
        (
            "phantom_class_construct",
            "fn main() -> i32 { let p = PhantomClass::<Arena<@ghost>> { x: 4 }; return p.x; }",
            "E2018",
            "cannot instantiate a type parameter",
        ),
        (
            "non_brand_argument",
            "fn f(a: Arena<i32>) -> i32 { return 1; }",
            "E2018",
            "exactly one region brand argument",
        ),
        (
            "duplicate_brand",
            "fn f<@r, @r>(a: &Arena<@r>) -> i32 { return 1; }",
            "E1001",
            "duplicate region brand parameter",
        ),
        (
            "use_after_reset",
            "fn main() -> i32 { let a = arena_new(); let b = arena_reset(a); return touch(&a); }",
            "E3001",
            "after move",
        ),
        (
            "move_twice",
            "fn main() -> i32 { let a = arena_new(); let b = a; let c = a; return 0; }",
            "E3001",
            "already moved",
        ),
    ];
    for (label, body, code, message) in cases {
        rejects(
            &format!("{HELPERS}\n{body}\n"),
            &format!("arena_core_{label}"),
            code,
            message,
        );
    }
}
