# MCP demonstration: company metrics next to a thesis

Decision D48 in `docs/tool_design.md`; assumptions A35 to A44 in
`docs/assumptions.md`.

In a Claude Code session, Claude retrieves company metrics through the MCP
server of the [Finance Toolkit](https://github.com/JerBouma/FinanceToolkit)
and writes a draft note that sets them next to the thesis of the AI Boom pie
(`ai_bottlenecks` in `config/theses.yaml`). `portfolio mcp-check` then
traces every number of the note to the tool output, and Cas checks a sample of
five numbers against the annual reports.

The demonstration is outside the pipeline: it changes no measurement rule,
result or thesis, gives no buy or sell signal, and its outputs stay in
`output/mcp/` (never committed).

## How the evidence is kept honest

| Step | Who | What |
|---|---|---|
| Session start | Claude Code (hook) | makes `output/mcp/<session>/` and tells Claude where to write |
| Each tool call | Claude Code (hook) | appends the call and its whole output to `tool_log.jsonl` |
| Draft | Claude | writes `draft.md`; every number followed by a source tag |
| Check | `portfolio mcp-check` | traces every number to the log or the thesis; any other number is an error |
| Spot check | Cas | compares five drawn numbers with the annual report in `spot_check.csv` |

In the session Claude can write `draft.md` only. The session runs in the
permission mode `dontAsk`, which refuses whatever the settings do not allow,
without asking; the settings also deny the shell, web access, subagents, and
writing the other files of the run folder, the code, the configuration and the
prompt. So the log it is checked against, and the check itself, are not
written by Claude. The hooks run Python with `-I`, so a module in the current
folder cannot take the place of the package. The worktree holds no private
data (`data/raw/`, `output/live/`), and the settings deny reading it as a
second layer.

A source tag names a cell of the tool output, `[[ticker|indicator|period]]`,
or the thesis, `[[thesis|ai_bottlenecks]]`:

```
Nvidia's gross margin was 75.0% [[NVDA|get_gross_margin|2025]].
```

The tag must name exactly one value of the output: its ticker, its period and
its indicator (with `+growth` for a growth figure, and only then). A number
matches when that value, rounded half up to the decimals written (after
multiplying by 100 for a "%"), equals it, with at least two significant
digits and no more decimals than the server gives. A year may stand without a
tag when it is a period of the tool output and reads as a year ("in 2025",
"FY2025", a table header, "2023-2025"). An error is any number that was
calculated (an average, a difference), taken from another company or year,
written without a tag, written in words or as a symbol ("seventy", "½"), or
made unclear by what stands next to it (a dash or parenthesis before it, text
glued to its tag, a unit after the tag). A tag that follows no number, an
invisible or bidirectional control character, and HTML are errors too. The
draft without its tags must show the same numbers as were checked.

## Once: the key and uv

1. Create a free account at Financial Modeling Prep and copy the API key from
   the dashboard. The free plan has 250 requests a day, five years of data and
   US listings only; nothing in the demonstration needs a paid plan.
2. Store the key as a user environment variable (it is never written to a
   file of the repository):

   ```
   [Environment]::SetEnvironmentVariable("FINANCIAL_MODELING_PREP_API_KEY", "<your key>", "User")
   ```

   Close and reopen VS Code and its terminals, so they see the variable.
3. Install uv, which runs the pinned server in its own environment:

   ```
   winget install --id=astral-sh.uv -e
   ```

The server is `financetoolkit[mcp]==2.4.5`, with its dependencies as
published before the date in `.claude/mcp-demo/servers.json`
(`--exclude-newer`), so every run uses the same code. It keeps a cache in
`%APPDATA%\financetoolkit\`.

## Each demonstration

With the virtual environment of the worktree active, from any folder:

```
portfolio mcp-demo
```

The command checks the key, uv and Claude Code, prepares the pinned server,
and starts Claude Code in the root of the worktree with the demonstration's
settings. It builds the command line itself, because `--mcp-config` takes
every word after it until the next option: a prompt written directly after
it is read as a second configuration file. The session is started as:

```
claude --settings .claude/mcp-demo/settings.json --permission-mode dontAsk --mcp-config .claude/mcp-demo/servers.json --strict-mcp-config "Follow prompts/mcp_ai_boom.md."
```

`--strict-mcp-config` loads only the Finance Toolkit server, and the settings
turn off the claude.ai connectors. File rules in the settings are `Edit(...)`
rules: Claude Code applies them to every tool that writes a file, and does not
match `Write(...)` rules. In the session:

1. The first time in a folder, Claude Code asks whether you trust it. Choose
   "Yes, I trust this folder" (arrow up, Enter): the hooks that record the
   tool output run only in a trusted folder. "No, exit" ends the session.
2. Type `/mcp` first: the list shows `finance-toolkit` only, connected. If it
   shows another server, leave the session and do not continue.
3. Claude calls the Finance Toolkit tools without asking (the settings allow
   them); anything else is refused. Do not change the permission mode during
   the session (Shift+Tab).
4. Wait until Claude says the draft is ready, then leave the session (`/exit`).

Then check the draft:

```
portfolio mcp-check
```

An error names the line of the draft and the reason, for example
`the tool output has 0.7272 for NVDA, get_gross_margin, 2024`. A draft with an
error is not a result: start a new session rather than repairing the numbers
by hand.

When the draft passes, fill in the last three columns of
`output/mcp/<session>/spot_check.csv` in VS Code: the value in the annual
report (10-K or 20-F), in the unit of the draft, the document and page, and a
note when it differs. Run `portfolio mcp-check` again; a difference without a
note is an error.

## Results (21 December 2026)

Two sessions, both on 21 December 2026. Their outputs stay in `output/mcp/`
and are not published: they are data of FMP.

| Run | Result of `portfolio mcp-check` | What followed |
|---|---|---|
| 1 | **Rejected**: 77 errors, none of them a wrong value. Claude had put tags on the next line, and its tag for revenue growth did not match how the tool labels that output. | Only the prompt was changed (commit `048134a`). The check stayed as it was. |
| 2 | **Passed**: 135 numbers, all 135 traced. 104 are values of the tool output and 31 are years that are periods of the output. No warnings. | The spot check below. |

The spot check of run 2: five numbers, drawn by the check, that Cas checked
in the annual reports filed with the SEC.

| Number in the draft | Annual report | Outcome |
|---|---|---|
| NVDA, operating margin, 2024 (Nvidia's fiscal 2025) | 10-K | equal |
| AVGO, operating margin, 2025 | 10-K | equal |
| TSM, revenue growth, 2024 | 20-F | equal |
| CDNS, revenue growth, 2025 | 10-K | equal |
| TSM, return on invested capital, 2023 | 20-F | not reproduced |

The return on invested capital is not a reported figure. The Toolkit
calculates it from FMP's statements (A36), with average equity and debt over
two balance-sheet dates. Which lines FMP counts as total debt is not known.
The number stays in the sample, because replacing it after it was drawn would
be a choice made afterwards.

## What it cannot show

- ASML is not covered: the free FMP plan has US listings only (A35).
- The metrics are those the Finance Toolkit calculates from FMP's statements,
  not the figures a company reports; fiscal years end in different months
  (A36). The spot check shows how far they are apart.
- The check proves that every figure comes from the tool output, not that the
  text draws the right conclusion from it. Cas reads the note.
- The check reads figures. A number in words or as a symbol is an error, but
  a word list cannot know every way to write a number ("a third"), so Cas
  reads for those too.
- The labels "growth" and a single indicator or ticker come from what Claude
  asked for; the server notes an argument it ignored, and the check then
  refuses the call (A43).
- `portfolio mcp-check` warns when the thesis, the check, the settings or the
  prompt have uncommitted changes: a demonstration counts only on committed
  files.
- The text differs between runs; the check does not.
