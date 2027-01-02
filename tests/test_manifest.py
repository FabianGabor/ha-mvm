"""What HACS and Home Assistant read from the manifest."""

import json
from pathlib import Path

import yaml

MANIFEST = (
    Path(__file__).resolve().parents[1] / "custom_components" / "mvm" / "manifest.json"
)


def test_categories() -> None:
    # Exact values: a typo would bring back the warning of HACS.
    categories = json.loads(MANIFEST.read_text())["categories"]
    assert categories == ["energy.meters_monitoring"]


def test_hacs_validation_runs_without_ignored_checks() -> None:
    # The HACS default list only accepts a repository whose HACS action passes
    # with no check disabled.
    workflows = (Path(__file__).resolve().parents[1] / ".github" / "workflows").glob(
        "*.yml"
    )
    hacs_steps = [
        step
        for path in workflows
        for job in yaml.safe_load(path.read_text())["jobs"].values()
        for step in job.get("steps", [])
        if step.get("uses", "").startswith("hacs/action@")
    ]
    assert hacs_steps
    for step in hacs_steps:
        assert step["with"] == {"category": "integration"}
