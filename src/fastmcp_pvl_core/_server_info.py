"""Reusable ``get_server_info`` tool factory.

Lets domain MCP servers register a single tool that reports the wrapper's
own version (``server_version``), what the deployment exposes
(``deployment``) and, optionally, the upstream service's version and further
domain blocks.  This is the one-call sanity check operators want when
verifying that a fresh image is actually serving traffic — see issue #17
for the motivating story (a ``docker pull`` without rebuild leaving an
old image up).

The tool's default description reaches the model on every downstream's
server; how FastMCP builds it and how clients read it is in
``docs/reference/mcp-model-facing-text.md``.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from ._connection import connection_identity
from ._deployment import deployment_block
from ._tool_boundary import tool_boundary
from ._url import redact_urls_in_text

if TYPE_CHECKING:
    from fastmcp import Context, FastMCP

logger = logging.getLogger(__name__)

UpstreamResult = Any
"""What an ``upstream_version`` callable may return.

- ``dict`` — full upstream block; used as-is.
- ``None`` — wrapped as ``{"version": None}``.
- Any other value — coerced via ``str()`` and wrapped as
  ``{"version": "<str>"}``.  This covers bare version strings as well as
  ``Path``-like or numeric values.
"""

UpstreamProvider = Callable[[], Any]
"""Sync or async zero-arg callable; the return value (or its awaited
result, if a coroutine is returned) is interpreted per
:data:`UpstreamResult`."""


_RESERVED_KEYS = frozenset(
    {"server_name", "server_version", "core_version", "protocol", "deployment"}
)
"""Keys that ``upstream_label`` and ``extra_blocks`` must not collide with."""


def _validate_block_keys(
    upstream_label: str,
    upstream_version: UpstreamProvider | None,
    extra_blocks: Mapping[str, UpstreamProvider],
) -> None:
    """Refuse a domain block key that would overwrite another block.

    Raises:
        ValueError: ``upstream_label`` or an ``extra_blocks`` key is reserved,
            or an ``extra_blocks`` key equals ``upstream_label`` while
            ``upstream_version`` is set.
    """
    reserved = sorted(_RESERVED_KEYS)
    if upstream_label in _RESERVED_KEYS:
        raise ValueError(
            f"upstream_label {upstream_label!r} conflicts with reserved "
            f"payload keys {reserved}"
        )
    for key in extra_blocks:
        if key in _RESERVED_KEYS:
            raise ValueError(
                f"extra_blocks key {key!r} conflicts with reserved "
                f"payload keys {reserved}"
            )
        if upstream_version is not None and key == upstream_label:
            raise ValueError(f"extra_blocks key {key!r} conflicts with upstream_label")


async def _provider_block(provider: UpstreamProvider, key: str) -> dict[str, Any]:
    """Call one domain provider and shape its result as a payload block.

    A provider that raises becomes ``{"error": "<message>"}``, so one failing
    lookup never fails the whole call.
    """
    try:
        result: Any = provider()
        if inspect.isawaitable(result):
            result = await result
    except Exception as exc:  # noqa: BLE001 — surface as structured error
        # Redacted on both emit paths, and logged without exc_info: the
        # rendered traceback would print the unredacted message again.
        reason = redact_urls_in_text(str(exc))
        logger.warning(
            "server_info_upstream_lookup_failed block=%s error_type=%s error=%s",
            key,
            type(exc).__name__,
            reason,
        )
        return {"error": reason}

    if isinstance(result, dict):
        return result
    if result is None:
        return {"version": None}
    return {"version": str(result)}


async def _deployment_or_error(mcp: FastMCP) -> dict[str, Any]:
    """The ``deployment`` block, or ``{"error": ...}`` if it cannot be derived."""
    try:
        return await deployment_block(mcp)
    except Exception as exc:  # noqa: BLE001 — the version report must survive
        reason = redact_urls_in_text(str(exc))
        logger.warning(
            "server_info_deployment_failed error_type=%s error=%s",
            type(exc).__name__,
            reason,
        )
        return {"error": reason}


def _protocol_block(ctx: Context) -> dict[str, Any]:
    """The ``protocol`` block of the payload, for the connection *ctx* is on."""
    # Imported lazily, like the helper's own mcp imports below.
    from mcp.types.version import (
        HANDSHAKE_PROTOCOL_VERSIONS,
        MODERN_PROTOCOL_VERSIONS,
    )

    identity = connection_identity(ctx)
    client = None
    if identity.client_name is not None or identity.client_version is not None:
        client = {"name": identity.client_name, "version": identity.client_version}
    return {
        # The SDK negotiates a handshake-era revision through ``initialize``
        # and a modern one per request; the server accepts the union of both.
        "supported_versions": [*HANDSHAKE_PROTOCOL_VERSIONS, *MODERN_PROTOCOL_VERSIONS],
        "version": identity.protocol_version,
        "client": client,
    }


def register_server_info_tool(
    mcp: FastMCP,
    *,
    server_version: str,
    server_name: str,
    upstream_version: UpstreamProvider | None = None,
    upstream_label: str = "upstream",
    extra_blocks: Mapping[str, UpstreamProvider] | None = None,
    tool_name: str = "get_server_info",
    description: str | None = None,
    title: str | None = None,
) -> None:
    """Register a ``get_server_info`` tool on a FastMCP instance.

    The registered tool is read-only and returns a structured payload::

        {
          "server_name": "<server_name>",
          "server_version": "<server_version>",
          "core_version": "<fastmcp_pvl_core.__version__>",
          "protocol": {
            "supported_versions": ["2024-11-05", ..., "2026-07-28"],
            "version": "<revision of this connection>" | None,
            "client": {"name": "...", "version": "..."} | None
          },
          "deployment": {
            "read_only": true | false,
            "hidden_tags": ["write", ...],
            "hidden_tools": ["fetch_pdf", ...],
            "operator_hidden_tools": ["fetch_pdf", ...]
          },
          "<upstream_label>": {"version": "..."},  # only when upstream_version set
          "<extra key>": {...}                     # one per extra_blocks entry
        }

    ``protocol`` describes the connection the call arrived over.
    ``supported_versions`` lists every revision the installed MCP SDK
    negotiates, oldest first. ``version`` is the revision this connection
    speaks, ``None`` when the call has no request context (an in-process
    ``call_tool``). ``client`` is the client's self-reported name and
    version — from ``initialize`` on a handshake-era connection, from the
    request's ``_meta`` on a 2026-07-28 one — and ``None`` when the client
    did not identify itself; each of its two fields is ``None`` when that
    one was missing.

    ``deployment`` says what this deployment exposes, derived at call time
    from the tools a client can see: the listing instruction and skill
    gating read (:func:`~fastmcp_pvl_core.finalize_instructions`), so the
    block and the served skills agree. ``read_only`` is true when every
    visible tool declares ``readOnlyHint: true`` (a tool without annotations
    counts as one that may write). ``hidden_tags`` lists the tags none of
    whose tools is visible; ``hidden_tools`` the registered tools a client
    cannot see; ``operator_hidden_tools`` the part of those the operator's
    ``TOOLS_ALLOW`` / ``TOOLS_DENY`` excludes, as applied by
    :func:`~fastmcp_pvl_core.apply_tool_visibility`. The view is global:
    per-subject authorization does not narrow it. If it cannot be derived
    the block is ``{"error": "<message>"}``.

    If the upstream lookup or an ``extra_blocks`` provider raises, its block
    becomes ``{"error": "<message>"}`` so the tool still returns the wrapper
    info instead of failing the whole call. The message is the exception's,
    with every URL's userinfo, query and fragment removed: an HTTP client's
    error quotes the request URL, and an operator's upstream URL may carry
    credentials.

    Args:
        mcp: The :class:`FastMCP` instance to register on.
        server_version: The wrapper's own version (typically the domain
            project's ``__version__``).
        server_name: The wrapper's package/distribution name (e.g.
            ``"paperless-mcp"``).
        upstream_version: Optional zero-arg callable (sync or async)
            returning a dict (full upstream block), ``None``, or any other
            value (coerced via ``str()`` and wrapped as
            ``{"version": "<str>"}``).
        upstream_label: Key under which the upstream block appears in the
            response.  Defaults to ``"upstream"``.  Must not collide with
            the reserved keys ``server_name``, ``server_version``,
            ``core_version``, ``protocol`` or ``deployment``; this is
            validated eagerly at registration time, even when
            ``upstream_version`` is ``None``.  When no provider is
            configured the label is otherwise unused — no block keyed under
            it appears in the payload.
        extra_blocks: Domain hook — further payload blocks, one per key, in
            mapping order after the upstream block. Each value is a
            provider shaped and guarded exactly like ``upstream_version``.
            Only the domain knows what else its deployment should report.
            A key must not be reserved, nor equal ``upstream_label`` while
            ``upstream_version`` is set. A provider that reports on tool
            availability reads :func:`~fastmcp_pvl_core.list_visible_tools`,
            the listing ``deployment`` is derived from.
        tool_name: Tool name to register.  Defaults to ``"get_server_info"``.
        description: Override for the tool description.  Defaults to a
            built-in description that mentions the wrapper name.  Pass
            ``""`` to register an empty description; only ``None`` triggers
            the default.
        title: Human-readable ``annotations.title`` for the tool, used as
            the label by title-aware MCP clients (e.g. VS Code) instead of
            the raw tool name.  Defaults to ``"Server Info"``; pass ``""``
            to register an empty title; only ``None`` triggers the default.

    Raises:
        ValueError: If ``upstream_label`` or an ``extra_blocks`` key collides
            with a reserved payload key (``server_name``, ``server_version``,
            ``core_version``, ``protocol``, ``deployment``), or an
            ``extra_blocks`` key equals ``upstream_label`` while
            ``upstream_version`` is set.
    """
    blocks = dict(extra_blocks or {})
    _validate_block_keys(upstream_label, upstream_version, blocks)
    if upstream_version is not None:
        blocks = {upstream_label: upstream_version, **blocks}

    # Imported lazily so callers that never use this helper don't pay
    # for the mcp.types import.
    from fastmcp.server.dependencies import get_context
    from mcp.types import ToolAnnotations

    from . import __version__ as core_version

    # Model-facing text: what the call returns and when to choose it, in
    # terms the model sees in the result (``writing-model-facing-text``).
    default_description = (
        f"Report the version information of {server_name}; returns "
        "server_name, server_version, core_version, the MCP protocol revisions "
        "supported and the revision and client of this connection, what this "
        "deployment exposes (whether it is read-only, and which tags and tools "
        "are hidden), and, when configured, the upstream service's version. "
        "Use it when asked which version or build is running, which protocol "
        "revision is in use, or why a tool is unavailable."
    )

    async def get_server_info() -> dict[str, Any]:
        payload: dict[str, Any] = {
            "server_name": server_name,
            "server_version": server_version,
            "core_version": core_version,
            "protocol": _protocol_block(get_context()),
            "deployment": await _deployment_or_error(mcp),
        }
        for key, provider in blocks.items():
            payload[key] = await _provider_block(provider, key)
        return payload

    # Make tracebacks and repr() reflect the registered tool name rather
    # than always showing ``get_server_info``.
    get_server_info.__name__ = tool_name
    get_server_info.__qualname__ = tool_name

    mcp.tool(
        name=tool_name,
        description=default_description if description is None else description,
        annotations=ToolAnnotations(
            read_only_hint=True,
            title="Server Info" if title is None else title,
        ),
    )(tool_boundary(get_server_info))
