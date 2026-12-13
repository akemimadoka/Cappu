//! `vec_new` / `vec_new_in` take their element type from the result context
//! (§2.7), exactly as if `::<T>` were written; without a context they still
//! require explicit type arguments.

use cappu_bootstrap::compile;

fn ir(source: &str) -> String {
    compile(source)
        .unwrap_or_else(|error| panic!("{error:?}\n{source}"))
        .emit_ir()
        .unwrap()
}

/// The inferred form checks and produces the same IR as the explicit one.
fn same_as_explicit(inferred: &str, explicit: &str) {
    let got = ir(inferred);
    assert_eq!(got, ir(explicit), "{inferred}");
    assert!(got.contains("vec_new"), "{got}");
}

fn rejected(source: &str, code: &str) {
    let error = compile(source).expect_err(source);
    assert_eq!(error.code, code, "{error:?}");
}

#[test]
fn element_type_comes_from_the_result_context() {
    let cases = [
        // Return.
        (
            "fn f() -> Vec<u32> { return vec_new(); }\nfn main() -> usize { let v = f(); return vec_len(&v); }",
            "fn f() -> Vec<u32> { return vec_new::<u32>(); }\nfn main() -> usize { let v = f(); return vec_len(&v); }",
        ),
        // Record field initializer.
        (
            "class B { pub v: Vec<u8> }\nfn main() -> usize { let b = B { v: vec_new() }; return vec_len(&b.v); }",
            "class B { pub v: Vec<u8> }\nfn main() -> usize { let b = B { v: vec_new::<u8>() }; return vec_len(&b.v); }",
        ),
        // Annotated local.
        (
            "fn main() -> usize { let mut v: Vec<u32> = vec_new(); let _p = vec_try_push(&mut v, 1u32); return vec_len(&v); }",
            "fn main() -> usize { let mut v: Vec<u32> = vec_new::<u32>(); let _p = vec_try_push(&mut v, 1u32); return vec_len(&v); }",
        ),
        // Assignment to an existing local.
        (
            "fn main() -> usize { let mut v = vec_new::<u32>(); v = vec_new(); return vec_len(&v); }",
            "fn main() -> usize { let mut v = vec_new::<u32>(); v = vec_new::<u32>(); return vec_len(&v); }",
        ),
        // Call argument.
        (
            "fn take(v: Vec<u8>) -> usize { return vec_len(&v); }\nfn main() -> usize { return take(vec_new()); }",
            "fn take(v: Vec<u8>) -> usize { return vec_len(&v); }\nfn main() -> usize { return take(vec_new::<u8>()); }",
        ),
        // A type parameter inside a generic body, before monomorphization.
        (
            "fn mk<T>() -> Vec<T> { return vec_new(); }\nfn main() -> usize { let v = mk::<u8>(); return vec_len(&v); }",
            "fn mk<T>() -> Vec<T> { return vec_new::<T>(); }\nfn main() -> usize { let v = mk::<u8>(); return vec_len(&v); }",
        ),
        // Region-allocated vector.
        (
            "fn mk<@r>(h: ArenaHandle<@r>) -> Vec<u32, ArenaHandle<@r>> { return vec_new_in(h); }\nfn main() -> usize { let a = arena_new(); let v = mk(arena_handle(&a)); return vec_len(&v); }",
            "fn mk<@r>(h: ArenaHandle<@r>) -> Vec<u32, ArenaHandle<@r>> { return vec_new_in::<u32>(h); }\nfn main() -> usize { let a = arena_new(); let v = mk(arena_handle(&a)); return vec_len(&v); }",
        ),
    ];
    for (inferred, explicit) in cases {
        same_as_explicit(inferred, explicit);
    }
}

#[test]
fn without_a_vector_context_explicit_arguments_are_still_required() {
    // No context, even when a later push would fix the element type.
    rejected("fn main() { let v = vec_new(); }", "E2012");
    rejected(
        "fn main() { let mut v = vec_new(); let _p = vec_try_push(&mut v, 1u32); }",
        "E2012",
    );
    rejected(
        "fn main() -> usize { let a = arena_new(); let v = vec_new_in(arena_handle(&a)); return vec_len(&v); }",
        "E2012",
    );
    // A context that is not a vector is a type mismatch, as with `::<T>`.
    rejected("fn f() -> u32 { return vec_new(); }\nfn main() {}", "E2001");
    rejected(
        "fn f() -> u32 { return vec_new::<u8>(); }\nfn main() {}",
        "E2001",
    );
    // At most one type argument; the other operations still take none.
    rejected("fn main() { let v = vec_new::<u8, u8>(); }", "E2012");
    rejected(
        "fn main() { let v = vec_new::<u8>(); let n = vec_len::<u8>(&v); }",
        "E2012",
    );
}
