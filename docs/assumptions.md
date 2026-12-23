# Assumptions

Every assumption the numbers rest on, with where it lives in the code and
where it is decided. A new assumption is added in the same commit as the
code that makes it, with a comment `# ASSUMPTION A<nn>: <one sentence>` on the
line where it is made.

- **Area** is one of: Data, Prices, FX, Dividends and costs, Benchmark,
  Calculation, Theses, Live, AI.
- **Status** is `decided` (a decision in `docs/tool_design.md` or a rule of the
  measurement rules), `open` (no decision yet) or `limitation` (accepted on
  purpose and stated).
- **Decided in** points to a D-number of `docs/tool_design.md` or a section of
  `docs/measurement_rules.md`. An assumption is not a new decision: it points
  to the decision.

The assumptions A1 to A34 of the existing analysis are still to be moved here;
this file starts with those of the MCP demonstration (D48).

| ID | Area | Assumption | Code | Decided in | Effect if wrong | Status |
|----|------|------------|------|------------|-----------------|--------|
| A35 | AI | The free FMP plan covers companies listed in the US only, and an ADR (TSM) counts as such; ASML, listed in Amsterdam, is left out of the AI Boom note. | prompts/mcp_ai_boom.md | D48 (5) | A call returns no data for a ticker; the note must say so and the check accepts no number for it. | limitation |
| A36 | AI | The metrics are those the Finance Toolkit (2.4.5) calculates from FMP's statements, per fiscal year as the Toolkit labels it; they are not the figures a company reports, and fiscal years end in different months. | prompts/mcp_ai_boom.md | D48 (5) | A metric differs from the annual report; the spot check shows the difference and its note explains it. | limitation |
| A37 | AI | The `tool_response` a PostToolUse hook receives is the whole output the server returned, not a shortened copy. | src/portfolio_analysis/ai/capture.py | D48 (3) | A number Claude saw is missing from the log, so the check rejects a correct draft; it cannot accept a wrong one. | open: confirm in the first run |
| A38 | AI | A value of the tool output matches a number of the draft when, rounded half up to the decimals written (after multiplying by 100 for a "%"), it equals that number; the number has at least two significant digits and no more decimals than the server gives. Only figures are checked: a number in words (from a list) or as a symbol (½, ², Ⅻ), an invisible or bidirectional control character, and HTML are errors, not passes; a sign or dot is looked for through markdown emphasis and across a soft line break. | src/portfolio_analysis/ai/mcp_check.py | D48 (3) | A correctly rounded number is rejected (for example one rounded half to even); never a wrong one accepted. | decided |
| A39 | AI | A year without a tag is traced when it is a period of the tool output and reads as a year: four digits without sign after "in", "since", "the", "FY", a possessive and the like, in a heading, a table cell or parentheses, or in a range such as 2023-2025. | src/portfolio_analysis/ai/mcp_check.py | D48 (3) | A year in another place needs a tag or is an error; a quantity that looks like a year ("2025 suppliers") is an error. A quantity equal to a period of the output in a year context ("rose to 2025") passes: a limitation, narrow because it must equal a period exactly. | decided |
| A40 | AI | Margins, returns on capital and growth rates are free of currency, so companies that report in USD and in TWD (TSM) stand in one table. | prompts/mcp_ai_boom.md | D48 (5) | Only amounts depend on the currency; the prompt asks for ratios only. | decided |
| A41 | AI | Claude in the demonstration session cannot reach private data or change what it is checked against: the worktree holds no `data/raw/` or `output/live/`; the session runs in the permission mode `dontAsk`, so a read outside the folder or any write other than `draft.md` is refused without asking; the deny rules of `.claude/mcp-demo/settings.json` are a second layer that Claude Code applies on a best-effort basis to tools other than Read and Write. Cas does not switch the mode during the session. | .claude/mcp-demo/settings.json | D48 (2) | Private data could reach the context of a session that calls an external service, or the evidence could be changed. | limitation |
| A43 | AI | The indicator, the tickers and `growth` of a call, as Claude asked for them, label the values of its output where the output does not name them itself; a call whose answer notes that the server ignored one of these arguments is not accepted. | src/portfolio_analysis/ai/mcp_check.py | D48 (3) | A value could carry a label it does not have if the server ignored an argument without noting it; the server of 2.4.5 notes every argument it does not use. | limitation |
| A44 | AI | The server rounds every value to four decimals and at least four significant digits (`formatting_model.py` of financetoolkit 2.4.5), so a number of the draft has no more decimals than that. | src/portfolio_analysis/ai/mcp_check.py | D48 (3) | A later version that gives more decimals makes the check reject correct numbers until this is updated; the version is pinned. | decided |
| A42 | AI | A second source agrees with the draft when its value, rounded half up to the decimals of the draft, equals the number of the draft; a difference is kept with a note, never corrected. | src/portfolio_analysis/ai/mcp_check.py | D48 (3) | A difference that is only rounding needs a note. | decided |
