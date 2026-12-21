"""The hooks of the MCP demonstration (docs/tool_design.md, D48): Claude Code, not Claude, records the evidence.

Claude Code runs this module at the start of a demonstration session and after
every call of a tool of the Finance Toolkit server, with the event as JSON on
standard input (both hooks are set in `.claude/mcp-demo/settings.json`):

    python -m portfolio_analysis.ai.capture session-start   # makes output/mcp/<session>/ and tells Claude where to write
    python -m portfolio_analysis.ai.capture post-tool       # appends the call and its output to tool_log.jsonl

Claude cannot write these files in the demonstration session (the settings deny
it), so `portfolio mcp-check` compares the draft with output that Claude did not
write. Nothing here goes over the network.
"""

import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

MCP_DIR = Path("output") / "mcp"
SESSION = "session.json"
LOG = "tool_log.jsonl"
DRAFT = "draft.md"
SERVER = "finance-toolkit"
TOOL_PREFIX = f"mcp__{SERVER}__"
SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{1,100}$")  # used as a folder name, so nothing else
KEY_ENV = "FINANCIAL_MODELING_PREP_API_KEY"
KEY_IN_URL = re.compile(r"(apikey=)[^&\s\"'\\]+", re.IGNORECASE)
REMOVED = "[FMP key removed]"


def redact(text: str) -> str:
    """The text without the FMP key, should an error message of the server quote a request URL."""
    key = os.environ.get(KEY_ENV, "")
    if len(key) >= 8:
        text = text.replace(key, REMOVED)
    return KEY_IN_URL.sub(r"\1" + REMOVED, text)


class CaptureError(Exception):
    pass


def run_dir(event: dict) -> Path:
    """output/mcp/<session id>/ under the project folder of the session."""
    root = os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd")
    if not root:
        raise CaptureError("neither CLAUDE_PROJECT_DIR nor the cwd of the event is given")
    session = event.get("session_id")
    if not isinstance(session, str) or not SESSION_ID.match(session):
        raise CaptureError(f"the session id {session!r} cannot be used as a folder name")
    return Path(root) / MCP_DIR / session


def session_start(event: dict, now: dt.datetime) -> str:
    """Make the run folder and return the line Claude Code adds to the session's context."""
    folder = run_dir(event)
    folder.mkdir(parents=True, exist_ok=True)
    info = folder / SESSION
    if not info.exists():  # a resumed session keeps its folder and its start
        info.write_text(json.dumps({"session_id": event["session_id"], "started": now.isoformat(timespec="seconds"),
                                    "source": event.get("source")}, indent=2) + "\n", encoding="utf-8")
    rel = (MCP_DIR / event["session_id"]).as_posix()
    return (f"MCP demonstration run folder: {rel}/. Write the draft note to {rel}/{DRAFT} and nowhere else. "
            f"The tool output of this session is recorded in {rel}/{LOG} by a hook; `portfolio mcp-check` compares the draft with it.")


def post_tool(event: dict, now: dt.datetime) -> bool:
    """Append one call of a Finance Toolkit tool, its input and its whole output, to the log. False for any other tool."""
    name = event.get("tool_name")
    if not isinstance(name, str) or not name.startswith(TOOL_PREFIX):
        return False  # the matcher of the hook already selects the server; anything else is not evidence
    folder = run_dir(event)
    if not (folder / SESSION).exists():
        raise CaptureError(f"{folder} was not made at the start of the session; start the demonstration as docs/mcp_demo.md says")
    # ASSUMPTION A37: the tool_response of the hook event is the whole output the server returned, not a shortened copy.
    record = {"logged_at": now.isoformat(timespec="seconds"), "tool_use_id": event.get("tool_use_id"), "tool_name": name,
              "tool_input": event.get("tool_input"), "tool_response": event.get("tool_response")}
    with open(folder / LOG, "a", encoding="utf-8") as f:
        f.write(redact(json.dumps(record, ensure_ascii=False)) + "\n")
    return True


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv not in (["session-start"], ["post-tool"]):
        print("usage: python -m portfolio_analysis.ai.capture session-start|post-tool  (the event as JSON on standard input)", file=sys.stderr)
        return 1
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        if not isinstance(event, dict):
            raise CaptureError("the event is not a JSON object")
        now = dt.datetime.now().astimezone()
        if argv[0] == "session-start":
            print(session_start(event, now))
        else:
            post_tool(event, now)
    except (CaptureError, ValueError, OSError) as exc:
        # exit code 2: Claude Code shows this to Claude (after a tool) or to Cas (at the start)
        print(f"MCP demonstration capture failed: {exc}. This output is not recorded, so `portfolio mcp-check` "
              "will not accept numbers taken from it.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
