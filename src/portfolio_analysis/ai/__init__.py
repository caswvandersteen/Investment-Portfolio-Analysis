"""AI applications on top of the tool (docs/tool_design.md, D45 and D48).

`capture` is run by Claude Code's hooks during the MCP demonstration and records
the evidence; `mcp_check` is `portfolio mcp-check`, which traces every number of
the draft note to that evidence. Neither is part of `portfolio run`.
"""
