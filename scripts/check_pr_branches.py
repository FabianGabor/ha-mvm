"""
Check that a pull request goes from and to the branches the release flow allows.

``beta`` takes pull requests only from ``dev``, ``main`` only from ``beta``, both
from this repository. Everything else goes into ``dev``, or, as a stacked pull
request, into another work branch of this repository. GitHub has no rule for
the source branch, so the Conventional Commits workflow runs this.
"""

from __future__ import annotations

import argparse
import sys

PROMOTIONS = {"beta": "dev", "main": "beta"}
WORK_BRANCHES = ("feat/", "fix/", "chore/")


def is_allowed(base: str, head: str, *, same_repository: bool) -> bool:
    """Return whether the pull request may be merged."""
    if base == "dev":
        return True
    if base.startswith(WORK_BRANCHES):
        return same_repository and head.startswith(WORK_BRANCHES)
    return same_repository and PROMOTIONS.get(base) == head


def main() -> int:
    """Check the branches of one pull request."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--head-repository", required=True)
    parser.add_argument("--repository", required=True)
    args = parser.parse_args()
    if is_allowed(
        args.base, args.head, same_repository=args.head_repository == args.repository
    ):
        return 0
    print(
        "::error::A beta ágra csak a dev, a main ágra csak a beta ág vonható össze. "
        "Minden más PR célága a dev."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
