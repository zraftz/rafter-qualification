//! Environment-supplied timing settings read before the node opens.

use super::timing_value;

#[test]
fn evidence_timing_values_are_explicit_positive_ticks() {
    assert_eq!(timing_value("ticks", None, 5), Ok(5));
    assert_eq!(timing_value("ticks", Some("20"), 5), Ok(20));
    assert!(timing_value("ticks", Some("0"), 5).is_err());
    assert!(timing_value("ticks", Some("nope"), 5).is_err());
}
