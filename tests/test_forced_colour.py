"""The suite must give the same result whatever colour settings the shell exports.

CI sets none of these, so only a child run with one set can show a regression.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("name, value", [("FORCE_COLOR", "3"), ("TTY_COMPATIBLE", "1")])
def test_output_assertions_survive_a_colour_forcing_shell(name: str, value: str) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "tests/test_guidance_cli.py::test_guidance_import_no_skips",
            "--no-cov",
            "-q",
        ],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, name: value},
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stdout + result.stderr
