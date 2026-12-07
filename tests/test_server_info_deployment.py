"""Tests for the ``deployment`` block of ``get_server_info``."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import pytest
from fastmcp import Client, FastMCP

import fastmcp_pvl_core._server_info as server_info_module
from fastmcp_pvl_core import (
    ServerConfig,
    apply_tool_visibility,
    register_server_info_tool,
)
from fastmcp_pvl_core._visibility import effective_tool_names


def _server(*, read_only: bool = False) -> FastMCP:
    """A server with a read group, a write group, and get_server_info.

    ``fetch`` carries both ``write`` and ``group:files``; ``search`` carries
    ``group:files`` alone, so hiding ``write`` leaves ``group:files`` visible.
    """
    mcp = FastMCP("t")
    ro = {"read_only_hint": True}
    rw = {"read_only_hint": False}

    @mcp.tool(tags={"group:files"}, annotations=ro)
    def search() -> str:
        return "s"

    @mcp.tool(tags={"group:files", "write"}, annotations=rw)
    def fetch() -> str:
        return "f"

    @mcp.tool(tags={"write", "group:convert"}, annotations=rw)
    def convert() -> str:
        return "c"

    register_server_info_tool(mcp, server_version="1.0.0", server_name="probe")
    if read_only:
        mcp.disable(tags={"write"})
    return mcp


async def _deployment(mcp: FastMCP) -> dict[str, Any]:
    result = await mcp.call_tool("get_server_info", {})
    assert result.structured_content is not None
    return result.structured_content["deployment"]


async def test_read_write_deployment_hides_nothing() -> None:
    assert await _deployment(_server()) == {
        "read_only": False,
        "hidden_tags": [],
        "hidden_tools": [],
        "operator_hidden_tools": [],
    }


async def test_write_tag_disabled_reads_as_read_only() -> None:
    assert await _deployment(_server(read_only=True)) == {
        "read_only": True,
        # group:files keeps its visible carrier (search), so it is not hidden.
        "hidden_tags": ["group:convert", "write"],
        "hidden_tools": ["convert", "fetch"],
        "operator_hidden_tools": [],
    }


async def test_tool_without_annotations_counts_as_writing() -> None:
    mcp = FastMCP("t")

    @mcp.tool
    def bare() -> str:
        return "b"

    register_server_info_tool(mcp, server_version="1.0.0", server_name="probe")
    assert (await _deployment(mcp))["read_only"] is False


async def test_denylist_names_only_registered_hidden_tools() -> None:
    mcp = _server()
    apply_tool_visibility(mcp, ServerConfig(tools_deny=("fetch", "no_such_tool")))
    block = await _deployment(mcp)
    assert block["hidden_tools"] == ["fetch"]
    assert block["operator_hidden_tools"] == ["fetch"]
    # convert still writes, so the deployment is not read-only.
    assert block["read_only"] is False


def test_allowlist_claims_every_tool_it_leaves_out() -> None:
    mcp = _server(read_only=True)
    # Synchronous: the allowlist's zero-match check runs in its own loop.
    apply_tool_visibility(mcp, ServerConfig(tools_allow=("search", "get_server_info")))
    block = asyncio.run(_deployment(mcp))
    # convert is hidden by the write tag too; the allowlist alone hides it.
    assert block["operator_hidden_tools"] == ["convert", "fetch"]
    assert block["hidden_tools"] == ["convert", "fetch"]
    assert block["read_only"] is True


def test_block_agrees_with_skill_gating() -> None:
    mcp = _server(read_only=True)
    config = ServerConfig(tools_deny=("search",))
    apply_tool_visibility(mcp, config)
    exposed = effective_tool_names(mcp, config)
    block = asyncio.run(_deployment(mcp))
    registered = {"search", "fetch", "convert", "get_server_info"}
    assert registered - set(block["hidden_tools"]) == exposed


async def test_block_over_a_client_connection() -> None:
    mcp = _server(read_only=True)
    async with Client(mcp) as client:
        result = await client.call_tool("get_server_info", {})
        assert result.structured_content is not None
        assert result.structured_content["deployment"]["hidden_tools"] == [
            "convert",
            "fetch",
        ]
        # The listing's temporary transport switch does not leak.
        tools = {tool.name for tool in await client.list_tools()}
    assert tools == {"search", "get_server_info"}


async def test_failure_becomes_an_error_block(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def boom(mcp: FastMCP) -> dict[str, Any]:
        raise RuntimeError("enumeration changed at https://u:p@host/x?token=1")

    monkeypatch.setattr(server_info_module, "deployment_block", boom)
    mcp = _server()
    with caplog.at_level(logging.WARNING, logger="fastmcp_pvl_core._server_info"):
        result = await mcp.call_tool("get_server_info", {})
    assert result.structured_content is not None
    payload = result.structured_content
    assert payload["server_version"] == "1.0.0"
    assert payload["deployment"] == {"error": "enumeration changed at https://host/x"}
    assert [r.getMessage() for r in caplog.records] == [
        "server_info_deployment_failed error_type=RuntimeError "
        "error=enumeration changed at https://host/x"
    ]


def test_list_visible_tools_is_public() -> None:
    import fastmcp_pvl_core
    from fastmcp_pvl_core._visibility import list_visible_tools

    assert fastmcp_pvl_core.__all__.count("list_visible_tools") == 1
    assert fastmcp_pvl_core.list_visible_tools is list_visible_tools


async def test_extra_block_built_on_list_visible_tools_matches_deployment() -> None:
    from fastmcp_pvl_core import list_visible_tools

    mcp = FastMCP("t")

    @mcp.tool(tags={"write"}, annotations={"read_only_hint": False})
    def fetch() -> str:
        return "f"

    @mcp.tool(annotations={"read_only_hint": True})
    def search() -> str:
        return "s"

    async def visible() -> dict[str, list[str]]:
        return {"names": sorted(t.name for t in await list_visible_tools(mcp))}

    register_server_info_tool(
        mcp,
        server_version="1.0.0",
        server_name="probe",
        extra_blocks={"visible": visible},
    )
    mcp.disable(tags={"write"})
    result = await mcp.call_tool("get_server_info", {})
    assert result.structured_content is not None
    payload = result.structured_content
    assert payload["visible"] == {"names": ["get_server_info", "search"]}
    assert payload["deployment"]["hidden_tools"] == ["fetch"]
