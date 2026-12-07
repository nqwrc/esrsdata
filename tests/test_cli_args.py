"""Test CLI argument parsing combinations and invalid values."""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest

import esrsdata.cli as cli

# The argparse type callables moved into esrsdata.cli.types when #136 split the
# cli module into a package. Importing them from the package would rely on an
# implicit re-export of a private name, which is exactly what the tests should
# not depend on; they are addressed where they live.
from esrsdata.cli.types import _fiscal_year, _iso_country, _positive_int


def test_no_args_shows_help_and_exits(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main([])
    assert exc.value.code != 0
    assert "the following arguments are required: command" in capsys.readouterr().err


def test_version_flag_exits_successfully(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert "esrsdata" in capsys.readouterr().out


@pytest.mark.parametrize("command", ["search", "fetch", "extract", "sources"])
def test_help_flag_per_command(command: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main([command, "--help"])
    assert exc.value.code == 0
    assert f"usage: esrsdata {command}" in capsys.readouterr().out


def test_help_command_shows_main_help(capsys: pytest.CaptureFixture[str]) -> None:
    result = cli.main(["help"])
    assert result == 0
    assert "usage: esrsdata [-h]" in capsys.readouterr().out


@pytest.mark.parametrize("command", ["search", "fetch", "extract", "sources"])
def test_help_command_shows_subcommand_help(
    command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["help", command])
    assert exc.value.code == 0
    assert f"usage: esrsdata {command}" in capsys.readouterr().out


def test_help_command_invalid_topic(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["help", "invalid"])
    assert exc.value.code != 0
    assert "invalid choice: 'invalid'" in capsys.readouterr().err


def test_fetch_missing_index(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["fetch"])
    assert exc.value.code != 0
    assert "the following arguments are required: -i/--index" in capsys.readouterr().err


def test_extract_missing_documents(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["extract"])
    assert exc.value.code != 0
    assert "the following arguments are required: -i/--documents" in capsys.readouterr().err


def test_invalid_positive_int() -> None:
    with pytest.raises(argparse.ArgumentTypeError, match="must be positive"):
        _positive_int("0")
    with pytest.raises(argparse.ArgumentTypeError, match="must be positive"):
        _positive_int("-1")
    with pytest.raises(argparse.ArgumentTypeError, match="not an integer"):
        _positive_int("foo")


def test_invalid_iso_country() -> None:
    with pytest.raises(argparse.ArgumentTypeError, match="not a valid ISO 3166-1 alpha-2"):
        _iso_country("USA")
    with pytest.raises(argparse.ArgumentTypeError, match="not a valid ISO 3166-1 alpha-2"):
        _iso_country("12")


def test_invalid_fiscal_year() -> None:
    with pytest.raises(argparse.ArgumentTypeError, match="not an integer"):
        _fiscal_year("foo")
    with pytest.raises(argparse.ArgumentTypeError, match="not a valid fiscal year"):
        _fiscal_year("1899")
    with pytest.raises(argparse.ArgumentTypeError, match="not a valid fiscal year"):
        _fiscal_year("2201")


def test_invalid_source(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["search", "--source", "invalid_source"])
    assert exc.value.code != 0
    assert "invalid choice: 'invalid_source'" in capsys.readouterr().err


def test_invalid_limit(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["search", "--limit", "-1"])
    assert exc.value.code != 0
    assert "must be positive" in capsys.readouterr().err


def test_invalid_workers(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["fetch", "-i", "foo", "--workers", "0"])
    assert exc.value.code != 0
    assert "must be positive" in capsys.readouterr().err


def test_search_conflicting_flags_invalid_args(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["search", "--unknown-flag"])
    assert exc.value.code != 0
    assert "unrecognized arguments: --unknown-flag" in capsys.readouterr().err


def test_fetch_conflicting_flags_invalid_args(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["fetch", "-i", "foo", "--unknown-flag"])
    assert exc.value.code != 0
    assert "unrecognized arguments: --unknown-flag" in capsys.readouterr().err


def test_extract_conflicting_flags_invalid_args(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["extract", "-i", "foo", "--unknown-flag"])
    assert exc.value.code != 0
    assert "unrecognized arguments: --unknown-flag" in capsys.readouterr().err


def test_sources_output(tmp_path: Path) -> None:
    out = tmp_path / "sources.json"
    assert cli.main(["sources", "-o", str(out)]) == 0
    assert out.exists()
    import json

    with out.open() as f:
        data = json.load(f)
    assert len(data) > 0
    assert "name" in data[0]
    assert "licence" in data[0]
