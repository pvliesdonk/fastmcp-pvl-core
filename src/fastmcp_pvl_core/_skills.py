"""Register agent skill folders on a FastMCP server (SEP-2640).

:func:`register_skills` reads the skill folders under a root and records
them per server, together with the tools each skill declares it needs in
its ``SKILL.md`` ``metadata`` as ``requires-tools: tool_a tool_b``.
Nothing is served here: gating on the tools a server actually exposes
happens at :func:`~fastmcp_pvl_core._instructions.finalize_instructions`.
Only top-level folders under the root are read; nested skill folders are
not served. A skill whose required tools are not all exposed is not served,
and with no visible skill the server advertises no skills extension.

How FastMCP serves skills, what it refuses, and Claude's limits on a served
skill: ``docs/reference/fastmcp-skills.md``.

Intra-package imports stay relative so a fold-in is a directory rename.
"""

from __future__ import annotations

import logging
import os
import weakref
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fastmcp.skills import Skill
from fastmcp.skills.provider import SkillCatalogProvider

from ._errors import ConfigurationError
from ._instructions import instructions_for

if TYPE_CHECKING:
    from fastmcp import FastMCP

logger = logging.getLogger(__name__)

_REQUIRES_KEY = "requires-tools"


@dataclass(frozen=True)
class _RegisteredSkill:
    """A skill read from disk and the tools it requires."""

    skill: Skill
    requires_tools: frozenset[str]


_registry: weakref.WeakKeyDictionary[FastMCP, list[_RegisteredSkill]] = (
    weakref.WeakKeyDictionary()
)


def _requires_tools(skill: Skill) -> frozenset[str]:
    """Return the tool names *skill* declares in ``metadata.requires-tools``.

    Raises:
        ConfigurationError: The value is not a non-empty string.
    """
    metadata = skill.frontmatter.metadata
    if not metadata or _REQUIRES_KEY not in metadata:
        return frozenset()
    value = metadata[_REQUIRES_KEY]
    names = value.split() if isinstance(value, str) else []
    if not names:
        raise ConfigurationError(
            f"skill {skill.name!r}: {_REQUIRES_KEY} must be a whitespace-separated "
            f"string of tool names, e.g. '{_REQUIRES_KEY}: tool_a tool_b'"
        )
    return frozenset(names)


def _load(folder: Path) -> _RegisteredSkill:
    """Read one skill folder, turning a bad folder into a ConfigurationError."""
    try:
        skill = Skill.from_directory(folder)
    except ValueError as exc:
        raise ConfigurationError(f"skill folder {folder.name!r}: {exc}") from exc
    return _RegisteredSkill(skill, _requires_tools(skill))


def register_skills(mcp: FastMCP, root: str | os.PathLike[str]) -> None:
    """Read the skill folders under *root* and record them on *mcp*.

    Each top-level folder holding a ``SKILL.md`` is a skill; hidden
    folders and entries without ``SKILL.md`` are ignored, and a missing
    *root* registers nothing. May be called more than once with different
    roots. Config: *root* is a domain hook (only the server knows where
    its skills live).

    A skill is served only when every tool in its ``metadata`` key
    ``requires-tools`` (one string of whitespace-separated names, as the
    Agent Skills specification types ``metadata`` values) is exposed after
    tag visibility and ``TOOLS_ALLOW`` / ``TOOLS_DENY``; a skill without the
    key is always served. The check runs at ``finalize_instructions``. With
    no visible skill, no skills extension is advertised.

    Args:
        mcp: The server to record the skills on.
        root: Directory whose subfolders are skill folders.

    Raises:
        RuntimeError: Skills were already finalized for *mcp*.
        ConfigurationError: A folder is invalid, a ``requires-tools`` value
            is malformed, or a skill name is already registered.
    """
    if instructions_for(mcp)._frozen:
        raise RuntimeError(
            "skills already finalized; register skills before finalize_instructions"
        )
    base = Path(root)
    entries = sorted(base.iterdir()) if base.is_dir() else []
    found = [
        _load(entry)
        for entry in entries
        if not entry.name.startswith(".") and (entry / "SKILL.md").is_file()
    ]
    recorded = _registry.setdefault(mcp, [])
    taken = {item.skill.name for item in recorded}
    for item in found:
        if item.skill.name in taken:
            raise ConfigurationError(f"skill {item.skill.name!r} is already registered")
        taken.add(item.skill.name)
    recorded.extend(found)
    logger.debug("skills_registered root=%s count=%s", base, len(found))


def _registered_skills(mcp: FastMCP) -> tuple[_RegisteredSkill, ...]:
    """Return the skills recorded on *mcp*, in registration order."""
    return tuple(_registry.get(mcp, ()))


def _serve_visible_skills(
    mcp: FastMCP, exposed: frozenset[str], registered: frozenset[str]
) -> None:
    """Serve every registered skill whose required tools are all exposed.

    A skill with any required tool missing is not served, and one
    ``DEBUG`` line names the operator-hidden and the unregistered tools. The
    skills provider is added only when at least one skill is visible, so a
    server with none advertises no skills extension.

    Args:
        mcp: The server to add the provider to.
        exposed: Tool names a client can call.
        registered: Tool names registered on the server, exposed or not.
    """
    visible: list[Skill] = []
    for item in _registered_skills(mcp):
        missing = item.requires_tools - exposed
        if missing:
            logger.debug(
                "skill_hidden name=%s operator_hidden=%s not_registered=%s",
                item.skill.name,
                ",".join(sorted(missing & registered)) or "none",
                ",".join(sorted(missing - registered)) or "none",
            )
        else:
            visible.append(item.skill)
    if visible:
        mcp.add_provider(SkillCatalogProvider(visible))
