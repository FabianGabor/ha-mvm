"""What HACS and Home Assistant read from the manifest."""

import json
from pathlib import Path

MANIFEST = (
    Path(__file__).resolve().parents[1] / "custom_components" / "mvm" / "manifest.json"
)


def test_categories() -> None:
    # Exact values: a typo would bring back the warning of HACS.
    categories = json.loads(MANIFEST.read_text())["categories"]
    assert categories == ["energy.meters_monitoring", "finance"]
