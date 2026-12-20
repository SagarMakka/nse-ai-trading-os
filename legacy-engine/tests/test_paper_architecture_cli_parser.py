from __future__ import annotations

from datetime import datetime, timezone, tzinfo

import pytest

from scripts import paper_architecture_cli as cli


def test_architecture_cli_parser_constructs_with_ist_date_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:
            instant = datetime(2026, 9, 25, 20, 0, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz is not None else instant.replace(tzinfo=None)

    monkeypatch.setattr(cli, "datetime", FrozenDateTime)
    parser = cli.build_parser()
    expected_date = "2026-09-26"

    assert parser.parse_args(["reconcile"]).date == expected_date
    assert parser.parse_args(["daily-readiness"]).date == expected_date
    assert parser.parse_args(["daily-start"]).date == expected_date
    assert parser.parse_args(["daily-auth-status"]).date == expected_date


def test_architecture_cli_help_surfaces_are_parser_only(capsys: pytest.CaptureFixture[str]) -> None:
    parser = cli.build_parser()
    commands = parser._subparsers._group_actions[0].choices

    with pytest.raises(SystemExit) as top_level:
        cli.main(["--help"])
    assert top_level.value.code == 0
    assert "daily-readiness" in capsys.readouterr().out

    for name, subparser in commands.items():
        with pytest.raises(SystemExit) as result:
            subparser.parse_args(["--help"])
        assert result.value.code == 0, name


def test_reconcile_help_does_not_dispatch_or_mutate(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("help must not dispatch operational work")

    monkeypatch.setattr(cli, "dispatch", forbidden)
    monkeypatch.setattr(cli.subprocess, "run", forbidden)

    with pytest.raises(SystemExit) as result:
        cli.main(["reconcile", "--help"])

    assert result.value.code == 0
