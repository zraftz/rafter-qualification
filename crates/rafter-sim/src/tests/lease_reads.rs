//! Requested leases still require fresh quorum confirmation.

use super::helpers::config;
use super::*;

const ELECTION_TIMEOUT_TICKS: u64 = 8;
const LEADER: NodeId = NodeId(1);

fn lease_config(id: u64, peers: &[u64]) -> rafter::NodeConfig {
    config(id, peers, ELECTION_TIMEOUT_TICKS)
        .with_heartbeat_interval_ticks(1)
        .with_lease_reads(true)
}

fn elected_cluster() -> Cluster {
    let mut cluster = Cluster::new(vec![
        lease_config(1, &[2, 3]),
        lease_config(2, &[1, 3]),
        lease_config(3, &[1, 2]),
    ]);
    for _ in 0..ELECTION_TIMEOUT_TICKS {
        cluster.tick(LEADER);
    }
    cluster.deliver_all();
    assert_eq!(cluster.role(LEADER), Role::Leader);
    cluster.propose(LEADER, b"open-for-reads".to_vec());
    cluster.deliver_all();
    assert_eq!(cluster.commit_index(LEADER), cluster.last_log_index(LEADER));
    assert!(!cluster.read_lease_active(LEADER));
    cluster
}

#[test]
fn a_new_read_waits_for_its_own_quorum_round_with_leases_requested() {
    let mut cluster = elected_cluster();

    cluster.read_index(LEADER, 7);
    assert!(cluster.read_grants().is_empty());
    cluster.deliver_all();
    assert_eq!(cluster.read_grants().len(), 1);
    assert_eq!(cluster.read_grants()[0].request_id, 7);

    cluster.read_index(LEADER, 8);
    assert_eq!(cluster.read_grants().len(), 1);
    cluster.deliver_all();
    assert_eq!(cluster.read_grants().len(), 2);
    assert_eq!(cluster.read_grants()[1].request_id, 8);
}

#[test]
fn a_read_cannot_complete_during_leader_isolation() {
    let mut cluster = elected_cluster();

    cluster.read_index(LEADER, 9);
    for _ in 0..(ELECTION_TIMEOUT_TICKS / 2) {
        cluster.tick(LEADER);
        cluster.drop_matching(|envelope| envelope.from == LEADER || envelope.to == LEADER);
    }
    assert_eq!(cluster.role(LEADER), Role::Leader);
    assert!(cluster.read_grants().is_empty());

    cluster.tick(LEADER);
    cluster.deliver_all();
    assert_eq!(cluster.read_grants().len(), 1);
    assert_eq!(cluster.read_grants()[0].request_id, 9);
}
