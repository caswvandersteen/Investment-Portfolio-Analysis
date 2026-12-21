"""`portfolio mcp-demo`: start the demonstration session of D48 the same way every time.

Claude Code's `--mcp-config` takes any number of files, so a prompt written
after it is read as one more file. The command line is therefore built here, in
a fixed and tested order, and Claude Code is started in the root of this
repository whatever folder the command is given in, because the settings, the
server definition and the hooks are found from there.

Before it starts, the command checks what the session needs (the FMP key in the
environment, uv and Claude Code on the PATH, the two files of `.claude/mcp-demo/`)
and installs the pinned server once, so that its first start does not exceed
Claude Code's waiting time.
"""

import json
import shutil
from pathlib import Path

from .capture import KEY_ENV

DEMO_DIR = Path(".claude") / "mcp-demo"
SETTINGS = DEMO_DIR / "settings.json"
SERVERS = DEMO_DIR / "servers.json"
PROMPT_FILE = Path("prompts") / "mcp_ai_boom.md"
PROMPT = f"Follow {PROMPT_FILE.as_posix()}."
SERVER = "finance-toolkit"


class DemoError(Exception):
    pass


def claude_command(claude: str) -> list[str]:
    """The command line of the session: every option with its value, then the prompt as the last argument.

    `--strict-mcp-config` stands between `--mcp-config` and the prompt: it takes no
    value, so it ends the list of configuration files."""
    return [claude,
            "--settings", SETTINGS.as_posix(),
            "--permission-mode", "dontAsk",
            "--mcp-config", SERVERS.as_posix(),
            "--strict-mcp-config",
            PROMPT]


def server_args(root: Path) -> list[str]:
    """The uvx arguments of the pinned server, as `.claude/mcp-demo/servers.json` gives them."""
    server = json.loads((root / SERVERS).read_text(encoding="utf-8"))["mcpServers"][SERVER]
    if server.get("command") != "uvx":
        raise DemoError(f"{SERVERS.as_posix()}: the server is not started with uvx")
    return list(server["args"])


def warm_command(uvx: str, args: list[str]) -> list[str]:
    """Install the pinned server in uv's cache and import it, without starting it."""
    if args[-1] != "financetoolkit-mcp":
        raise DemoError(f"{SERVERS.as_posix()}: the last argument is not financetoolkit-mcp")
    return [uvx, *args[:-1], "python", "-c", "import financetoolkit.mcp_server.mcp_controller; print('Finance Toolkit server ready')"]


def preflight(root: Path, env: dict, which=shutil.which) -> tuple[str, str]:
    """The paths of claude and uvx; a DemoError names everything that is missing."""
    problems = []
    for path in (SETTINGS, SERVERS, PROMPT_FILE):
        if not (root / path).is_file():
            problems.append(f"{(root / path)} is missing; is this the worktree of the branch mcp-toolkit?")
    if not env.get(KEY_ENV):
        problems.append(f"{KEY_ENV} is not set in this terminal; set it once as a user variable and restart VS Code (docs/mcp_demo.md)")
    claude, uvx = which("claude"), which("uvx")
    if claude is None:
        problems.append("claude is not on the PATH")
    if uvx is None:
        problems.append("uvx is not on the PATH; install uv (winget install --id=astral-sh.uv -e) and restart VS Code")
    if problems:
        raise DemoError("; ".join(problems))
    return claude, uvx
