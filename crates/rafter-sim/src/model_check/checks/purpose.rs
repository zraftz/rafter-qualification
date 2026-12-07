//! Checks that require a specific situation to have actually been reached.
//!
//! An exhaustive run that never reaches its purpose — a production-config
//! commit, a blocked one-batch window, a completed quorum read — is reported
//! as coverage-not-reached rather than a pass, so a check cannot go green by
//! exploring a state space in which its property is vacuous.

use rafter::{NodeConfig, NodeId};

use crate::Cluster;

use super::super::{
    catalog,
    explorers::CommitSafetyExplorer,
    helpers::{self, summarize},
    observations::Observation,
    scheduling::Operation,
    state::{apply_to_state, ExplorationState},
    Bounds, Failure, FailureKind, StateSummary, Summary,
};

use super::{bounded::check_raft_commit_safety, read::check_raft_read_index_safety};

/// Preserves the full production-config exploration and adds a reached
/// production transition that must advance a real commit index.
///
/// # Errors
///
/// Returns [`Failure`] for a protocol violation, harness error, or missing
/// production-config commit witness.
pub fn check_raft_production_config_commit_safety(
    configs: Vec<NodeConfig>,
    bounds: Bounds,
) -> Result<Summary, Failure> {
    let initial_state = summarize(&Cluster::new(configs.clone()));
    let exhaustive = check_raft_commit_safety(configs.clone(), bounds)?;

    let mut witness_state = ExplorationState::new(Cluster::new(configs));
    helpers::elect_node_one_in_state(&mut witness_state);
    let mut witness_explorer = CommitSafetyExplorer::new(Bounds::new(0));
    let mut trace = Vec::new();
    witness_explorer.explore(&witness_state, &mut trace, 0)?;

    require_observation(
        exhaustive.combined(witness_explorer.summary()),
        Observation::ProductionConfigCommitObserved,
        catalog::CM_01_COMMIT_INDEX_MONOTONICITY_AND_BOUNDS,
        initial_state,
    )
}

/// Requires the exhaustive commit exploration to reach a second application
/// proposal blocked by an occupied one-batch replication window.
///
/// # Errors
///
/// Returns [`Failure`] for a protocol violation, harness error, or missing
/// window-one backpressure witness.
pub fn check_raft_window_one_backpressure_safety(
    configs: Vec<NodeConfig>,
    bounds: Bounds,
) -> Result<Summary, Failure> {
    let initial_state = summarize(&Cluster::new(configs.clone()));
    let summary = check_raft_commit_safety(configs, bounds)?;
    require_observation(
        summary,
        Observation::WindowOneBackpressureObserved,
        catalog::LG_01_LEADER_APPEND_ONLY,
        initial_state,
    )
}

/// Requires registered reads and checks that requesting a lease never reuses
/// a previously confirmed quorum to grant the next read locally.
///
/// # Errors
///
/// Returns [`Failure`] for a protocol violation, harness error, or missing
/// fresh-quorum read.
pub fn check_raft_quorum_read_safety(
    configs: Vec<NodeConfig>,
    bounds: Bounds,
) -> Result<Summary, Failure> {
    let configs: Vec<_> = configs
        .into_iter()
        .map(|config| config.with_lease_reads(true))
        .collect();
    let leader = NodeId(1);
    let needs_remote_quorum = configs
        .iter()
        .any(|config| config.id() == leader && config.quorum_size() > 1);
    let mut state = ExplorationState::new(Cluster::new(configs.clone()));
    helpers::elect_node_one_in_state(&mut state);
    helpers::propose_to_node_one_and_deliver_in_state(&mut state);
    for request_id in 1..=2 {
        let granted_before = state.cluster().read_grants().len();
        apply_to_state(
            &mut state,
            Operation::ReadIndex {
                to: leader,
                request_id,
            },
        );
        if state.cluster().read_lease_active(leader)
            || (needs_remote_quorum && state.cluster().read_grants().len() != granted_before)
        {
            return Err(Failure {
                kind: FailureKind::InvariantViolation,
                invariant: catalog::RD_05_QUORUM_READS_WITH_LEASES_DISABLED,
                message: format!("read {request_id} reused a prior quorum or activated a lease"),
                trace: Vec::new(),
                state: summarize(state.cluster()),
            });
        }
        helpers::deliver_all_in_state(&mut state);
        if state.cluster().read_lease_active(leader)
            || state.cluster().read_grants().len() != granted_before + 1
            || state.cluster().read_grants()[granted_before].request_id != request_id
        {
            return Err(Failure {
                kind: FailureKind::CoverageNotReached,
                invariant: catalog::RD_05_QUORUM_READS_WITH_LEASES_DISABLED,
                message: format!(
                    "expected exactly one fresh-quorum grant for read {request_id} and no lease"
                ),
                trace: Vec::new(),
                state: summarize(state.cluster()),
            });
        }
    }
    let mut summary = require_observation(
        check_raft_read_index_safety(configs, bounds)?,
        Observation::RegisteredReadGrants,
        catalog::RD_03_READ_BARRIER_COVERS_COMMITTED_FLOOR,
        summarize(state.cluster()),
    )?;
    if needs_remote_quorum {
        summary
            .observations
            .mark(Observation::RequestedLeaseFreshQuorumObserved);
    }
    Ok(summary)
}

pub(super) fn require_observation(
    summary: Summary,
    observation: Observation,
    invariant: &'static str,
    state: StateSummary,
) -> Result<Summary, Failure> {
    if summary.observations.contains(observation) {
        return Ok(summary);
    }
    Err(Failure {
        kind: FailureKind::CoverageNotReached,
        invariant,
        message: format!(
            "semantic purpose witness {} was not reached",
            observation.label()
        ),
        trace: Vec::new(),
        state,
    })
}
