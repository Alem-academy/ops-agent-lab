from pathlib import Path

from opslab.evals import load_scenarios, run_scenario

SCENARIOS = Path(__file__).resolve().parent.parent / "scenarios" / "policy.toml"


def test_all_policy_scenarios_pass():
    scenarios = load_scenarios(SCENARIOS)
    assert len(scenarios) >= 10
    failures = []
    for scn in scenarios:
        result = run_scenario(scn)
        if not result.ok:
            failures.append((scn.id, [c for c in result.checks if not c[1]]))
    assert not failures, failures
