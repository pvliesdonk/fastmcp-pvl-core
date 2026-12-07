"""Operator-facing tool-visibility filtering.

Applies the ``{PREFIX}_TOOLS_ALLOW`` / ``{PREFIX}_TOOLS_DENY`` operator
contract carried by :class:`~fastmcp_pvl_core._config.ServerConfig` to a
FastMCP server, so an instance only exposes the tools its operator wants
— every hidden tool disappears from ``tools/list`` *and* is rejected on
``tools/call``.

The env vars are operator-side configuration; the semantics below are
shape decisions pvl-core owns (downstream servers wire the helper in and
accept them):

- ``{PREFIX}_TOOLS_ALLOW`` — comma-separated explicit tool names; when
  set, the instance exposes *only* these tools.
- ``{PREFIX}_TOOLS_DENY`` — comma-separated explicit tool names; the
  listed tools are hidden.
- Setting both is a :class:`~fastmcp_pvl_core._errors.ConfigurationError`
  (an allowlist already expresses every exclusion).
- Individual names matching no registered tool are inert: neither an
  error nor a warning, so one operator config survives downstream
  releases that add or remove tools. The degenerate case is different:
  an allowlist that leaves *zero* tools exposed logs a ``WARNING`` (the
  server still boots), because a fully mistyped or fully stale
  ``TOOLS_ALLOW`` would otherwise present as a silent total tool outage.
- Only tools are affected; resources, resource templates, and prompts
  stay untouched.
"""

from __future__ import annotations

import asyncio
import logging
import weakref
from collections.abc import Sequence
from typing import TYPE_CHECKING

from fastmcp.server.context import reset_transport, set_transport

from ._errors import ConfigurationError
from ._icons import _index_tools_by_name

if TYPE_CHECKING:
    from fastmcp import FastMCP
    from fastmcp.tools.base import Tool

    from ._config import ServerConfig

logger = logging.getLogger(__name__)

_operator_rules: weakref.WeakKeyDictionary[
    FastMCP, tuple[frozenset[str], frozenset[str]]
] = weakref.WeakKeyDictionary()
"""The ``(allow, deny)`` names :func:`apply_tool_visibility` applied, per server."""


def _reject_both_lists(config: ServerConfig) -> None:
    """Raise if *config* sets both ``tools_allow`` and ``tools_deny``.

    Shared by :func:`apply_tool_visibility` and :func:`effective_tool_names` so
    the message lives in one place.
    """
    if config.tools_allow and config.tools_deny:
        raise ConfigurationError(
            "tools_allow and tools_deny are both set; set at most one — "
            "an allowlist already expresses every exclusion."
        )


def apply_tool_visibility(mcp: FastMCP, config: ServerConfig) -> None:
    """Apply the operator's tool allow-/denylist to *mcp*.

    Call once while building the server, as the *last* step after tools
    are registered and after any visibility calls the server makes
    itself: fastmcp resolves visibility transforms in call order with
    later calls overriding earlier ones, so applying the operator's
    lists last is what makes operator configuration win — and the
    zero-tools-exposed diagnostic below is only meaningful once the
    tools it judges are registered. The filtering itself is
    order-independent: transforms are evaluated at listing/call time and
    cover tools registered (or mounted) afterwards.

    Both parameters are wiring, not hooks: *config* carries the
    operator-side ``tools_allow`` / ``tools_deny`` values (env-driven via
    :meth:`ServerConfig.from_env`), and there is deliberately no kwarg to
    alter the semantics.

    Args:
        mcp: The server instance to filter.
        config: Universal server config; only ``tools_allow`` and
            ``tools_deny`` are read. With neither set this is a no-op.

    Raises:
        ConfigurationError: If ``tools_allow`` and ``tools_deny`` are both
            non-empty. (:meth:`ServerConfig.from_env` already rejects this
            naming the offending env vars; this guard covers directly
            constructed configs.)
    """
    _reject_both_lists(config)
    allow = config.tools_allow
    deny = config.tools_deny
    _operator_rules[mcp] = (frozenset(allow), frozenset(deny))
    if allow:
        mcp.disable(components={"tool"})
        mcp.enable(names=set(allow), components={"tool"})
        logger.info("tool_allowlist_active names=%s", ", ".join(sorted(allow)))
        _warn_if_no_tools_exposed(mcp, allow)
    elif deny:
        mcp.disable(names=set(deny), components={"tool"})
        logger.info("tool_denylist_active names=%s", ", ".join(sorted(deny)))


