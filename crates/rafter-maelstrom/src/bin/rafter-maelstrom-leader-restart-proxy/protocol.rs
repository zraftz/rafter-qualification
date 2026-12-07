//! Reading Maelstrom's stdin and the child's two pipes as facts.
//!
//! Each parser answers one question about one line and returns nothing when
//! the line does not answer it, so a log format the child changed degrades
//! into silence rather than into a wrong fact. It holds no state and decides
//! nothing; the supervisor owns restart decisions.

use std::time::Duration;

use serde_json::Value;

pub(super) fn reports_leader(line: &str) -> bool {
    line.contains("rafter-maelstrom role ") && line.contains(" role=leader ")
}

pub(super) fn init_node_id(line: &str) -> Option<String> {
    let value: Value = serde_json::from_str(line).ok()?;
    value
        .get("body")?
        .get("node_id")?
        .as_str()
        .map(str::to_string)
}

pub(super) fn node_restart_stagger(node_id: &str) -> Duration {
    let ordinal = node_id
        .chars()
        .filter(char::is_ascii_digit)
        .collect::<String>()
        .parse::<u64>()
        .unwrap_or(0);
    Duration::from_millis(ordinal.saturating_mul(125))
}

pub(super) fn body_type(line: &str) -> Option<String> {
    let value: Value = serde_json::from_str(line).ok()?;
    value.get("body")?.get("type")?.as_str().map(str::to_string)
}

#[cfg(test)]
#[path = "protocol_test.rs"]
mod tests;
