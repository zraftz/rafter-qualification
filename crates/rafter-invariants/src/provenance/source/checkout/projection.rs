//! Trusted release projection identity for an independently reproduced Git tree.

use std::{env, error::Error, path::Path};

use serde::Deserialize;

use super::{command_output_at, command_output_raw_at, CheckoutCommandRunner};

pub(crate) const TREE_ENV: &str = "RAFTER_INVARIANT_SOURCE_TREE";
pub(crate) const CONTRACT: &str = "git-projected-worktree-raw-v1";

#[derive(Debug, Eq, PartialEq)]
pub(super) struct Identity {
    pub(super) commit: String,
    pub(super) tree: String,
}

#[derive(Deserialize)]
struct SourceManifest {
    schema: u32,
    qualification: Qualification,
}

#[derive(Deserialize)]
struct Qualification {
    commit: String,
    tree: String,
}

pub(super) fn expected_tree() -> Result<Option<String>, Box<dyn Error>> {
    match env::var(TREE_ENV) {
        Ok(tree) if is_git_oid(&tree) => Ok(Some(tree)),
        Ok(_) | Err(env::VarError::NotUnicode(_)) => {
            Err(format!("{TREE_ENV} must be an exact lowercase Git object ID").into())
        }
        Err(env::VarError::NotPresent) => Ok(None),
    }
}

pub(super) fn identity_at(
    root: &Path,
    runner: &impl CheckoutCommandRunner,
    expected: &str,
) -> Result<Identity, Box<dyn Error>> {
    let actual = command_output_at(
        runner,
        "git",
        &["--no-replace-objects", "write-tree"],
        false,
        root,
    )?;
    if actual != expected {
        return Err("projected source index differs from the independently pinned Git tree".into());
    }
    let marker = format!("{expected}:invariant-source.json");
    let bytes = command_output_raw_at(
        runner,
        "git",
        &["--no-replace-objects", "cat-file", "blob", &marker],
        false,
        root,
    )?;
    let manifest: SourceManifest = serde_json::from_str(&bytes)?;
    if manifest.schema != 1
        || !is_git_oid(&manifest.qualification.commit)
        || !is_git_oid(&manifest.qualification.tree)
    {
        return Err("invalid qualification identity in the projected source manifest".into());
    }
    Ok(Identity {
        commit: manifest.qualification.commit,
        tree: actual,
    })
}

pub(super) fn require_clean(
    root: &Path,
    runner: &impl CheckoutCommandRunner,
) -> Result<(), Box<dyn Error>> {
    command_output_at(
        runner,
        "git",
        &["--no-replace-objects", "diff-files", "--quiet", "--"],
        true,
        root,
    )
    .map_err(|error| format!("projected source differs from its tracked index: {error}"))?;
    let extras = command_output_raw_at(
        runner,
        "git",
        &[
            "--no-replace-objects",
            "ls-files",
            "-z",
            "--others",
            "--exclude-standard",
        ],
        true,
        root,
    )?;
    if extras.is_empty() {
        Ok(())
    } else {
        Err("projected source contains unexpected untracked files".into())
    }
}

fn is_git_oid(value: &str) -> bool {
    matches!(value.len(), 40 | 64)
        && value
            .bytes()
            .all(|byte| byte.is_ascii_hexdigit() && !byte.is_ascii_uppercase())
}

#[cfg(test)]
mod tests;