def _warn_if_no_tools_exposed(mcp: FastMCP, allow: tuple[str, ...]) -> None:
    """Warn when the applied allowlist leaves zero tools exposed.

    A partially matching allowlist stays silent by design, but a fully
    mistyped (or fully stale) ``TOOLS_ALLOW`` turns the instance into a
    silent total tool outage that an operator can only detect from a
    connected client seeing no tools. Warning — not raising — keeps the
    forward-compat tolerance: a deployment must not be taken down by a
    name that stops matching after a downstream upgrade.

    The check needs the (async) listing path, so it runs in a private
    event loop; inside an already-running loop it is skipped rather than
    guessed at. Best-effort by construction: a failure here must never
    take down startup.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        return
    try:
        visible = asyncio.run(mcp.list_tools())
    except Exception:
        logger.debug("tool_allowlist_zero_match_check_skipped", exc_info=True)
        return
    if not visible:
        logger.warning(
            "tool_allowlist_zero_match names=%s consequence=%s action=%s",
            ", ".join(sorted(allow)),
            "this instance exposes ZERO tools",
            "check the configured names for typos or names gone stale after an upgrade",
        )


def registered_tool_names(mcp: FastMCP) -> frozenset[str]:
    """Names of every tool registered on *mcp*, before any visibility rule.

    The enumeration ``register_tool_icons`` uses. Callers that already have the
    effective set use this to tell two reasons a name is missing apart: a local
    name in this set was hidden by visibility, while a name outside it was
    never registered locally (or arrives only through a mounted provider).

    Raises:
        RuntimeError: FastMCP's component enumeration changed shape.
    """
    return frozenset(_index_tools_by_name(mcp))


def operator_hidden_tools(mcp: FastMCP, hidden: frozenset[str]) -> frozenset[str]:
    """The names in *hidden* that the operator's allow- or denylist excludes.

    *hidden* is the set of registered tools a client cannot see; the result
    is the part of it :func:`apply_tool_visibility` accounts for. A tool the
    allowlist leaves out counts even when a tag rule hides it too, since the
    allowlist alone would hide it. Empty when ``apply_tool_visibility`` was
    never called on *mcp* or applied neither list.
    """
    allow, deny = _operator_rules.get(mcp, (frozenset(), frozenset()))
    if allow:
        return hidden - allow
    return hidden & deny


async def list_visible_tools(mcp: FastMCP) -> Sequence[Tool]:
    """List the tools a client can see on *mcp*, as pvl-core counts them.

    The one listing instruction and skill gating
    (:func:`~fastmcp_pvl_core.finalize_instructions`) and
    ``get_server_info``'s ``deployment`` block read. An ``extra_blocks``
    provider that reports on tool availability reads it too, so its block
    cannot drift from ``deployment``.

    The view is global: tag visibility and ``TOOLS_ALLOW`` / ``TOOLS_DENY``
    apply, while request middleware and per-subject authorization do not.
    Call it from a running event loop; during synchronous server
    construction, instruction finalization lists the same set itself.

    Args:
        mcp: The server whose tools to list.

    Returns:
        The visible tools, each with its name, tags and annotations.
    """
    transport_token = set_transport("stdio")
    try:
        return await mcp.list_tools(run_middleware=False)
    finally:
        reset_transport(transport_token)


async def _list_effective_tools(mcp: FastMCP) -> frozenset[str]:
    """Names of the tools :func:`list_visible_tools` returns."""
    return frozenset(tool.name for tool in await list_visible_tools(mcp))


def _list_effective_tools_in_new_loop(mcp: FastMCP) -> frozenset[str]:
    """Run FastMCP's asynchronous listing oracle in a fresh event loop."""
    return asyncio.run(_list_effective_tools(mcp))


def effective_tool_names(mcp: FastMCP, config: ServerConfig) -> frozenset[str]:
    """Return globally visible tool names after FastMCP transforms.

    FastMCP's listing path is the authority for provider mounts, namespaces,
    and ordered key/name/tag visibility transforms. The stdio transport context
    intentionally bypasses component auth: one static instruction string
    cannot vary by authenticated subject. Request middleware and session
    transforms are likewise outside this global startup view.

    The public finalizer is synchronous and must run during synchronous server
    construction. An active event loop is rejected rather than moving
    potentially loop-affine providers onto an unsafe worker loop.

    Raises:
        ConfigurationError: ``tools_allow`` and ``tools_deny`` are both set.
        RuntimeError: Called from an active event loop, or FastMCP's effective
            listing fails.
    """
    _reject_both_lists(config)
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return _list_effective_tools_in_new_loop(mcp)
    raise RuntimeError(
        "instruction finalization requires synchronous server construction; "
        "call finalize_instructions before entering an event loop"
    )
