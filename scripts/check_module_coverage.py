"""
Require the coverage of every module, not only of the sum of them.

The quality scale asks for more than 95 % in each module, and for 100 % of the
config flow. Usage: ``python scripts/check_module_coverage.py coverage.json``
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

MINIMUM = 95.0
REQUIRED = {"config_flow.py": 100.0}
# Only a type alias, which is never imported at runtime.
IGNORED = {"data.py"}


def too_low(report: dict) -> list[str]:
    """Return the modules whose coverage is below what is required."""
    found = []
    for path, data in sorted(report["files"].items()):
        name = Path(path).name
        percent = data["summary"]["percent_covered"]
        required = REQUIRED.get(name, MINIMUM)
        # "Above 95 %" for a module, all of it for the config flow.
        met = percent >= required if name in REQUIRED else percent > required
        if name not in IGNORED and not met:
            found.append(f"{path}: {percent:.1f} % is not enough")
    return found


def main() -> int:
    """Check a JSON report of coverage."""
    errors = too_low(json.loads(Path(sys.argv[1]).read_text()))
    for error in errors:
        print(f"::error::{error}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
