import os

import pytest

from nse_v5.permissions import SERVICE_GROUP, SERVICE_UMASK, SERVICE_USER, policy_summary


def test_v5_permission_policy_is_least_privilege():
    summary = policy_summary()
    assert summary["owner"] == SERVICE_USER == "nse"
    assert summary["group"] == SERVICE_GROUP == "nse"
    assert summary["directory_mode"] == "2770"
    assert summary["file_mode"] == "0660"
    assert summary["umask"] == "0007"
    assert summary["root_maintenance"] == "drop_to_nse_before_output_creation"


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX service identity")
def test_permission_policy_does_not_enable_world_access():
    summary = policy_summary()
    assert summary["directory_mode"][-1] == "0"
    assert summary["file_mode"][-1] == "0"
