//! A partition and failover through the published kernel, runtime, app, host, and wire codec.

use std::collections::{BTreeMap, VecDeque};

use rafter::{LocalProposalId, LogIndex, NodeConfig, NodeId, Role};
use rafter_app::{
    group::{GroupInput, RaftGroup},
    proposal::{Proposal, ProposalEvent},
    state_machine::{
        ApplyBatch, ApplyResult, ReadBarrier, ReplicatedStateMachine, SnapshotSupport,
    },
    transport::PeerEnvelope,
};
use rafter_codec::{decode_message, encode_message};
use rafter_multiraft::TypedMultiRaftHost;
use rafter_runtime::DurableRaftNode;
use rafter_storage::InMemoryRaftHardStateStore;

const NODES: [NodeId; 3] = [NodeId(1), NodeId(2), NodeId(3)];
const A: u64 = 1;
const B: u64 = 2;
const ELECTION_TICKS: u64 = 6;

#[test]
fn one_partitioned_group_fails_over_without_stalling_the_other() {
    let mut cluster = Cluster::new();
    cluster.elect(A, NODES[0]);
    cluster.elect(B, NODES[2]);
    cluster.propose(A, NODES[0], 1, 10);
    cluster.propose(B, NODES[2], 1, 100);

    cluster.isolated = Some((A, NODES[0]));
    cluster.propose(A, NODES[0], 2, 999);
    let abandoned = (A, NODES[0]);
    assert!(cluster.events[&abandoned].iter().any(|event| matches!(
        event,
        ProposalEvent::Appended {
            local_proposal_id: LocalProposalId(2),
            ..
        }
    )));
    cluster.propose(B, NODES[2], 2, 200);
    for _ in 0..ELECTION_TICKS {
        cluster.drive(B, NODES[2], GroupInput::Tick);
    }
    for node in NODES {
        assert_eq!(cluster.values[&(B, node)], 200);
    }

    cluster.elect(A, NODES[1]);
    cluster.propose(A, NODES[1], 2, 20);
    assert!(cluster.events[&(A, NODES[1])].iter().any(|event| matches!(
        event,
        ProposalEvent::Applied {
            local_proposal_id: LocalProposalId(2),
            result: 20,
            ..
        }
    )));
    assert_eq!(cluster.values[&abandoned], 10);
    assert!(cluster.dropped > 0);

    cluster.isolated = None;
    for _ in 0..ELECTION_TICKS {
        cluster.drive(A, NODES[1], GroupInput::Tick);
    }
    let events = &cluster.events[&abandoned];
    assert!(events.iter().any(|event| matches!(
        event,
        ProposalEvent::UnknownOutcome {
            local_proposal_id: LocalProposalId(2),
            ..
        }
    )));
    assert!(!events.iter().any(|event| matches!(
        event,
        ProposalEvent::Applied {
            local_proposal_id: LocalProposalId(2),
            ..
        }
    )));
    for node in NODES {
        assert_eq!(cluster.values[&(A, node)], 20);
        assert_eq!(cluster.values[&(B, node)], 200);
    }
}

type Host = TypedMultiRaftHost<u64, u64, u64>;

struct Cluster {
    hosts: BTreeMap<NodeId, Host>,
    outbox: VecDeque<PeerEnvelope<u64>>,
    events: BTreeMap<(u64, NodeId), Vec<ProposalEvent<u64>>>,
    values: BTreeMap<(u64, NodeId), u64>,
    isolated: Option<(u64, NodeId)>,
    dropped: usize,
}

impl Cluster {
    fn new() -> Self {
        let mut hosts = BTreeMap::new();
        for node in NODES {
            let mut host = Host::new();
            for group_id in [A, B] {
                let peers = NODES.into_iter().filter(|peer| *peer != node).collect();
                let config = NodeConfig::new(node, peers, ELECTION_TICKS)
                    .expect("valid voting configuration")
                    .with_election_jitter_ticks(0)
                    .with_pre_vote(false)
                    .with_check_quorum(false);
                let runtime = DurableRaftNode::new(config, InMemoryRaftHardStateStore::new())
                    .expect("open durable runtime backed by in-memory stores");
                host.open_group(
                    group_id,
                    RaftGroup::new(group_id, node, runtime, Value::default()),
                )
                .expect("register independent replica");
            }
            hosts.insert(node, host);
        }
        Self {
            hosts,
            outbox: VecDeque::new(),
            events: BTreeMap::new(),
            values: BTreeMap::new(),
            isolated: None,
            dropped: 0,
        }
    }

