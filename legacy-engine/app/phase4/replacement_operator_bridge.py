from __future__ import annotations

from copy import deepcopy
from typing import Any

from app.phase4.replacement_report import build_replacement_report_section


def build_controlled_replacement_operator_section(
    replacement_plan: dict | None = None,
) -> dict | None:
    if replacement_plan is None:
        return None
    if not isinstance(replacement_plan, dict):
        return None
    if not replacement_plan:
        return None

    plan_copy = deepcopy(replacement_plan)
    section = build_replacement_report_section(plan_copy)
    return section
