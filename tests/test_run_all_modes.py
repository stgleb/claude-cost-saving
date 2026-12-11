"""scripts/run_all_modes.sh, run against a stub `uv` that logs each call instead of running it."""

import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "run_all_modes.sh"

STUB_UV = """#!/usr/bin/env bash
echo "${CACHE_TTL:--} $*" >> "$UV_LOG"
exit_code="FAKE_EXIT_${CACHE_TTL:-report}"
exit "${!exit_code:-0}"
"""


def sweep(tmp_path, *, dotenv=None, **exit_codes):
    """Copy the script into a scratch repo (it cds to its parent folder) and run it."""
    (tmp_path / "scripts").mkdir()
    script = tmp_path / "scripts" / SCRIPT.name
    shutil.copy2(SCRIPT, script)
    if dotenv is not None:
        (tmp_path / ".env").write_text(dotenv, encoding="utf-8")
    stub_dir = tmp_path / "bin"
    stub_dir.mkdir()
    (stub_dir / "uv").write_text(STUB_UV, encoding="utf-8")
    (stub_dir / "uv").chmod(0o755)
    log = tmp_path / "uv.log"
    env = {"PATH": f"{stub_dir}:/usr/bin:/bin", "UV_LOG": str(log)}
    env.update({f"FAKE_EXIT_{ttl}": str(code) for ttl, code in exit_codes.items()})
    result = subprocess.run([str(script)], env=env, capture_output=True, text=True, check=False)
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return result.returncode, calls


def test_runs_every_mode_in_order_then_prints_the_report(tmp_path):
    code, calls = sweep(tmp_path)

    assert code == 0
    assert calls == [
        "none run cache-demo",
        "5m run cache-demo",
        "1h run cache-demo",
        "miss run cache-demo",
        "- run cache-demo-report",
    ]


def test_settings_come_from_dotenv_when_it_exists(tmp_path):
    code, calls = sweep(tmp_path, dotenv="CACHE_TTL=1h\n")

    assert code == 0
    assert calls[0] == "none run --env-file .env cache-demo"
    assert calls[-1] == "- run --env-file .env cache-demo-report"


def test_a_stopped_or_failed_run_does_not_end_the_sweep(tmp_path):
    code, calls = sweep(tmp_path, **{"5m": 1})

    assert code == 1
    assert len(calls) == 5 and calls[-1].endswith("cache-demo-report")


@pytest.mark.parametrize("exit_code", [2, 130], ids=["configuration error", "ctrl-c"])
def test_a_configuration_error_or_ctrl_c_ends_the_sweep(tmp_path, exit_code):
    code, calls = sweep(tmp_path, none=exit_code)

    assert code == exit_code
    assert calls == ["none run cache-demo"]
