use std::process::Command;

#[test]
fn reports_the_event_that_breaks_position_freshness() {
    let output = Command::new(env!("CARGO_BIN_EXE_ailang"))
        .current_dir(env!("CARGO_MANIFEST_DIR"))
        .args([
            "compare",
            "examples/position.ail",
            "examples/position-regression.ail",
            "examples/late-packet.trace",
        ])
        .output()
        .expect("run AILang");
    let report = String::from_utf8(output.stdout).expect("report is UTF-8");

    assert_eq!(
        output.status.code(),
        Some(1),
        "{report}\n{:?}",
        output.stderr
    );
    for expected in [
        "First behavioral difference at event 2",
        "baseline:  12:00 12:01 P1 (ignored)",
        "candidate: 11:55 12:02 P2 (updated)",
        "baseline: position_stays_fresh PASSED ON TRACE",
        "candidate: position_stays_fresh VIOLATED at event 2",
        "  12:00 12:01 P1\n  11:55 12:02 P2\n",
    ] {
        assert!(report.contains(expected), "missing {expected:?}\n{report}");
    }
}
