"""Unit tests for reading and recording skill folders."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import MCPError
from fastmcp.skills import SkillsClientExtension

from fastmcp_pvl_core import (
    ConfigurationError,
    ServerConfig,
    apply_tool_visibility,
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
    with pytest.raises(ConfigurationError, match="guide.*requires-tools"):
        register_skills(FastMCP("t"), tmp_path)


@pytest.mark.parametrize(
    "frontmatter",
    [
        'requires-tools: "a b"',
        'requires_tools: "a b"',
        'metadata:\n  requires_tools: "a b"',
    ],
    ids=["top-level-hyphen", "top-level-underscore", "metadata-underscore"],
)
def test_misplaced_requires_tools_is_rejected(tmp_path: Path, frontmatter: str) -> None:
    folder = tmp_path / "guide"
    folder.mkdir()
    (folder / "SKILL.md").write_text(
        f"---\nname: guide\ndescription: A test skill.\n{frontmatter}\n---\n\nBody.\n"
    )
    with pytest.raises(ConfigurationError, match=r"guide.*metadata.*requires-tools"):
        register_skills(FastMCP("t"), tmp_path)


def test_invalid_folder_raises_configuration_error(tmp_path: Path) -> None:
    folder = _write_skill(tmp_path, "guide")
    text = (folder / "SKILL.md").read_text().replace("name: guide", "name: other")
    (folder / "SKILL.md").write_text(text)
    with pytest.raises(ConfigurationError, match="guide.*other"):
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


_EXTENSION = "io.modelcontextprotocol/skills"


def _probe(
    root: Path,
    *,
    extra: str | None = None,
    config: ServerConfig | None = None,
    hide_tag: str | None = None,
    finalize: bool = True,
) -> FastMCP:
    """Build a probe server with tools a (alpha) and b (beta) and three skills."""
    for name, requires in (("free", None), ("needs-a", "a"), ("needs-ab", "a b")):
        _write_skill(root, name, requires=requires)
    if extra is not None:
        _write_skill(root, f"needs-{extra}", requires=extra)
    mcp = FastMCP("probe")

    @mcp.tool(tags={"alpha"})
    def a() -> str:
        return "a"

    @mcp.tool(tags={"beta"})
    def b() -> str:
        return "b"

    instructions_for(mcp).identity("probe", "Probe server")
    register_skills(mcp, root)
    cfg = config or ServerConfig()
    if hide_tag:
        mcp.disable(tags={hide_tag})
    apply_tool_visibility(mcp, cfg)
    if finalize:
        finalize_instructions(mcp, cfg, env_prefix="PROBE")
    return mcp


async def _names(mcp: FastMCP) -> list[str]:
    async with Client(mcp, extensions=[SkillsClientExtension()]) as client:
        return sorted(s.frontmatter.name for s in await client.list_skills())


def _served(mcp: FastMCP) -> list[str]:
    return asyncio.run(_names(mcp))


def test_all_tools_exposed_serves_every_skill(tmp_path: Path) -> None:
    mcp = _probe(tmp_path)
    assert _served(mcp) == ["free", "needs-a", "needs-ab"]

    async def read() -> bytes:
        async with Client(mcp, extensions=[SkillsClientExtension()]) as client:
            return (await client.read_skill("skill://free/SKILL.md")).files["SKILL.md"]

    assert asyncio.run(read()) == (tmp_path / "free" / "SKILL.md").read_bytes()


def test_tag_hidden_tool_hides_its_skills(tmp_path: Path) -> None:
    mcp = _probe(tmp_path, hide_tag="beta")
    assert _served(mcp) == ["free", "needs-a"]

    async def probe() -> list[str]:
        uris = []
        async with Client(mcp, extensions=[SkillsClientExtension()]) as client:
            with pytest.raises(MCPError):
                await client.get_skill("skill://needs-ab/SKILL.md")
        async with Client(mcp) as client:
            uris = [str(r.uri) for r in await client.list_resources()]
            with pytest.raises(MCPError):
                await client.read_resource("skill://needs-ab/SKILL.md")
        return uris

    assert not [u for u in asyncio.run(probe()) if u.startswith("skill://needs-ab/")]


def test_operator_deny_hides_skill(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG, "fastmcp_pvl_core"):
        mcp = _probe(tmp_path, config=ServerConfig(tools_deny=("a",)))
    assert _served(mcp) == ["free"]
    assert any(
        "skill_hidden name=needs-a hidden=a not_registered=none" in r.getMessage()
        for r in caplog.records
    )


def test_unregistered_tool_hides_skill_and_logs_reason(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG, "fastmcp_pvl_core"):
        mcp = _probe(tmp_path, extra="zz")
    assert "needs-zz" not in _served(mcp)
    assert any(
        "skill_hidden name=needs-zz hidden=none not_registered=zz" in r.getMessage()
        for r in caplog.records
    )


def test_no_visible_skill_advertises_no_extension(tmp_path: Path) -> None:
    root = tmp_path
    _write_skill(root, "needs-zz", requires="zz")
    mcp = FastMCP("probe")
    instructions_for(mcp).identity("probe", "Probe server")
    register_skills(mcp, root)
    finalize_instructions(mcp, ServerConfig(), env_prefix="PROBE")

    async def caps() -> object:
        async with Client(mcp) as client:
            return (
                client.server_capabilities.extensions
                if client.server_capabilities
                else None
            )

    assert _EXTENSION not in (asyncio.run(caps()) or {})


def test_visible_skill_advertises_extension(tmp_path: Path) -> None:
    mcp = _probe(tmp_path)

    async def caps() -> object:
        async with Client(mcp, extensions=[SkillsClientExtension()]) as client:
            return (
                client.server_capabilities.extensions
                if client.server_capabilities
                else None
            )

    assert _EXTENSION in (asyncio.run(caps()) or {})


def test_legacy_instructions_path_still_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROBE_INSTRUCTIONS", "legacy text")
    mcp = _probe(tmp_path, hide_tag="beta")
    assert mcp.instructions == "legacy text"
    assert _served(mcp) == ["free", "needs-a"]


def test_finalize_twice_serves_once(tmp_path: Path) -> None:
    mcp = _probe(tmp_path)
    count = len(mcp.providers)
    finalize_instructions(mcp, ServerConfig(), env_prefix="PROBE")
    assert len(mcp.providers) == count
    assert _served(mcp) == ["free", "needs-a", "needs-ab"]


def test_legacy_path_without_skills_does_not_enumerate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PROBE_INSTRUCTIONS", "legacy text")
    mcp = FastMCP("probe")
    config = ServerConfig(tools_allow=("a",), tools_deny=("b",))
    assert finalize_instructions(mcp, config, env_prefix="PROBE") == "legacy text"


def test_register_skills_is_public_surface() -> None:
    import fastmcp_pvl_core

    assert fastmcp_pvl_core.__all__.count("register_skills") == 1
    assert fastmcp_pvl_core.register_skills is register_skills
