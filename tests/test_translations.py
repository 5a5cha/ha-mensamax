"""Test the translations."""

import json
from pathlib import Path
from typing import Any

FOLDER = Path(__file__).parents[1] / "custom_components/mensamax_plan/translations"


def _paths(value: Any, prefix: str = "") -> set[str]:
    """Return the paths of all texts."""
    if not isinstance(value, dict):
        assert isinstance(value, str)
        assert value
        return {prefix}
    return {
        path for key, item in value.items() for path in _paths(item, f"{prefix}/{key}")
    }


def test_same_keys() -> None:
    """Test that both languages have the same texts."""
    english, german = (
        _paths(json.loads((FOLDER / f"{name}.json").read_text(encoding="utf-8")))
        for name in ("en", "de")
    )
    assert english == german
