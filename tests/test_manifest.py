"""What HACS and Home Assistant read from the manifest."""

import json
from pathlib import Path

MANIFEST = (
    Path(__file__).resolve().parents[1] / "custom_components" / "mvm" / "manifest.json"
)


def test_categories() -> None:
    categories = json.loads(MANIFEST.read_text())["categories"]
    assert 1 <= len(set(categories)) == len(categories) <= 3
    # A subcategory already implies its category.
    assert not {c.split(".")[0] for c in categories if "." in c} & set(categories)
