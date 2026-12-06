"""Unit tests for reading and recording skill folders."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastmcp import FastMCP

from fastmcp_pvl_core import (
    ConfigurationError,
    ServerConfig,
    finalize_instructions,
    instructions_for,
)
from fastmcp_pvl_core._skills import _registered_skills, register_skills


def _write_skill(
    root: Path, name: str, *, requires: str | list[str] | None = None
) -> Path:
    folder = root / name
    folder.mkdir(parents=True)
    lines = ["---", f"name: {name}", "description: A test skill."]
    if requires is not None:
        lines.append("metadata:")
        if isinstance(requires, list):
            lines.append("  requires-tools:")
            lines.extend(f"    - {item}" for item in requires)
        else:
            lines.append(f"  requires-tools: {json.dumps(requires)}")
    lines += ["---", "", "Body.", ""]
    (folder / "SKILL.md").write_text("\n".join(lines))
    return folder


def test_missing_root_registers_nothing(tmp_path: Path) -> None:
    mcp = FastMCP("t")
    register_skills(mcp, tmp_path / "nope")
    assert _registered_skills(mcp) == ()


def test_non_skill_entries_are_ignored(tmp_path: Path) -> None:
    _write_skill(tmp_path, "guide")
    (tmp_path / "README.md").write_text("x")
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "SKILL.md").write_text("x")
    (tmp_path / "drafts").mkdir()
    (tmp_path / "drafts" / "notes.md").write_text("x")
    mcp = FastMCP("t")
    register_skills(mcp, tmp_path)
    assert [r.skill.name for r in _registered_skills(mcp)] == ["guide"]


def test_no_requires_means_no_tools(tmp_path: Path) -> None:
    _write_skill(tmp_path, "guide")
    mcp = FastMCP("t")
    register_skills(mcp, tmp_path)
    assert _registered_skills(mcp)[0].requires_tools == frozenset()


def test_requires_tools_parses_whitespace(tmp_path: Path) -> None:
    _write_skill(tmp_path, "guide", requires="  a\n b  ")
    mcp = FastMCP("t")
    register_skills(mcp, tmp_path)
    assert _registered_skills(mcp)[0].requires_tools == frozenset({"a", "b"})


def test_requires_tools_list_is_rejected(tmp_path: Path) -> None:
    _write_skill(tmp_path, "guide", requires=["a", "b"])
    with pytest.raises(ConfigurationError, match="requires-tools.*string"):
        register_skills(FastMCP("t"), tmp_path)


def test_requires_tools_empty_is_rejected(tmp_path: Path) -> None:
    _write_skill(tmp_path, "guide", requires="   ")
    with pytest.raises(ConfigurationError, match="guide"):
        register_skills(FastMCP("t"), tmp_path)


def test_invalid_folder_raises_configuration_error(tmp_path: Path) -> None:
    folder = _write_skill(tmp_path, "guide")
    text = (folder / "SKILL.md").read_text().replace("name: guide", "name: other")
    (folder / "SKILL.md").write_text(text)
    with pytest.raises(ConfigurationError, match="guide"):
        register_skills(FastMCP("t"), tmp_path)


def test_duplicate_name_across_roots_raises(tmp_path: Path) -> None:
    one, two = tmp_path / "one", tmp_path / "two"
    _write_skill(one, "guide")
    _write_skill(two, "guide")
    mcp = FastMCP("t")
    register_skills(mcp, one)
    with pytest.raises(ConfigurationError, match="guide"):
        register_skills(mcp, two)


def test_register_after_finalize_raises(tmp_path: Path) -> None:
    mcp = FastMCP("t")
    instructions_for(mcp).identity("probe", "Probe server")
    finalize_instructions(mcp, ServerConfig(), env_prefix="PROBE")
    with pytest.raises(RuntimeError, match="finalize"):
        register_skills(mcp, tmp_path)
