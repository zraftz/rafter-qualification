//! Kernel source references preserve failure identity and replay information.

use rafter_sim::model_check::FailureKind;

use super::{failure::failure_timeline_lines, rules::rule_guide};

#[test]
fn rule_references_preserve_the_failure_and_trace() {
    for label in [
        "EL-01 term monotonicity",
        "EL-03 safe vote eligibility",
        "EL-07 term and authority fencing",
        "CM-02 commit requires effective quorum",
        "CM-03 leaders only commit current-term entries",
    ] {
        let guide = rule_guide(label).expect("reviewed failure has a reading path");
        let lines = failure_timeline_lines(
            "fixture",
            FailureKind::InvariantViolation,
            label,
            "original checker detail",
            [(7, "exact action".to_string())],
        );
        assert!(lines[0].contains("original checker detail"));
        let source_reference = format!(
            "component=rafter source={} transition={}",
            guide.source, guide.transition
        );
        assert!(lines.iter().any(|line| line.contains(&source_reference)));
        assert!(lines.iter().any(|line| line.contains("reduction=none")));
        assert_eq!(
            lines.last().expect("one trace step is present"),
            "DEBUG test trace step step=7 action=\"exact action\""
        );
    }
    // A catalog clause without a simulator-owned label must not become a
    // guessed classification just to attach a helpful-looking source link.
    assert!(rule_guide("RD-02 fresh quorum confirmation").is_none());
    assert!(rule_guide("CM-03 renamed condition").is_none());
}
