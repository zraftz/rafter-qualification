//! Resolve release replay expectations from the authenticated projection, not evidence artifacts.

use std::{collections::BTreeSet, error::Error, path::Path, time::Instant};

use crate::{
    contract::{
        catalog::Catalog,
        profile::{DetectorReplayContract, DetectorReplayPolicy, ProfileManifest},
    },
    evidence::ExecutionPlanReceipt,
    verification::source::SourceVerifier,
};

use super::{plan, DetectorReplayPlan, ReplayEvidence};

const PROFILE: &str = "release";
const REGISTRY: &str = "verification/raft-release-invariants.yaml";
const MANIFEST: &str = "verification/raft-release-invariant-profiles.json";

pub(in crate::verification) fn bind_projected_plan_inputs(
    source: &SourceVerifier,
    plan: &ExecutionPlanReceipt,
) -> Result<(), Box<dyn Error>> {
    bind_profile_paths(&plan.profile, &plan.registry.path, &plan.manifest.path)?;
    source.require_release_projection()?;
    crate::plan::verify_plan_input(&plan.registry, source.source_root())?;
    crate::plan::verify_plan_input(&plan.manifest, source.source_root())?;
    Ok(())
}

fn bind_profile_paths(profile: &str, registry: &str, manifest: &str) -> Result<(), Box<dyn Error>> {
    if profile != PROFILE || registry != REGISTRY || manifest != MANIFEST {
        return Err(
            "release replay requires the tracked release registry and profile paths".into(),
        );
    }
    Ok(())
}

pub(in crate::verification) fn reviewed_projected_manifest(
    source: &SourceVerifier,
) -> Result<ProfileManifest, Box<dyn Error>> {
    source.require_release_projection()?;
    reviewed_inputs(source.source_root()).map(|(_, manifest)| manifest)
}

fn reviewed_inputs(root: &Path) -> Result<(Catalog, ProfileManifest), Box<dyn Error>> {
    let catalog = Catalog::load(&root.join(REGISTRY))?;
    let manifest = ProfileManifest::load(&root.join(MANIFEST))?;
    manifest.validate(&catalog)?;
    Ok((catalog, manifest))
}

pub(in crate::verification) fn prepare_projected_release(
    source: &SourceVerifier,
    declared: &DetectorReplayContract,
    deadline: Instant,
) -> Result<(DetectorReplayPlan, DetectorReplayContract), Box<dyn Error>> {
    source.require_release_projection()?;
    let (catalog, manifest) = reviewed_inputs(source.source_root())?;
    let profile = manifest
        .profiles
        .get(PROFILE)
        .ok_or("authenticated manifest has no release profile")?;
    let contract = &manifest
        .verifiers
        .get(PROFILE)
        .ok_or("authenticated manifest has no release replay contract")?
        .detector_replay;
    if contract != declared
        || contract.policy != DetectorReplayPolicy::AuthenticatedProjectedReleaseFreshExecutionV1
    {
        return Err("release replay policy differs from the authenticated release contract".into());
    }

    let replay = plan::build_inventory(&catalog, profile, source.source_root(), Some(deadline))?;
    let required = plan::required_evidence(&catalog, profile);
    let registry_packages = source.authenticated_registry_packages()?;
    if required.is_empty()
        || replay.fixture_count() == 0
        || replay.target_count() == 0
        || !matches_projected_evidence(&replay, &required)
        || registry_packages == 0
    {
        return Err("authenticated release replay inventory is empty or incomplete".into());
    }

    let mut effective = contract.clone();
    effective.required_inventory_sha256 = replay.inventory_sha256()?;
    effective.required_unique_fixtures = replay.fixture_count();
    effective.required_evidence_bindings = required.len();
    effective.required_targets = replay.target_count();
    effective.required_registry_packages = registry_packages;
    Ok((replay, effective))
}

pub(in crate::verification) fn matches_projected_evidence(
    replay: &DetectorReplayPlan,
    expected: &[ReplayEvidence],
) -> bool {
    replay.evidence_binding_count() == expected.len()
        && replay
            .targets()
            .values()
            .flatten()
            .flat_map(|fixture| &fixture.evidence)
            .collect::<BTreeSet<_>>()
            == expected.iter().collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    use std::collections::BTreeMap;

    use crate::{
        contract::TestIdentity,
        verification::detector_replay::{ReplayFixture, ReplayTarget},
    };

    fn evidence(id: &str) -> ReplayEvidence {
        ReplayEvidence {
            invariant_id: "ST-01".to_owned(),
            evidence_id: id.to_owned(),
        }
    }

    #[test]
    fn release_binding_requires_the_exact_evidence_identities() {
        let identity = TestIdentity {
            package: "rafter".to_owned(),
            target_kind: "lib".to_owned(),
            target: "rafter".to_owned(),
            test_name: "tests::example".to_owned(),
        };
        let target = ReplayTarget::from(&identity);
        let fixture = ReplayFixture {
            identity,
            fixture: "example".to_owned(),
            fixture_path: "src/lib.rs".into(),
            fixture_sha256: "fixture".to_owned(),
            detector: "detector".to_owned(),
            detector_path: "src/lib.rs".into(),
            detector_sha256: "detector".to_owned(),
            registered_identity: "registered".to_owned(),
            source_graph_sha256: "source graph".to_owned(),
            expected_witnesses: BTreeMap::new(),
            evidence: vec![evidence("first"), evidence("second")],
        };
        let replay =
            DetectorReplayPlan::from_test_targets(BTreeMap::from([(target, vec![fixture])]));
        assert!(matches_projected_evidence(
            &replay,
            &[evidence("first"), evidence("second")]
        ));
        assert!(!matches_projected_evidence(
            &replay,
            &[evidence("first"), evidence("wrong")]
        ));
        assert!(!matches_projected_evidence(
            &replay,
            &[evidence("first"), evidence("first")]
        ));
    }

    #[test]
    fn release_binding_refuses_legacy_and_alternate_policy_paths() {
        assert!(bind_profile_paths(PROFILE, REGISTRY, MANIFEST).is_ok());
        assert!(bind_profile_paths("pr", REGISTRY, MANIFEST).is_err());
        assert!(
            bind_profile_paths(PROFILE, "verification/raft-invariants.yaml", MANIFEST).is_err()
        );
        assert!(bind_profile_paths(PROFILE, REGISTRY, "fixtures/profiles.json").is_err());
    }
}
