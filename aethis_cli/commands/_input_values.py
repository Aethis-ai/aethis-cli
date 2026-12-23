"""Read decision field values from an ``@path`` argument, shared by both decide commands."""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any

import yaml


class InputFileError(ValueError):
    """The file named by ``@path`` cannot be used as field values."""


def _iso_date(value: Any) -> str:
    # YAML reads an unquoted 1950-01-01 as a date object, which JSON cannot carry.
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    raise TypeError(f"{type(value).__name__} values are not supported")


def load_input_file(reference: str) -> Any:
    """Load the JSON (or .yaml/.yml) file named by ``@path``."""
    name = reference.removeprefix("@")
    if not name:
        raise InputFileError("No file name after '@'. Use --input @inputs.json")
    path = Path(name)
    try:
        path = path.expanduser()
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise InputFileError(f"Input file not found: {path}") from None
    except (OSError, RuntimeError) as exc:
        raise InputFileError(f"Cannot read input file {path}: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise InputFileError(f"Input file {path} must be UTF-8: {exc}") from exc
    try:
        if path.suffix.lower() in (".yaml", ".yml"):
            return json.loads(json.dumps(yaml.safe_load(text), default=_iso_date))
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise InputFileError(f"Invalid JSON in {path}: {exc}") from exc
    except (yaml.YAMLError, TypeError, ValueError) as exc:
        raise InputFileError(f"Invalid YAML in {path}: {exc}") from exc
