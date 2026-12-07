//! Adversarial semantic readback scenarios for the published report set.

use std::{fs, path::Path};

use super::verify_report_set;

#[test]
fn exact_canonical_report_set_passes_semantic_readback() {
    let fixture = fixture();
    verify_report_set(&fixture.output, "pr", &fixture.catalog, &fixture.manifest)
        .expect("canonical report set verifies");
}

#[test]
fn release_evidence_and_report_set_conform_to_schemas() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../verification");
    let catalog = crate::Catalog::load(&root.join("raft-release-invariants.yaml"))
        .expect("load release catalog");
    let manifest = crate::ProfileManifest::load(&root.join("raft-release-invariant-profiles.json"))
        .expect("load release policy");
    let bundles = crate::tests::passing_bundles_for_profile(&catalog, &manifest, "release");
    assert!(bundles.iter().any(|bundle| {
        bundle
            .execution
            .checks
            .iter()
            .filter_map(|check| check.simulator_liveness.as_ref())
            .flat_map(|binding| &binding.reports)
            .any(|report| report.execution_contract.check_kind == "quorum_read")
    }));
    for bundle in &bundles {
        crate::evidence::validate_result_bundle(bundle).expect("release result conforms");
    }

    let report =
        crate::tests::aggregate_unverified(&catalog, &manifest, "release", "abc", &bundles)
            .expect("aggregate release evidence");
    let temp = tempfile::tempdir().expect("release report directory");
    super::super::report::write(&report, &catalog, &manifest, temp.path())
        .expect("write the release report set");
    verify_report_set(temp.path(), "release", &catalog, &manifest)
        .expect("verify the release report set");
}

#[test]
fn malformed_or_internally_inconsistent_json_is_rejected() {
    let fixture = fixture();
    let path = fixture.output.join("pr.json");
    let mut value: serde_json::Value =
        serde_json::from_slice(&fs::read(&path).expect("read report")).expect("decode report");
    value["summary"]["green"] = serde_json::json!(44);
    fs::write(
        &path,
        format!("{}\n", serde_json::to_string_pretty(&value).unwrap()),
    )
    .expect("write inconsistent report");

    let error = verify_report_set(&fixture.output, "pr", &fixture.catalog, &fixture.manifest)
        .expect_err("inconsistent JSON must fail closed")
        .to_string();
    assert!(error.contains("summary does not match"));
}

#[test]
fn markdown_and_junit_status_changes_are_rejected() {
    for (name, from, to) in [
        ("pr.md", "RED", "GREEN"),
        ("pr.xml", "failures=\"44\"", "failures=\"0\""),
    ] {
        let fixture = fixture();
        let path = fixture.output.join(name);
        let source = fs::read_to_string(&path).expect("read projection");
        assert!(source.contains(from), "fixture omitted {from}");
        fs::write(&path, source.replacen(from, to, 1)).expect("write changed projection");

        let error = verify_report_set(&fixture.output, "pr", &fixture.catalog, &fixture.manifest)
            .expect_err("changed projection must fail closed")
            .to_string();
        assert!(error.contains("canonical verdict projection"));
    }
}

struct Fixture {
    _temp: tempfile::TempDir,
    output: std::path::PathBuf,
    catalog: crate::Catalog,
    manifest: crate::ProfileManifest,
}

fn fixture() -> Fixture {
    let (catalog, manifest) = crate::tests::loaded();
    let report = crate::tests::aggregate_unverified(&catalog, &manifest, "pr", "abc123", &[])
        .expect("build complete red report");
    let temp = tempfile::tempdir().expect("report-set fixture");
    let output = temp.path().join("reports");
    super::super::report::write(&report, &catalog, &manifest, &output)
        .expect("write canonical report set");
    Fixture {
        _temp: temp,
        output,
        catalog,
        manifest,
    }
}
