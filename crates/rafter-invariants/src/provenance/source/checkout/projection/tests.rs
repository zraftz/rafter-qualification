//! Projection validation checks using a real commit-free Git index.

use std::{fs, path::Path, process::Command};

use super::{identity_at, require_clean};
use crate::provenance::source::checkout::StandaloneCommandRunner;

const QUALIFICATION_COMMIT: &str = "1111111111111111111111111111111111111111";
const QUALIFICATION_TREE: &str = "2222222222222222222222222222222222222222";

fn git(root: &Path, arguments: &[&str]) -> String {
    let output = Command::new("git")
        .args(arguments)
        .current_dir(root)
        .output()
        .unwrap();
    assert!(output.status.success(), "{:?}", output.stderr);
    String::from_utf8(output.stdout).unwrap().trim().to_owned()
}

fn projection(root: &Path) -> String {
    git(root, &["init", "--quiet"]);
    let marker = serde_json::json!({
        "schema": 1,
        "qualification": { "commit": QUALIFICATION_COMMIT, "tree": QUALIFICATION_TREE },
    });
    fs::write(root.join("invariant-source.json"), marker.to_string()).unwrap();
    fs::write(root.join("source.rs"), "pub fn original() {}\n").unwrap();
    git(root, &["add", "--", "."]);
    git(root, &["write-tree"])
}

#[test]
fn binds_the_release_tree_to_the_original_qualification_commit() {
    let directory = tempfile::tempdir().unwrap();
    let tree = projection(directory.path());
    let identity = identity_at(directory.path(), &StandaloneCommandRunner, &tree).unwrap();
    assert_eq!(identity.commit, QUALIFICATION_COMMIT);
    assert_eq!(identity.tree, tree);
    require_clean(directory.path(), &StandaloneCommandRunner).unwrap();
}

#[test]
fn rejects_mutated_projected_files_and_index() {
    let directory = tempfile::tempdir().unwrap();
    let root = directory.path();
    let tree = projection(root);
    fs::write(root.join("source.rs"), "pub fn mutated() {}\n").unwrap();
    assert!(require_clean(root, &StandaloneCommandRunner).is_err());

    git(root, &["add", "--", "source.rs"]);
    require_clean(root, &StandaloneCommandRunner).unwrap();
    assert!(identity_at(root, &StandaloneCommandRunner, &tree).is_err());
}

#[test]
fn rejects_untracked_projected_source() {
    let directory = tempfile::tempdir().unwrap();
    let root = directory.path();
    projection(root);
    fs::write(root.join("untracked.rs"), "pub fn untracked() {}\n").unwrap();
    assert!(require_clean(root, &StandaloneCommandRunner).is_err());
}
