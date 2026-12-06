"""The ``deployment`` block of ``get_server_info``.

Says what this deployment exposes, derived at call time from the tools a
client can see rather than from configuration flags. The listing is the one
:func:`~fastmcp_pvl_core._visibility.effective_tool_names` reads for
instruction and skill gating, so the block and the served skills agree on
what is hidden. The view is global: per-subject authorization and request
middleware do not narrow it.

Intra-package imports stay relative so a fold-in is a directory rename.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ._icons import _index_tools_by_name
from ._visibility import list_visible_tools, operator_hidden_tools

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from fastmcp import FastMCP
    from fastmcp.tools.base import Tool


def _declares_read_only(tool: Tool) -> bool:
    """Whether *tool* declares ``readOnlyHint: true``.

    MCP's default for a missing hint is ``false``, so a tool without
    annotations counts as one that may write.
    """
    annotations = tool.annotations
    return annotations is not None and annotations.read_only_hint is True


def _hidden_tags(
    registered: Mapping[str, Iterable[Tool]], visible: frozenset[str]
) -> list[str]:
    """Tags carried by at least one registered tool, none of them visible."""
    carriers: dict[str, set[str]] = {}
    for name, versions in registered.items():
        for tool in versions:
            for tag in tool.tags:
                carriers.setdefault(tag, set()).add(name)
    return sorted(tag for tag, names in carriers.items() if not names & visible)


async def deployment_block(mcp: FastMCP) -> dict[str, Any]:
    """Report what *mcp* exposes to clients right now.

    Returns:
        ``read_only``: no visible tool can write, i.e. every visible tool
        declares ``readOnlyHint: true``. ``hidden_tags``: tags none of whose
        tools is visible, so a whole group such as ``write`` is unavailable.
        ``hidden_tools``: registered tools a client cannot see, for any
        reason. ``operator_hidden_tools``: the part of ``hidden_tools`` the
        operator's ``TOOLS_ALLOW`` / ``TOOLS_DENY`` excludes. Lists are
        sorted. Tools only a mounted server provides are not counted as
        registered.

    Raises:
        RuntimeError: FastMCP's component enumeration changed shape.
    """
    tools = await list_visible_tools(mcp)
    visible = frozenset(tool.name for tool in tools)
    registered = _index_tools_by_name(mcp)
    hidden = frozenset(registered) - visible
    return {
        "read_only": all(_declares_read_only(tool) for tool in tools),
        "hidden_tags": _hidden_tags(registered, visible),
        "hidden_tools": sorted(hidden),
        "operator_hidden_tools": sorted(operator_hidden_tools(mcp, hidden)),
    }
