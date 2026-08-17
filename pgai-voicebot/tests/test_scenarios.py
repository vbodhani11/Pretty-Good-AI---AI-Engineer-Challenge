from app.prompting import build_patient_instructions
from app.scenarios import SCENARIOS, get_scenario


def test_at_least_ten_distinct_scenarios() -> None:
    assert len(SCENARIOS) >= 10


def test_prompt_includes_scenario_goal() -> None:
    scenario = get_scenario("01")
    prompt = build_patient_instructions(scenario)
    assert scenario.goal in prompt
    assert "Converse naturally rather than reading a script" in prompt