    fn elect(&mut self, group: u64, node: NodeId) {
        for _ in 0..ELECTION_TICKS {
            self.drive(group, node, GroupInput::Tick);
        }
        assert!(self.hosts[&node]
            .metrics()
            .groups
            .iter()
            .any(|metrics| { metrics.group_id == group && metrics.role == Role::Leader }));
    }

    fn propose(&mut self, group: u64, node: NodeId, id: u64, value: u64) {
        self.drive(
            group,
            node,
            GroupInput::Proposal {
                proposal: Proposal {
                    local_proposal_id: LocalProposalId(id),
                    client_request_id: None,
                    command: value,
                },
            },
        );
    }

    fn drive(&mut self, group: u64, node: NodeId, input: GroupInput<u64, u64>) {
        self.step(group, node, input);
        for _ in 0..1_000 {
            let Some(mut envelope) = self.outbox.pop_front() else {
                return;
            };
            let route = envelope.group_id;
            if self.isolated == Some((route, envelope.from))
                || self.isolated == Some((route, envelope.to))
            {
                self.dropped += 1;
                continue;
            }
            let frame = encode_message(&envelope.message).expect("encode outgoing peer message");
            envelope.message = decode_message(&frame).expect("decode outgoing peer message");
            self.step(route, envelope.to, GroupInput::PeerMessage { envelope });
        }
        panic!("peer messages did not quiesce");
    }

    fn step(&mut self, group: u64, node: NodeId, input: GroupInput<u64, u64>) {
        let report = self
            .hosts
            .get_mut(&node)
            .expect("registered node")
            .step_group(&group, input)
            .expect("step the named replica");
        assert_eq!(report.group_id, group);
        for envelope in &report.peer_messages {
            assert_eq!((envelope.group_id, envelope.from), (group, node));
        }
        for applied in report.applied {
            self.values.insert((group, node), applied.result);
        }
        self.events
            .entry((group, node))
            .or_default()
            .extend(report.proposal_events);
        self.outbox.extend(report.peer_messages);
    }
}

#[derive(Debug, Default)]
struct Value {
    applied: LogIndex,
    current: u64,
}

impl ReplicatedStateMachine for Value {
    type Command = u64;
    type CommandResult = u64;
    type Query = ();
    type QueryResult = u64;
    type Error = std::array::TryFromSliceError;

    const SNAPSHOT_SUPPORT: SnapshotSupport = SnapshotSupport::Unsupported;

    fn encode_command(&self, value: &u64) -> Result<Vec<u8>, Self::Error> {
        Ok(value.to_be_bytes().to_vec())
    }

    fn decode_command(&self, payload: &[u8]) -> Result<u64, Self::Error> {
        Ok(u64::from_be_bytes(payload.try_into()?))
    }

    fn applied_index(&self) -> Result<LogIndex, Self::Error> {
        Ok(self.applied)
    }

    fn apply_batch(
        &mut self,
        batch: ApplyBatch<u64>,
    ) -> Result<Vec<ApplyResult<u64>>, Self::Error> {
        let mut results = Vec::with_capacity(batch.entries.len());
        for entry in batch.entries {
            self.applied = entry.index;
            self.current = entry.command;
            results.push(ApplyResult {
                index: entry.index,
                term: entry.term,
                result: entry.command,
                local_proposal_id: entry.local_proposal_id,
            });
        }
        Ok(results)
    }

    fn read(&self, (): (), _barrier: ReadBarrier) -> Result<u64, Self::Error> {
        Ok(self.current)
    }
}
