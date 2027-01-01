"""
Check the integration against Home Assistant's Integration Quality Scale.

hassfest grades only core integrations, so this applies it to ours: every rule
of a checkout of home-assistant/core must be listed in ``quality_scale.yaml``,
every rule up to the target tier done or exempt with a reason, and core's own
validators must pass for the rules marked done.

Usage: ``python scripts/check_quality_scale.py <path of the core checkout>``
"""

from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path
from typing import Any

import yaml

INTEGRATION = Path(__file__).resolve().parents[1] / "custom_components" / "mvm"
TIERS = ("BRONZE", "SILVER", "GOLD", "PLATINUM")
TARGET = "PLATINUM"
# Core lists strictly typed integrations in a file of its own; CI runs mypy
# --strict on this one instead.
WITHOUT_VALIDATOR = {"strict-typing"}


def core_rules(source: str) -> dict[str, str]:
    """Return the tier of every rule listed in core's ``quality_scale.py``."""
    for node in ast.parse(source).body:
        if (
            isinstance(node, ast.Assign)
            and getattr(node.targets[0], "id", None) == "ALL_RULES"
        ):
            return {
                rule.args[0].value: rule.args[1].attr  # type: ignore[attr-defined]
                for rule in node.value.elts  # type: ignore[attr-defined]
            }
    msg = "ALL_RULES is not in core's quality_scale.py"
    raise ValueError(msg)


def status_of(value: object) -> object:
    """Return the status of a rule, declared alone or in a mapping."""
    return value.get("status") if isinstance(value, dict) else value


def check_statuses(
    rules: dict[str, str], declared: dict[str, Any], target: str = TARGET
) -> list[str]:
    """Return what is wrong with the declared statuses."""
    errors = [f"{name}: not listed" for name in rules.keys() - declared.keys()]
    errors += [f"{name}: unknown rule" for name in declared.keys() - rules.keys()]
    for name in rules.keys() & declared.keys():
        value = declared[name]
        status = status_of(value)
        comment = value.get("comment") if isinstance(value, dict) else None
        if status not in ("done", "exempt", "todo"):
            errors.append(f"{name}: unknown status {status!r}")
        elif status == "exempt" and not comment:
            errors.append(f"{name}: an exemption needs a comment")
        elif status == "todo" and TIERS.index(rules[name]) <= TIERS.index(target):
            errors.append(f"{name}: required for {target.lower()}")
    return sorted(errors)


def done_rules(declared: dict[str, Any]) -> list[str]:
    """Return the rules whose validators have to pass."""
    return [name for name, value in declared.items() if status_of(value) == "done"]


def run_validators(core: Path, done: list[str]) -> list[str]:
    """Run core's validators of the rules that are done."""
    sys.path.insert(0, str(core / "packages" / "hassfest"))
    from hassfest.model import (  # type: ignore[import-not-found]  # noqa: PLC0415
        Config,
        Integration,
    )

    config = Config(
        root=core.resolve(),
        specific_integrations=[INTEGRATION],
        action="validate",
        requirements=False,
    )
    integration = Integration(INTEGRATION, config)
    integration.load_manifest()
    validators = core / "script" / "hassfest" / "quality_scale_validation"
    errors = []
    for name in done:
        path = validators / f"{name.replace('-', '_')}.py"
        if name in WITHOUT_VALIDATOR or not path.exists():
            continue
        spec = importlib.util.spec_from_file_location(f"iqs_{path.stem}", path)
        assert spec is not None  # noqa: S101
        assert spec.loader is not None  # noqa: S101
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        found = module.validate(config, integration, rules_done=set(done))
        errors += [f"{name}: {error}" for error in found or []]
        print(f"checked by core's validator: {name}")
    return errors


def main() -> int:
    """Check the integration and report every problem."""
    core = Path(sys.argv[1])
    source = (core / "script" / "hassfest" / "quality_scale.py").read_text()
    declared = yaml.safe_load((INTEGRATION / "quality_scale.yaml").read_text())
    declared = declared["rules"]
    rules = core_rules(source)
    errors = check_statuses(rules, declared)
    done = done_rules(declared)
    errors += run_validators(core, done)
    for error in errors:
        print(f"::error::{error}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
