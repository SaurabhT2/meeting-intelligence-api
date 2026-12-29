import importlib.util
import json
from pathlib import Path

VALIDATOR_PATH = Path(__file__).parents[1] / "scripts/validate_golden_meetings.py"
SPEC = importlib.util.spec_from_file_location("validate_golden_meetings", VALIDATOR_PATH)
VALIDATOR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VALIDATOR)
validate_dataset = VALIDATOR.validate_dataset

FIXTURE = Path(__file__).parent / "fixtures/golden_meetings/phase0_golden_meetings.json"


def test_phase0_golden_dataset_satisfies_contract():
    dataset = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert validate_dataset(dataset) == []


def test_duplicate_meeting_ids_are_rejected():
    dataset = json.loads(FIXTURE.read_text(encoding="utf-8"))
    dataset["meetings"].append(dataset["meetings"][0])
    assert any("duplicates" in error for error in validate_dataset(dataset))


def test_non_monotonic_transcript_timestamps_are_rejected():
    dataset = json.loads(FIXTURE.read_text(encoding="utf-8"))
    dataset["meetings"][0]["transcript"][1]["start_seconds"] = -1
    errors = validate_dataset(dataset)
    assert any("start_seconds" in error for error in errors)


def test_action_owner_must_be_present_in_transcript():
    dataset = json.loads(FIXTURE.read_text(encoding="utf-8"))
    dataset["meetings"][0]["expected"]["actions"][0]["owner"] = "speaker_missing"
    assert any("owner must be null or a speaker" in error for error in validate_dataset(dataset))


def test_action_owner_and_due_date_may_be_explicitly_unassigned():
    dataset = json.loads(FIXTURE.read_text(encoding="utf-8"))
    dataset["meetings"][0]["expected"]["actions"][0]["owner"] = None
    dataset["meetings"][0]["expected"]["actions"][0]["due_date"] = None
    assert validate_dataset(dataset) == []
