const ROOT_WORKSPACE: &str = include_str!("../../../Cargo.toml");
const REFERENCE_WORKSPACE: &str = include_str!("../../Cargo.toml");
const FENCED_LOCK_MANIFEST: &str = include_str!("../Cargo.toml");

#[test]
fn reference_workspace_is_explicitly_isolated_from_the_root() {
    assert!(
        ROOT_WORKSPACE.contains("exclude = [\"reference\"]"),
        "the root workspace must not absorb reference consumers"
    );
    assert!(
        REFERENCE_WORKSPACE.starts_with("[workspace]\n"),
        "reference consumers need their own workspace root"
    );
    assert!(
        REFERENCE_WORKSPACE
            .contains("members = [\"fenced-lock\", \"harness\", \"ledger\", \"sharded-counter\", \"tcp-insecure\"]"),
        "reference consumers must be listed one by one, never globbed"
    );
}

#[test]
fn canonical_consumer_manifest_has_no_checkout_or_internal_hook_dependency() {
    assert!(
        !FENCED_LOCK_MANIFEST.contains("path ="),
        "canonical consumer dependencies must not point into the checkout"
    );
    assert!(
        !FENCED_LOCK_MANIFEST.contains("internal-test-hooks"),
        "reference consumers must not use unpublished internal hooks"
    );
    assert!(
        FENCED_LOCK_MANIFEST.contains("publish = false"),
        "reference consumers are acceptance systems, not published products"
    );
}

#[test]
fn rafter_dependencies_are_pinned_split_repositories() {
    for requirement in [
        "rafter = { git = \"https://github.com/zraftz/rafter.git\", rev = \"e6aa7588d1c2570b13a7a555ca9e86292d2909d0\" }",
        "rafter-app = { git = \"https://github.com/zraftz/rafter-app.git\", rev = \"8025da8dddef2eb8e4388b12e41d5e0bbadd9495\" }",
        "rafter-service = { git = \"https://github.com/zraftz/rafter-app.git\", rev = \"8025da8dddef2eb8e4388b12e41d5e0bbadd9495\" }",
        "rafter-transport-tls = { git = \"https://github.com/zraftz/rafter-transport.git\", rev = \"242441e4caf3368ec7bea3059f0f4c89d39542de\" }",
    ] {
        assert!(
            FENCED_LOCK_MANIFEST.contains(requirement),
            "the canonical manifest must resolve {requirement} like an external user's would"
        );
    }
}

#[test]
fn no_reference_consumer_depends_on_another() {
    assert!(
        !FENCED_LOCK_MANIFEST.contains("rafter-reference-ledger"),
        "reference consumers must not share code with one another"
    );
}
