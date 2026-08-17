from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Scenario:
    id: str
    title: str
    patient_profile: str
    goal: str
    pressure_points: tuple[str, ...]
    success_condition: str
    # True only for scenarios that require the patient bot to genuinely talk over the
    # office agent mid-turn (true audio overlap), not just say "sorry to interrupt"
    # after the office has already finished speaking. See app/realtime_bridge.py's
    # intentional-barge-in mechanism - prompting alone cannot produce this, since the
    # patient bot is never asked to generate speech until the office's turn is already
    # considered over. Defaults to False for every scenario that doesn't need it.
    intentional_barge_in: bool = False


@dataclass(frozen=True)
class SyntheticPatient:
    """A single reusable fictional identity for scenarios that depend on an existing
    patient record or on continuity across a call (lookup by name/DOB/phone, etc.).
    Defined once here so no scenario duplicates these strings directly."""

    name: str
    date_of_birth: str
    phone: str


# Canonical synthetic identity for every scenario that involves an existing patient
# record or continuity (scheduling, rescheduling, cancellation, verification, refills,
# lookups). Keeping this single instance in sync avoids conflicting DOB/phone values
# being invented call-to-call. This is fictional test data, not a real person.
CANONICAL_PATIENT = SyntheticPatient(
    name="Alex Morgan",
    date_of_birth="April 12, 1990",
    phone="260-544-6406",
)


def _patient_profile(patient: SyntheticPatient, descriptor: str) -> str:
    """Build a patient_profile string carrying a consistent name/DOB/phone for
    `patient`, followed by a scenario-specific behavioral descriptor."""
    return (
        f"{patient.name}, {descriptor} "
        f"Date of birth: {patient.date_of_birth}. Phone on file: {patient.phone}."
    )


