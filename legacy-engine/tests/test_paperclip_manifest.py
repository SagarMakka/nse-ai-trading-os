from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('python')

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_manifest import (
    CANONICAL_PAPERCLIP_AGENTS,
    CANONICAL_AGENT_IDS,
    CANONICAL_AGENT_NAMES,
    canonical_agent_ids,
    canonical_agent_names,
    find_canonical_agent_by_name,
    classify_agent_name,
)


def test_manifest_imports_with_no_side_effects():
    assert isinstance(CANONICAL_PAPERCLIP_AGENTS, list)
    assert len(CANONICAL_PAPERCLIP_AGENTS) > 0


def test_agent_ids_are_unique():
    assert len(CANONICAL_AGENT_IDS) == len(set(CANONICAL_AGENT_IDS))


def test_agent_names_are_unique():
    assert len(CANONICAL_AGENT_NAMES) == len(set(CANONICAL_AGENT_NAMES))


def test_agent_ids_match_manifest_length():
    assert len(CANONICAL_AGENT_IDS) == len(CANONICAL_PAPERCLIP_AGENTS)


def test_agent_names_match_manifest_length():
    assert len(CANONICAL_AGENT_NAMES) == len(CANONICAL_PAPERCLIP_AGENTS)


def test_no_agent_can_touch_live_order_path():
    for agent in CANONICAL_PAPERCLIP_AGENTS:
        assert agent["can_touch_order_path"] is False, f"{agent['canonical_name']} has can_touch_order_path=True"


def test_no_agent_enables_live_trading():
    for agent in CANONICAL_PAPERCLIP_AGENTS:
        assert agent["can_touch_order_path"] is False


def test_cmo_is_disabled_or_display_only():
    found = [a for a in CANONICAL_PAPERCLIP_AGENTS if a["canonical_name"] == "CMO"]
    assert len(found) == 1
    cmo = found[0]
    assert cmo["runtime_status"] == "DISABLED_FOR_TRADING"
    assert cmo["authority"] == "DISPLAY_ONLY"


def test_uxdesigner_is_disabled_or_display_only():
    found = [a for a in CANONICAL_PAPERCLIP_AGENTS if a["canonical_name"] == "UXDesigner"]
    assert len(found) == 1
    ux = found[0]
    assert ux["runtime_status"] == "DISABLED_FOR_TRADING"
    assert ux["authority"] == "DISPLAY_ONLY"


def test_find_canonical_agent_by_name_exact():
    agent = find_canonical_agent_by_name("Chief Trading Officer")
    assert agent is not None
    assert agent["agent_id"] == "chief_trading_officer"


def test_find_canonical_agent_by_name_alias():
    agent = find_canonical_agent_by_name("CEO")
    assert agent is not None
    assert agent["agent_id"] == "chief_trading_officer"


def test_find_canonical_agent_by_name_unknown():
    agent = find_canonical_agent_by_name("Totally Fake Agent 3000")
    assert agent is None


def test_classify_agent_name_known():
    assert classify_agent_name("Chief Trading Officer") == "AUTHORITATIVE"


def test_classify_agent_name_cmo():
    assert classify_agent_name("CMO") == "DISABLED_FOR_TRADING"


def test_classify_agent_name_unknown():
    assert classify_agent_name("Totally Fake Agent") == "UNKNOWN"


def test_all_agents_have_required_fields():
    required = {"agent_id", "canonical_name", "aliases", "authority", "runtime_status",
                "allowed_phases", "can_mutate_state", "can_touch_order_path", "description", "source"}
    for agent in CANONICAL_PAPERCLIP_AGENTS:
        missing = required - set(agent.keys())
        assert not missing, f"{agent['canonical_name']} missing fields: {missing}"


def test_all_authority_values_valid():
    valid = {"BLOCKING", "ADVISORY", "DISPLAY_ONLY", "REPAIR", "REPORTING", "DISABLED"}
    for agent in CANONICAL_PAPERCLIP_AGENTS:
        assert agent["authority"] in valid, f"{agent['canonical_name']} has invalid authority: {agent['authority']}"


def test_all_runtime_status_values_valid():
    valid = {"AUTHORITATIVE", "ADVISORY_ONLY", "REGISTRY_ONLY", "DISPLAY_ONLY",
             "DISABLED_FOR_TRADING", "UNKNOWN"}
    for agent in CANONICAL_PAPERCLIP_AGENTS:
        assert agent["runtime_status"] in valid, \
            f"{agent['canonical_name']} has invalid runtime_status: {agent['runtime_status']}"


def test_all_sources_valid():
    valid = {"war_room_os", "docs", "tests", "existing_code", "unknown"}
    for agent in CANONICAL_PAPERCLIP_AGENTS:
        assert agent["source"] in valid, f"{agent['canonical_name']} has invalid source: {agent['source']}"


def test_canonical_agent_ids_function():
    ids = canonical_agent_ids()
    assert isinstance(ids, list)
    assert len(ids) == len(CANONICAL_PAPERCLIP_AGENTS)


def test_canonical_agent_names_function():
    names = canonical_agent_names()
    assert isinstance(names, list)
    assert len(names) == len(CANONICAL_PAPERCLIP_AGENTS)


def test_no_aliases_collide_with_canonical_names():
    for agent in CANONICAL_PAPERCLIP_AGENTS:
        for alias in agent["aliases"]:
            assert alias != agent["canonical_name"], \
                f"{agent['canonical_name']} has alias equal to canonical name"


def test_normalized_names_and_aliases_do_not_cross_agent_boundaries():
    import re

    owner_by_name = {}
    for agent in CANONICAL_PAPERCLIP_AGENTS:
        for name in [agent["canonical_name"], *agent["aliases"]]:
            normalized = re.sub(r"[^a-z0-9]", "", name.strip().lower())
            previous = owner_by_name.setdefault(normalized, agent["agent_id"])
            assert previous == agent["agent_id"], (
                f"normalized name {normalized!r} maps to both {previous!r} "
                f"and {agent['agent_id']!r}"
            )


def test_manifest_counts_are_consistent():
    from collections import Counter
    c = Counter(a["runtime_status"] for a in CANONICAL_PAPERCLIP_AGENTS)
    total = len(CANONICAL_PAPERCLIP_AGENTS)
    assert total == 26
    assert c["AUTHORITATIVE"] == 13
    assert c["ADVISORY_ONLY"] == 5
    assert c["REGISTRY_ONLY"] == 4
    assert c["DISABLED_FOR_TRADING"] == 4
    assert sum(c.values()) == total


def test_manifest_imports_without_pythonpath():
    import subprocess, sys as _sys
    result = subprocess.run(
        [_sys.executable, "-c",
         "from pathlib import Path; import sys; "
         "sys.path.insert(0, str(Path('.').resolve())); "
         "from app.paperclip_manifest import CANONICAL_PAPERCLIP_AGENTS; "
         "print(len(CANONICAL_PAPERCLIP_AGENTS))"],
        capture_output=True, text=True, timeout=10,
        cwd=str(ROOT),
    )
    assert result.returncode == 0
    assert result.stdout.strip() == "26"
