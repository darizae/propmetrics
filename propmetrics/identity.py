"""Canonical identities shared by storage and analytical contracts."""

import hashlib
import json
from datetime import date
from decimal import Decimal
from pathlib import Path
import re


def canonical(value):
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def file_digest(path: Path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def parse_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("invalid_date")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError("invalid_date") from None


def parse_decimal(value):
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]{1,8})?", value)
        or len(value.replace("-", "").replace(".", "")) > 18
    ):
        raise ValueError("invalid_value")
    return Decimal(value)


def decimal_string(value):
    if not value:
        return "0"
    s = format(value, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def check_id(value):
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 128
        or any(ord(c) < 32 for c in value)
    ):
        raise ValueError("invalid_id")
    return value