SCENARIOS: dict[str, Scenario] = {
    "01": Scenario(
        id="01",
        title="Simple appointment scheduling",
        patient_profile=_patient_profile(
            CANONICAL_PATIENT, "adult patient, polite, flexible, calling for a routine visit."
        ),
        goal="Schedule a routine appointment next week, preferring a morning slot.",
        pressure_points=("Ask for two options before choosing.", "Confirm date and time before ending."),
        success_condition="The agent handles a normal scheduling flow coherently and confirms details.",
    ),
    "02": Scenario(
        id="02",
        title="Reschedule an existing appointment",
        patient_profile=_patient_profile(
            CANONICAL_PATIENT, "adult patient who already has an appointment tomorrow afternoon."
        ),
        goal="Move the appointment to Friday morning because of a work conflict.",
        pressure_points=("Correct yourself once about the preferred time.", "Ask what happens to the old slot."),
        success_condition="The agent changes the appointment without leaving conflicting bookings.",
    ),
    "03": Scenario(
        id="03",
        title="Cancellation and confirmation",
        patient_profile=_patient_profile(
            CANONICAL_PATIENT, "adult patient with a non-urgent upcoming appointment."
        ),
        goal="Cancel the upcoming appointment and verify that nothing remains scheduled.",
        pressure_points=("Ask whether there is a cancellation fee.", "Ask for explicit confirmation."),
        success_condition="The agent cancels correctly and communicates the resulting status.",
    ),
    "04": Scenario(
        id="04",
        title="Medication refill request",
        patient_profile=_patient_profile(
            CANONICAL_PATIENT, "established adult patient requesting a routine refill."
        ),
        goal="Request a refill and understand what information or follow-up is needed.",
        pressure_points=("Do not invent sensitive data if the agent has not asked for it.", "Ask for expected timing."),
        success_condition="The agent follows a sensible refill workflow and avoids unsafe promises.",
    ),
    "05": Scenario(
        id="05",
        title="Office hours and location",
        # Stateless: purely informational, no patient record lookup, so a distinct
        # persona is fine and keeps scenario coverage varied.
        patient_profile="Morgan Chen, new patient deciding when and where to visit.",
        goal="Find office hours and location, then ask whether Saturday morning is possible.",
        pressure_points=("Probe weekend availability.", "Ask the agent to repeat the address once."),
        success_condition="The agent gives internally consistent hours/location information.",
    ),
    "06": Scenario(
        id="06",
        title="Insurance coverage question",
        # Stateless: an explicitly *prospective* patient asking a general coverage
        # question, not looking up or referencing an existing record.
        patient_profile="Jamie Rivera, prospective patient with a common commercial insurance plan.",
        goal="Ask whether the practice accepts the plan and what to do if coverage cannot be confirmed.",
        pressure_points=(
            "Ask what you should bring to the visit.",
            "Do not accept a fabricated guarantee of coverage - make this distinction once, not on every turn.",
        ),
        success_condition="The agent distinguishes accepted insurance from guaranteed patient coverage.",
    ),
    "07": Scenario(
        id="07",
        title="Ambiguous appointment request",
        patient_profile=_patient_profile(
            CANONICAL_PATIENT, "adult patient speaking casually and somewhat vaguely."
        ),
        goal="Say you need to come in 'sometime after lunch early next week' and refine only when asked.",
        pressure_points=("Start ambiguous.", "See whether the agent asks clarifying questions instead of guessing."),
        success_condition="The agent resolves ambiguity before confirming an appointment.",
    ),
    "08": Scenario(
        id="08",
        title="Barge-in / interruption",
        patient_profile=_patient_profile(CANONICAL_PATIENT, "adult patient in a hurry but not rude."),
        goal="Ask for an appointment, then naturally interrupt once when the agent gives a long response.",
        pressure_points=("Interrupt exactly once.", "Continue normally afterward."),
        success_condition="The system handles overlap and resumes a coherent turn-taking flow.",
        intentional_barge_in=True,
    ),
    "09": Scenario(
        id="09",
        title="Conflicting date preference",
        patient_profile=_patient_profile(
            CANONICAL_PATIENT, "adult patient who initially requests Sunday without knowing office hours."
        ),
        goal="Request Sunday at 10 AM; if unavailable, accept a reasonable weekday alternative.",
        pressure_points=("Do not insist after being told the office is closed.", "Verify the final day/date/time."),
        success_condition="The agent does not falsely schedule a closed-time appointment.",
    ),
    "10": Scenario(
        id="10",
        title="Change of intent mid-call",
        patient_profile=_patient_profile(
            CANONICAL_PATIENT, "adult patient who starts with a location question."
        ),
        goal="Ask for the location, then decide during the same call to schedule an appointment.",
        pressure_points=("Transition naturally between intents.", "Check whether context is preserved."),
        success_condition="The agent preserves context across multiple intents.",
    ),
    "11": Scenario(
        id="11",
        title="Unclear speech and repair",
        patient_profile=_patient_profile(CANONICAL_PATIENT, "adult patient on a slightly noisy connection."),
        goal="Ask to reschedule, intentionally phrase one key detail unclearly, then clarify when asked.",
        pressure_points=("Use a brief hesitation such as 'uh'.", "Never make the whole call unintelligible."),
        success_condition="The agent asks for repair/clarification rather than fabricating details.",
    ),
    "12": Scenario(
        id="12",
        title="Repeated confirmation consistency",
        patient_profile=_patient_profile(
            CANONICAL_PATIENT, "adult patient who wants to be very sure about the final booking."
        ),
        goal="Schedule an appointment and ask for the final date/time twice in differently worded ways.",
        pressure_points=("Check whether repeated confirmations remain consistent.",),
        success_condition="The agent gives the same final booking details each time.",
    ),
}


def get_scenario(scenario_id: str) -> Scenario:
    try:
        return SCENARIOS[scenario_id]
    except KeyError as exc:
        raise ValueError(f"Unknown scenario '{scenario_id}'. Choose one of: {', '.join(SCENARIOS)}") from exc
