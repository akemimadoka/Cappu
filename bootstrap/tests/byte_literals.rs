//! B7 / S3 byte literals (spec v0.4.28 §4.1, L92): `b'c'` is a u8 constant
//! with a fixed type; malformed forms are lexical errors and the unprefixed
//! `'c'` and byte strings `b"..."` stay reserved.
mod common;

use cappu_bootstrap::{compile, native::BuildConfig, runtime::Config, Category};
use std::process::Command;

fn rejects(source: &str, category: Category, code: &str) -> String {
    let error = compile(source).unwrap_err();
    assert_eq!((error.category, error.code), (category, code), "{error:?}");
    error.message
}

fn interpreted(main: &str) -> String {
    compile(main)
        .unwrap()
        .run("main", Config::default())
        .unwrap()
        .to_json()
}

#[test]
fn byte_literals_have_their_ascii_values_on_both_backends() {
    let cases = [
        ("b'A'", 65),
        ("b'\\n'", 10),
        ("b'\\r'", 13),
        ("b'\\t'", 9),
        ("b'\\0'", 0),
        ("b'\\\\'", 92),
        ("b'\\''", 39),
        ("b'\\\"'", 34),
        ("b'\"'", 34),
        ("b'\\x7f'", 127),
        ("b'\\xFF'", 255),
        ("b' '", 32),
        ("b'~'", 126),
    ];
    // Sum the values with distinct weights so that one swapped value changes
    // the result; check the sum against both the interpreter and native code.
    let mut expected = 0u32;
    let mut body = String::from("let mut sum = 0u32;\n");
    for (index, (literal, value)) in cases.iter().enumerate() {
        expected += (index as u32 + 1) * value;
        body.push_str(&format!(
            "    let v{index}: u8 = {literal};\n    sum = sum + {weight}u32 * (v{index} as u32);\n",
            weight = index + 1
        ));
    }
    let source = format!("fn main() -> u32 {{\n    {body}    return sum;\n}}\n");
    let program = compile(&source).unwrap();
    let json = program.run("main", Config::default()).unwrap().to_json();
    assert!(json.contains(&expected.to_string()), "{json} vs {expected}");
    let dir = common::directory("byte literals");
    let path = dir.join(format!("program{}", std::env::consts::EXE_SUFFIX));
    let out = program
        .build_native("bytes.cappu", &path, &BuildConfig::default())
        .unwrap();
    let native = Command::new(&out.executable).output().unwrap();
    assert!(native.status.success(), "{native:?}");
    assert_eq!(String::from_utf8(native.stdout).unwrap().trim(), json);
}

#[test]
fn byte_literal_type_is_fixed_to_u8() {
    assert_eq!(
        interpreted("fn main() -> u8 { let x: u8 = b'='; return x; }"),
        interpreted("fn main() -> u8 { return 61u8; }")
    );
    assert_eq!(
        interpreted("fn main() -> u32 { return b'A' as u32 + 1; }"),
        interpreted("fn main() -> u32 { return 66u32; }")
    );
    // The type does not follow the context, unlike an unsuffixed literal.
    rejects(
        "fn main() { let y: u32 = b'A'; }",
        Category::InvalidProgram,
        "E2001",
    );
    rejects(
        "fn f(x: usize) {} fn main() { f(b'A'); }",
        Category::InvalidProgram,
        "E2001",
    );
    // Both operands are u8, so the sum overflows and traps like 122u8 + 200.
    let trap = |source: &str| {
        compile(source)
            .unwrap()
            .run("main", Config::default())
            .unwrap_err()
            .code
    };
    assert_eq!(
        trap("fn main() -> u8 { return b'z' + 200; }"),
        trap("fn main() -> u8 { return 122u8 + 200; }")
    );
    // A byte literal may appear wherever a u8 decimal literal may.
    assert_eq!(
        interpreted("fn main() -> bool { let c = 61u8; return c == b'=' && b'a' < b'b'; }"),
        interpreted("fn main() -> bool { return true; }")
    );
}

#[test]
fn malformed_byte_literals_are_lexical_errors() {
    for (literal, message) in [
        ("b''", "empty"),
        ("b'ab'", "exactly one byte"),
        ("b'\\q'", "unknown escape"),
        ("b'\\x4'", "two hex digits"),
        ("b'\\xG0'", "two hex digits"),
        ("b'\\u{41}'", "unknown escape"),
        ("b'\u{e9}'", "printable ASCII"),
        ("b'\t'", "printable ASCII"),
        ("b'A'u8", "no suffix"),
        ("b'A", "exactly one byte"),
        ("b'", "exactly one byte"),
    ] {
        let source = format!("fn main() {{ let x: u8 = {literal}; }}");
        let error = rejects(&source, Category::InvalidProgram, "E0001");
        assert!(error.contains(message), "{literal}: {error}");
    }
    // A newline inside the quotes ends neither the literal nor the line count.
    let error = compile("fn main() {\n    let x: u8 = b'\n';\n}").unwrap_err();
    assert_eq!((error.code, error.span.line), ("E0001", 2));
}

#[test]
fn unprefixed_char_and_byte_string_literals_stay_reserved() {
    for literal in ["'A'", "b 'A'", "b\"AB\"", "\"AB\""] {
        let source = format!("fn main() {{ let x = {literal}; }}");
        rejects(&source, Category::Unsupported, "E0002");
    }
    // A byte string is reported at its `b` prefix, not at the quote.
    let error = compile("fn main() { let x = b\"AB\"; }").unwrap_err();
    assert_eq!((error.code, error.span.column), ("E0002", 21), "{error:?}");
    assert!(error.message.contains("byte string"), "{error:?}");
    // `b` alone stays an identifier.
    assert_eq!(
        interpreted("fn main() -> u8 { let b = 7u8; return b; }"),
        interpreted("fn main() -> u8 { return 7u8; }")
    );
}

#[test]
fn syntax_errors_quote_the_byte_literal_as_written() {
    for (source, found) in [
        ("fn main() -> u8 { return b'A' b'B'; }", "found 'b'B''"),
        ("fn main() b'A' {}", "found 'b'A''"),
        (
            "fn main() -> u8 { return b'\\x41' b'\\n'; }",
            "found 'b'\\n''",
        ),
    ] {
        let message = rejects(source, Category::InvalidProgram, "E0001");
        assert!(message.contains(found), "{source}: {message}");
        assert!(!message.contains("u8'"), "{source}: {message}");
    }
    // A byte literal is never an identifier.
    for source in [
        "fn main() { let b'A' = 1u8; }",
        "struct b'A' { x: u8 }",
        "fn b'A'() {}",
    ] {
        let message = rejects(source, Category::InvalidProgram, "E0001");
        assert!(message.contains("identifier"), "{source}: {message}");
    }
}
