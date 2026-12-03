use std::{path::Path, process::Command};

fn fixture(name: &str) -> std::path::PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../formal/fixtures/aggregate")
        .join(format!("{name}.cappu"))
}

#[test]
fn cli_exports_raw_invalid_signatures_before_frontend_validation() {
    let exe = env!("CARGO_BIN_EXE_cappu");
    let source = fixture("duplicate_route");
    let check = Command::new(exe)
        .arg("check")
        .arg(&source)
        .output()
        .unwrap();
    assert_eq!(check.status.code(), Some(1));
    let export = Command::new(exe)
        .arg("emit-coq-aggregates")
        .arg(source)
        .output()
        .unwrap();
    assert!(export.status.success());
    assert!(export.stderr.is_empty());
    assert!(String::from_utf8(export.stdout)
        .unwrap()
        .contains("[(0,0);(0,1)]"));
}

#[test]
fn cli_rejects_options_projects_and_recursive_types_without_exporting_coq() {
    let exe = env!("CARGO_BIN_EXE_cappu");
    let source = fixture("pair_routes");
    for flag in ["--bind", "--entry", "--fuel"] {
        let export = Command::new(exe)
            .arg("emit-coq-aggregates")
            .arg(&source)
            .args([flag, "anything"])
            .output()
            .unwrap();
        assert_eq!(export.status.code(), Some(2));
        assert!(export.stdout.is_empty());
    }
    let project = Path::new(env!("CARGO_MANIFEST_DIR")).join("../compiler/cappu.toml");
    for source in [fixture("cycle"), project] {
        let export = Command::new(exe)
            .arg("emit-coq-aggregates")
            .arg(source)
            .output()
            .unwrap();
        assert_eq!(export.status.code(), Some(2));
        assert!(export.stdout.is_empty());
        assert!(String::from_utf8(export.stderr).unwrap().contains("E0002"));
    }
}
