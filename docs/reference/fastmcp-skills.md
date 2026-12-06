---
type: Reference
title: FastMCP served skills (SEP-2640) and Claude's limits on them
description: Which FastMCP release serves skill folders over MCP, what its skills extension accepts, what a SKILL.md may carry, and what Claude Code does with a served skill.
subject_version: "FastMCP 4.2.0, 4.2.1, 4.2.2 and 4.2.7 (fastmcp-slim); Agent Skills specification and Claude Code docs as read 2026-12-06"
valid_for: "FastMCP 4.x; Claude Code v2.1.331 and later"
generated:
  by: process:researching-references
  at: 2026-12-06
stale_after: 2027-06-06T00:00:00+00:00
verified:
  - by: process:researching-references-refute
    at: 2026-12-06
status: stable
sources:
  - id: fastmcp-slim-4.2.7
    title: fastmcp-slim 4.2.7, fastmcp/skills/ (provider.py, extension.py, models.py, skill.py), installed in .venv
    resource: https://pypi.org/project/fastmcp-slim/4.2.7/
    accessed: 2026-12-06
  - id: fastmcp-slim-wheels
    title: fastmcp-slim 4.2.0, 4.2.1 and 4.2.2 wheels, fastmcp/skills/extension.py compared file by file; fastmcp 4.1.8 wheel
    resource: https://pypi.org/project/fastmcp-slim/#history
    accessed: 2026-12-06
  - id: agentskills-spec
    title: Agent Skills specification, SKILL.md format (frontmatter, metadata field)
    resource: https://agentskills.io/specification
    accessed: 2026-12-06
  - id: claude-code-mcp
    title: Claude Code documentation, Connect Claude Code to tools via MCP (Use skills from MCP servers; MCP skill limitations)
    resource: https://code.claude.com/docs/en/mcp
    accessed: 2026-12-06
---

# FastMCP served skills (SEP-2640) and Claude's limits on them

Read by `_skills.py` (`register_skills`) and the skill gating in
`_instructions.py` (`finalize_instructions`).

## FastMCP releases

- FastMCP 4.2.0 is the first release whose `fastmcp/skills/` package has
  `provider.py`, with `SkillsDirectoryProvider` and `SkillCatalogProvider`;
  the 4.1.8 wheel has no `provider.py` there. [source: fastmcp-slim-wheels]
- The code ships in the `fastmcp-slim` distribution; the `fastmcp` wheel pins
  it to the same version. 4.2.0 and later declare `Requires-Python: >=3.11`;
  4.1.8 declares `>=3.10`. [source: fastmcp-slim-wheels]
- In 4.2.0 and 4.2.1, `SkillsExtension._validate_configuration` raises
  "SkillsExtension does not yet support server-level transforms" when the
  server has any transform, and the proxy path returns nothing for such a
  server; 4.2.2 removed both checks. Tool visibility (`mcp.disable`,
  `mcp.enable`) is a server-level transform. [source: fastmcp-slim-wheels]
- On pvl-core's lowest-direct resolution, FastMCP 4.2.0 and 4.2.1 serve no
  skills once a tool is hidden (three tests in `tests/test_skills.py` fail);
  4.2.2 through 4.2.7 pass, so pvl-core's floor is 4.2.2.
  [observed: `uv run --resolution lowest-direct --python 3.11 pytest tests/test_skills.py` with the fastmcp pin set to each version, Python 3.11.15]
  [pins: tests/test_skills.py::test_tag_hidden_tool_hides_its_skills, tests/test_skills.py::test_operator_deny_hides_skill, tests/test_skills.py::test_legacy_instructions_path_still_gates]

## The provider and the extension

- `SkillManifestProvider.required_extensions()` returns a `SkillsExtension`,
  so adding a skills provider to a server advertises the
  `io.modelcontextprotocol/skills` extension; a server with no skills provider
  advertises none. [source: fastmcp-slim-4.2.7]
  [pins: tests/test_skills.py::test_visible_skill_advertises_extension]
- `SkillsExtension._validate_configuration` raises "does not yet support
  transformed providers" for a skills provider that carries its own
  transforms, and requires each provider to be registered on the server, but
  only when providers are passed explicitly (`providers=`). The
  auto-registered extension that pvl-core relies on skips a transformed
  provider silently in `_candidate_sources`, so such a skill goes unserved
  without an error. [source: fastmcp-slim-4.2.7]
- The skill's resources carry no tags; nothing under `fastmcp/skills/` sets
  `tags`, so a tag-based `mcp.disable(tags=...)` never hides a skill. pvl-core
  therefore gates skills itself by their required tools.
  [observed: `grep -n tags fastmcp/skills/*.py` finds no assignment, fastmcp-slim 4.2.7]

## SKILL.md contents

- `SkillFrontmatter` carries the frontmatter verbatim as JSON-compatible
  values and requires `metadata`, when present, to be a mapping
  ("metadata must be a mapping"). It does not constrain the mapping's values.
  [source: fastmcp-slim-4.2.7]
- `Skill.from_directory` raises `ValueError` when the folder name differs from
  the `name` in `SKILL.md`, and rejects symlinks and special files. A skill
  holds at most `MAX_SKILL_FILES` files and `MAX_SKILL_BYTES` bytes.
  [source: fastmcp-slim-4.2.7]
  [pins: tests/test_skills.py::test_invalid_folder_raises_configuration_error]
- The Agent Skills specification types `metadata` as "a map from string keys
  to string values". pvl-core's `requires-tools` is therefore one string of
  whitespace-separated tool names, not a YAML list.
  [source: agentskills-spec]
  [pins: tests/test_skills.py::test_requires_tools_list_is_rejected]
- The specification says clients may use `metadata` for properties it does
  not define, and recommends reasonably unique key names.
  [source: agentskills-spec]

## Claude Code as the client

- Skills over MCP are a public beta that requires Claude Code v2.1.331 or
  later; it works for claude.ai connectors, servers added with `claude mcp`
  and plugin servers. [source: claude-code-mcp]
- Claude scans a served skill: 100 KB per text file and 400 KB per skill; a
  server shows at most 100 skills. PNG, JPEG, GIF, BMP, ICO, SVG, PDF, font,
  audio and video files and dependency lock files are neither scanned nor
  counted; a skill with an archive, another binary file such as WebP or OTF,
  or text in a folder such as `dist/` does not load. [source: claude-code-mcp]
- Not supported: cloud sessions, `claude -p`, `claude remote-control` server
  mode, GitHub Actions and the Agent SDK; servers in the Desktop app
  (connectors, Desktop extensions, `claude_desktop_config.json`); cloud
  providers, a custom `ANTHROPIC_BASE_URL`, `apiKeyHelper` and
  `ANTHROPIC_AUTH_TOKEN` connections; organisations with HIPAA or zero data
  retention compliance settings. [source: claude-code-mcp]
- On Team and Enterprise plans skills over MCP are off until an Owner turns
  on the Skills over MCP setting (connectors) or `disableDirectMcpSkills` is
  set to `false` in managed settings (other servers). [source: claude-code-mcp]
- Other clients may differ; nothing here was checked against them.
  [unverified: only Claude Code and FastMCP's own client were read]

## Not covered

Per-session transforms, and how clients other than Claude Code list served
skills.
