from __future__ import annotations

import ast
from pathlib import Path


FORBIDDEN_IMPORT_ROOTS = {"nse_v2.paper", "nse_v2.cp5_g2_execution", "nse_v2.v4_s2_shadow"}
FORBIDDEN_ORDER_TERMS = ("place_order", "modify_order", "cancel_order", "exit_position", "fund_transfer", "/orders")


def alpha_firewall(root: Path) -> dict:
    violations = []
    for path in root.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module in FORBIDDEN_IMPORT_ROOTS:
                violations.append(f"{path}:{node.lineno}:{node.module}")
    return {"pass": not violations, "violations": violations}


def order_firewall(root: Path) -> dict:
    violations = []
    for path in root.glob("*.py"):
        # The audit vocabulary necessarily appears in this auditor itself.
        if path.name == "firewalls.py":
            continue
        text = path.read_text(encoding="utf-8").lower()
        for term in FORBIDDEN_ORDER_TERMS:
            if term in text:
                violations.append(f"{path.name}:{term}")
    return {"pass": not violations, "violations": violations}

