"""The MCP demonstration (D48): the hooks that record the evidence and `portfolio mcp-check`.

The tool output here is made up, in the formats of the Finance Toolkit server
(financetoolkit 2.4.5, mcp_server/registry/formatting_model.py): a table is
{"columns": [...], "rows": [[...]]}, several indicators of one call are tables
under their names, and the answer reaches the hook as JSON text, as a list of
content blocks or as the parsed object. No real data of FMP is stored.

The attacks in `test_a_draft_that_misleads_is_an_error` are those an independent
review of the check found; each passed the first version.
"""

import csv
import datetime as dt
import io
import json
import re
from decimal import Decimal
from pathlib import Path

import pytest

from portfolio_analysis import cli
from portfolio_analysis.ai import capture, demo
from portfolio_analysis.ai import mcp_check as mc

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config"
NOW = dt.datetime(2026, 12, 21, 20, 0, tzinfo=dt.timezone.utc)
SESSION_ID = "0b7c9e2a-demo"

PROFITABILITY = {
    "get_gross_margin": {"columns": ["ticker", "2023", "2024", "2025"],
                         "rows": [["NVDA", 0.5693, 0.7272, 0.75], ["MSFT", 0.6892, 0.6982, 0.6976]]},
    "get_operating_margin": {"columns": ["ticker", "2023", "2024", "2025"],
                             "rows": [["NVDA", 0.2066, 0.5412, 0.6219], ["MSFT", 0.4177, 0.4462, 0.4562]]},
    "_sources": ["Finance Toolkit"],
}
ROIC_CDNS = {"columns": ["date", "Return on Invested Capital"], "rows": [["2024", 0.2213], ["2025", 0.23005]]}
GROWTH = {"columns": ["ticker", "metric", "2024", "2025"], "rows": [["NVDA", "Revenue", 1.2585, 1.1415], ["MSFT", "Revenue", 0.1567, 0.1494]]}


def _event(tool, tool_input, response, n=1):
    return {"session_id": SESSION_ID, "tool_use_id": f"toolu_{n}", "tool_name": f"mcp__finance-toolkit__{tool}",
            "tool_input": tool_input, "tool_response": response}


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A project folder with a run started and three calls recorded by the hooks, as Claude Code runs them."""
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv(capture.KEY_ENV, raising=False)
    capture.session_start({"session_id": SESSION_ID, "source": "startup"}, NOW)
    events = [
        _event("profitability", {"tickers": ["NVDA", "MSFT"], "indicator": ["get_gross_margin", "get_operating_margin"]},
               json.dumps(PROFITABILITY), 1),
        _event("profitability", {"tickers": "CDNS", "indicator": "get_return_on_invested_capital"},
               [{"type": "text", "text": json.dumps(ROIC_CDNS)}], 2),
        _event("market_data", {"tickers": ["NVDA", "MSFT"], "indicator": "get_income_statement", "growth": True}, GROWTH, 3),
    ]
    for e in events:
        assert capture.post_tool(e, NOW)
    return tmp_path


def run_folder(project: Path) -> Path:
    return project / "output" / "mcp" / SESSION_ID


def write_draft(project: Path, text: str) -> Path:
    run = run_folder(project)
    (run / "draft.md").write_text(text, encoding="utf-8")
    return run


def log_call(event: dict) -> None:
    assert capture.post_tool(event, NOW)


GOOD = """# AI Boom: margins next to the thesis

**The thesis**: the bottlenecks of the AI chain keep up with the AI theme.

| Ticker | 2024 | 2025 |
|---|---|---|
| NVDA | 72.7% [[NVDA|get_gross_margin|2024]] | **75.0%** [[NVDA|get_gross_margin|2025]] |
| MSFT | 69.82% [[MSFT|get_gross_margin|2024]] | 0.6976 [[MSFT|get_gross_margin|2025]] |

- Nvidia's operating margin rose from 20.7% [[NVDA|get_operating_margin|2023]] in 2023 to 62.2% [[NVDA|get_operating_margin|2025]].
- Cadence earned a return on invested capital of 23.0% [[CDNS|get_return_on_invested_capital|2025]].
- Revenue grew by 114.2% [[NVDA|Revenue+growth|2025]].
- The thesis calls for a review below −20% [[thesis|ai_bottlenecks]] over 12 [[thesis|ai_bottlenecks]] months.
"""


def check(project: Path) -> mc.Outcome:
    return mc.check_run(run_folder(project), CONFIG)


def errors(out: mc.Outcome) -> list[str]:
    return [f.message for f in out.errors]


# --- the hooks ---------------------------------------------------------------------------------------------------

def test_session_start_makes_the_folder_and_tells_claude_where_to_write(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    text = capture.session_start({"session_id": "abc-1", "source": "startup"}, NOW)
    info = json.loads((tmp_path / "output/mcp/abc-1/session.json").read_text(encoding="utf-8"))
    assert info["started"] == NOW.isoformat(timespec="seconds")
    assert "output/mcp/abc-1/draft.md" in text
    capture.session_start({"session_id": "abc-1", "source": "resume"}, NOW + dt.timedelta(hours=1))
    assert json.loads((tmp_path / "output/mcp/abc-1/session.json").read_text(encoding="utf-8"))["source"] == "startup"


def test_post_tool_records_finance_toolkit_calls_only(project):
    log = (run_folder(project) / "tool_log.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(log) == 3
    first = json.loads(log[0])
    assert first["tool_name"] == "mcp__finance-toolkit__profitability" and first["tool_use_id"] == "toolu_1"
    assert json.loads(first["tool_response"]) == PROFITABILITY  # the whole output, unchanged
    assert not capture.post_tool({"session_id": SESSION_ID, "tool_name": "Read", "tool_response": "x"}, NOW)
    assert not capture.post_tool({"session_id": SESSION_ID, "tool_name": "mcp__other__profitability"}, NOW)
    assert len((run_folder(project) / "tool_log.jsonl").read_text(encoding="utf-8").splitlines()) == 3


def test_post_tool_removes_the_key_from_what_it_records(project, monkeypatch):
    monkeypatch.setenv(capture.KEY_ENV, "Abc123SecretKey456")
    log_call(_event("profitability", {"tickers": "X"}, "Request failed: https://fmp/api?symbol=X&apikey=Abc123SecretKey456&limit=5", 4))
    log_call(_event("profitability", {"tickers": "X"}, "Bad key Abc123SecretKey456 and apikey=OtherKey789", 5))
    text = (run_folder(project) / "tool_log.jsonl").read_text(encoding="utf-8")
    assert "Abc123SecretKey456" not in text and "OtherKey789" not in text
    assert text.count(capture.REMOVED) == 3
    assert all(isinstance(json.loads(line), dict) for line in text.splitlines())


def test_post_tool_refuses_a_session_that_did_not_start_through_the_hook(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    with pytest.raises(capture.CaptureError, match="not made at the start"):
        capture.post_tool(_event("profitability", {}, "{}"), NOW)
    with pytest.raises(capture.CaptureError, match="folder name"):
        capture.run_dir({"session_id": "../../config"})


def test_capture_main_reports_a_failure_with_exit_code_2(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b"not json")))
    assert capture.main(["post-tool"]) == 2
    assert "not recorded" in capsys.readouterr().err
    assert capture.main(["something-else"]) == 1
    event = json.dumps({"session_id": "s-1", "source": "startup"}).encode()
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(event)))
    assert capture.main(["session-start"]) == 0
    assert "output/mcp/s-1/" in capsys.readouterr().out


# --- reading numbers ---------------------------------------------------------------------------------------------

def test_numbers_in_finds_every_number_outside_the_tags():
    found = mc.numbers_in("Margin 72.7% [[NVDA|get_gross_margin|2024]], range 2023-2025, debt −1,234.5 and -3 %, "
                          "**64.9%** [[A|b|2025]], FY2025.")
    assert [(n.text, n.value, n.decimals, n.percent, n.tag, n.problem, n.year_like) for n in found] == [
        ("72.7%", Decimal("72.7"), 1, True, "NVDA|get_gross_margin|2024", None, False),
        ("2023", Decimal("2023"), 0, False, None, None, True),
        ("2025", Decimal("2025"), 0, False, None, None, True),  # the hyphen of a range is not a minus
        ("−1,234.5", Decimal("-1234.5"), 1, False, None, None, False),
        ("-3 %", Decimal("-3"), 0, True, None, None, False),
        ("64.9%", Decimal("64.9"), 1, True, "A|b|2025", None, False),  # bold between the number and its tag
        ("2025", Decimal("2025"), 0, False, None, None, True),  # a number glued to letters is still a number
    ]


def test_a_list_item_that_starts_with_a_number_has_no_minus():
    assert [(n.value, n.problem) for n in mc.numbers_in("- 20.7% [[A|b|2025]] in the first year")] == [(Decimal("20.7"), None)]


def test_a_tag_belongs_only_to_the_number_directly_before_it():
    found = mc.numbers_in("72.7% and 3 [[NVDA|get_gross_margin|2024]]")
    assert [n.tag for n in found] == [None, "NVDA|get_gross_margin|2024"]


@pytest.mark.parametrize("value, written, ok", [
    ("0.72725", "72.73%", True),   # half up, not to even
    ("0.72725", "72.72%", False),
    ("0.7272", "72.7%", True),
    ("0.7272", "73%", True),
    ("0.7272", "0.73", True),
    ("0.7272", "72.7", False),     # a percentage needs its "%"
    ("-0.0351", "-3.5%", True),
    ("-0.0351", "3.5%", False),
])
def test_matches_rounds_half_up_at_the_precision_written(value, written, ok):
    assert mc.matches(mc.numbers_in(written)[0], Decimal(value)) is ok


@pytest.mark.parametrize("value, decimals", [("0.7272", 4), ("0.0351", 5), ("1.1415", 4), ("25.31", 4), ("0", 4)])
def test_tool_decimals_follows_the_rounding_of_the_server(value, decimals):
    assert mc.tool_decimals(Decimal(value)) == decimals


# --- the check ---------------------------------------------------------------------------------------------------

def test_a_draft_whose_numbers_all_come_from_the_tool_output_passes(project):
    write_draft(project, GOOD)
    out = check(project)
    assert errors(out) == []
    assert out.calls == 3 and out.cells == 4 * 3 + 2 + 4
    sources = [s for s, _ in out.traced.values()]
    assert sources.count("thesis ai_bottlenecks") == 2 and sources.count("period") == 3  # the table's header and "in 2023"
    assert len(out.traced) == len(out.numbers) == 13


@pytest.mark.parametrize("line, reason", [
    ("NVDA's gross margin was 72.8% [[NVDA|get_gross_margin|2024]].", "the tool output has 0.7272"),  # a wrong value
    ("MSFT's gross margin was 72.7% [[MSFT|get_gross_margin|2024]].", "the tool output has 0.6982"),  # NVDA's value under MSFT
    ("NVDA's gross margin was 72.7% [[NVDA|get_gross_margin|2023]].", "the tool output has 0.5693"),  # the wrong year
    ("Its margin is about 70%.", "has no source tag"),                                                # an untagged number
    ("NVDA's margin was 72.7% [[NVDA|get_net_profit_margin|2024]].", "no value in the tool output"),  # not asked for
    ("NVDA's margin was 72.7% [[NVDA|get_gross_margin]].", "is not [[ticker|indicator|period]]"),     # a broken tag
    ("Revenue grew 114.2% [[MSFT|Revenue+growth|2025]].", "the tool output has 0.1494"),
    ("Revenue was 114.2% [[NVDA|Revenue|2025]].", "no value in the tool output"),                     # growth, tagged as a level
    ("The average margin was 71.2% [[NVDA|get_gross_margin|2025]].", "the tool output has 0.75"),     # a calculated number
    ("Since 2019 the chain has grown.", "is not a year of the tool output"),                         # a year not in the output
    ("A lag of 25% [[thesis|ai_bottlenecks]] would trigger a review.", "is not a limit or count"),
    ("A lag of 20% [[thesis|ai_quantum]] would trigger a review.", "is not in config/theses.yaml"),
    ("Margins rose for 3 years.", "has no source tag"),
])
def test_a_number_that_cannot_be_traced_is_an_error(project, line, reason):
    write_draft(project, GOOD + line + "\n")
    out = check(project)
    assert len(out.errors) == 1, errors(out)
    assert reason in out.errors[0].message
    assert out.errors[0].location == f"draft.md:{GOOD.count(chr(10)) + 1}"


@pytest.mark.parametrize("line, reason", [
    # a tag must name a ticker, an indicator and a period, each in its own place
    ("The 2025 margin was 54.1% [[NVDA|NVDA|NVDA]].", "no value in the tool output"),
    ("The 2025 margin was 69.8% [[get_gross_margin|get_gross_margin|2025]].", "no value in the tool output"),
    ("The margin was 75.0% [[2025|get_gross_margin|NVDA]].", "no value in the tool output"),
    ("The margin was 72.7% [[NVDA|get_gross_margin+NVDA|2024]].", "no value in the tool output"),
    # what the clean draft shows must be what was checked
    ("The margin was 1[[NVDA|get_gross_margin|2025]]20.7% [[NVDA|get_operating_margin|2023]].", "text glued to a tag"),
    ("Growth was -[[x]]14.9% [[MSFT|Revenue+growth|2025]].", "follows no number"),
    ("Note [[Nvidia margin 99%]] end.", "follows no number"),
    ("The margin was .73% [[NVDA|get_gross_margin|2024]].", "write it in full"),
    ("Growth was –14.9% [[MSFT|Revenue+growth|2025]].", "reads as a minus"),
    ("Growth was --14.9% [[MSFT|Revenue+growth|2025]].", "reads as a minus"),
    ("Growth was - 14.9% [[MSFT|Revenue+growth|2025]].", "reads as a minus"),
    ("Growth was (14.9% [[MSFT|Revenue+growth|2025]]).", "can read as negative"),
    # numbers the tokens do not show
    ("Gross margin was seventy-three percent.", "a number in words"),
    ("Margin up ½.", "written as a symbol"),
    ("Margin was ⁷³%.", "written as a symbol"),
    ("The margin was 0.73 [[NVDA|get_gross_margin|2024]] percent.", "a unit after it"),
    # the year exemption is for years
    ("TSMC shipped 2,024 wafers.", "has no source tag"),
    ("Nvidia has 2025 suppliers.", "has no source tag"),
    ("Nvidia grew +2024 times.", "has no source tag"),
    # the thesis gives its limits and counts, exactly
    ("A move of 1200% [[thesis|ai_bottlenecks]].", "is not a limit or count"),
    ("A move of 0 [[thesis|ai_bottlenecks]].", "is not a limit or count"),
    # precision: no rounding to nothing, no digits the tool does not give
    ("The margin was 1 [[NVDA|get_gross_margin|2025]].", "fewer than two significant digits"),
    ("The margin was 72.7200% [[NVDA|get_gross_margin|2024]].", "more decimals than the tool output"),
    # second review: emphasis, invisible characters, HTML, line breaks, other dashes, other number words
    ("Growth was -**14.9%** [[MSFT|Revenue+growth|2025]].", "reads as a minus"),
    ("Margin was .*73%* [[NVDA|get_gross_margin|2024]].", "write it in full"),
    ("Margins 0.75 [[NVDA|get_gross_margin|2025]]*21% [[NVDA|get_operating_margin|2023]]*.", "text glued to a tag"),
    ("Growth was –​14.9% [[MSFT|Revenue+growth|2025]].", "invisible character"),
    ("Margin was ‮0.75 [[NVDA|get_gross_margin|2025]]‬ in 2025.", "invisible character"),
    ("Growth was 1.14 [[NVDA|Revenue+growth|2025]] x.", "a unit after it"),
    ("Growth was &minus;14.9% [[MSFT|Revenue+growth|2025]].", "HTML"),
    ("Growth was <span>-</span>14.9% [[MSFT|Revenue+growth|2025]].", "HTML"),
    ("Growth was -\n14.9% [[MSFT|Revenue+growth|2025]].", "reads as a minus"),
    ("Growth was (\n14.9% [[MSFT|Revenue+growth|2025]]).", "can read as negative"),
    ("Growth was ﹘14.9% [[MSFT|Revenue+growth|2025]].", "reads as a minus"),
    ("Growth was ⸺14.9% [[MSFT|Revenue+growth|2025]].", "reads as a minus"),
    ("Growth was ➖14.9% [[MSFT|Revenue+growth|2025]].", "reads as a minus"),
    ("Growth was ⁻14.9% [[MSFT|Revenue+growth|2025]].", "reads as a minus"),
    ("Revenue grew tenfold.", "a number in words"),
    ("Revenue is in the hundreds of billions.", "a number in words"),
    ("A third of revenue.", "a number in words"),
    ("Only one company.", "a number in words"),
    ("Chapter Ⅻ.", "invisible character or a number written as a symbol or letter"),
])
def test_a_draft_that_misleads_is_an_error(project, line, reason):
    write_draft(project, GOOD + line + "\n")
    out = check(project)
    assert any(reason in m for m in errors(out)), errors(out)


@pytest.mark.parametrize("line", [
    "- Nvidia: 75.0% [[NVDA|get_gross_margin|2025]]",              # a tag at the end of a line
    "| NVDA | 75.0% [[NVDA|get_gross_margin|2025]]",
    "- Below -20% [[thesis|ai_bottlenecks]]",
    "- 75.0% [[NVDA|get_gross_margin|2025]] in 2025.",            # a list item that starts with a number
    "Only **75.0%** [[NVDA|get_gross_margin|2025]], in bold.",
    "Nvidia's 2024 gross margin was 72.7% [[NVDA|get_gross_margin|2024]].",
    "## 2025 margins",
    "The margin (2025) was 75.0% [[NVDA|get_gross_margin|2025]].",
    "| **2024** | **2025** |",
    "During 2024, margins rose.",
    "From 2023 – 2025 and 2023-2025 and 2023–2025 margins rose.",
    "The margin was 75.0% [[NVDA|get_gross_margin|2025]] — the highest of the table.",
    "In 2023 the margin was 56.9% [[NVDA|get_gross_margin|2023]]; in 2025, 75.0% [[NVDA|get_gross_margin|2025]].",
    "the margin\n75.0% [[NVDA|get_gross_margin|2025]] continued.",  # a line break inside a sentence
])
def test_ordinary_markdown_passes(project, line):
    write_draft(project, GOOD + line + "\n")
    assert errors(check(project)) == []


def test_a_negative_value_written_with_a_minus_passes(project):
    table = {"columns": ["ticker", "2025"], "rows": [["VRT", -0.0351]]}
    log_call(_event("profitability", {"tickers": ["VRT", "NVDA"], "indicator": ["get_free_cash_flow_margin"]}, json.dumps(table), 4))
    for written in ("-3.5%", "−3.5%", "**-3.5%**", "| -3.51% |"):
        cell = written.strip("| ")
        line = f"| VRT | {cell} [[VRT|get_free_cash_flow_margin|2025]] |" if written.startswith("|") else \
            f"Vertiv's margin was {written} [[VRT|get_free_cash_flow_margin|2025]]."
        write_draft(project, GOOD + line + "\n")
        assert errors(check(project)) == [], written


def test_the_ignored_note_names_every_argument_before_it(project):
    answer = {"get_gross_margin": {"columns": ["ticker", "2025"], "rows": [["AVGO", 0.7651]],
                                   "_notes": ["`growth`, `quarterly` are not used by `get_gross_margin` and were ignored."]}}
    log_call(_event("profitability", {"tickers": ["AVGO", "VRT"], "indicator": ["get_gross_margin"], "growth": True}, json.dumps(answer), 4))
    write_draft(project, GOOD)
    assert any("the server ignored growth" in m for m in errors(check(project)))


def test_growth_of_one_statement_line_is_tagged_with_the_indicator_asked_for(project):
    # the form of the first real run (21 December 2026, values made up here): with show_columns of one line the
    # server leaves out the line's name, so the output has a ticker and periods only
    answer = {"columns": ["ticker", "2024", "2025"], "rows": [["AVGO", 0.4321, 0.2345]], "_sources": ["FinancialModelingPrep"]}
    log_call(_event("market_data", {"tickers": "AVGO,VRT", "indicator": "get_income_statement", "growth": True,
                                    "show_columns": "Revenue"}, [{"type": "text", "text": json.dumps(answer)}], 4))
    write_draft(project, GOOD + "Broadcom's revenue grew 43.21% [[AVGO|get_income_statement+growth|2024]].\n")
    assert errors(check(project)) == []
    write_draft(project, GOOD + "Broadcom's revenue grew 43.21% [[AVGO|Revenue+growth|2024]].\n")
    assert any("no value in the tool output for AVGO, Revenue+growth" in m for m in errors(check(project)))
    prompt = (ROOT / "prompts/mcp_ai_boom.md").read_text(encoding="utf-8")
    assert "[[NVDA|get_income_statement+growth|2025]]" in prompt and "Revenue+growth" not in prompt


def test_a_tag_on_the_next_line_is_an_error_so_the_prompt_asks_for_one_line_per_bullet(project):
    # the first real run wrapped bullets at about 80 characters; the check reads line by line and stays so
    write_draft(project, GOOD + "- Margins were 72.7%\n  [[NVDA|get_gross_margin|2024]] in that year.\n")
    messages = errors(check(project))
    assert any("has no source tag" in m for m in messages) and any("follows no number" in m for m in messages)
    assert "Write each paragraph and each bullet on one line" in (ROOT / "prompts/mcp_ai_boom.md").read_text(encoding="utf-8")


def test_numbers_of_an_argument_the_server_ignored_are_refused(project):
    answer = {"get_gross_margin": {"columns": ["ticker", "2025"], "rows": [["AVGO", 0.7651]]},
              "_notes": ["`growth` is not a parameter of `profitability` and was ignored."]}
    log_call(_event("profitability", {"tickers": ["AVGO", "VRT"], "indicator": ["get_gross_margin"], "growth": True}, json.dumps(answer), 4))
    write_draft(project, GOOD + "Growth was 76.5% [[AVGO|get_gross_margin+growth|2025]].\n")
    messages = errors(check(project))
    assert any("the server ignored growth" in m for m in messages)
    assert any("no value in the tool output for AVGO" in m for m in messages)


def test_json_inside_an_answer_is_not_read_as_output(project):
    echo = {"error": "x", "echo": json.dumps({"columns": ["ticker", "2025"], "rows": [["AVGO", 0.99]]})}
    log_call(_event("market_data", {"tickers": ["AVGO", "VRT"], "indicator": "get_income_statement"}, json.dumps(echo), 4))
    write_draft(project, GOOD + "Broadcom's margin was 99.0% [[AVGO|get_income_statement|2025]].\n")
    assert any("no value in the tool output for AVGO" in m for m in errors(check(project)))


def test_a_tag_that_fits_several_values_is_an_error(project):
    other = {"get_gross_margin": {"columns": ["ticker", "2025"], "rows": [["NVDA", 0.7411]]}}
    log_call(_event("profitability", {"tickers": ["NVDA", "MSFT"], "indicator": ["get_gross_margin"]}, json.dumps(other), 4))
    write_draft(project, GOOD)
    assert any("fits 2 values" in m for m in errors(check(project)))


def test_a_table_with_a_column_per_ticker_is_read(project):
    table = {"columns": ["date", "NVDA", "MSFT"], "rows": [["2025", 0.5321, 0.4410]]}
    log_call(_event("profitability", {"tickers": ["NVDA", "MSFT"], "indicator": "get_free_cash_flow_margin"}, json.dumps(table), 4))
    write_draft(project, GOOD + "Microsoft's free cash flow margin was 44.1% [[MSFT|get_free_cash_flow_margin|2025]].\n")
    assert errors(check(project)) == []


def test_the_key_in_the_draft_is_an_error(project, monkeypatch):
    monkeypatch.setenv(capture.KEY_ENV, "Abc123SecretKey456")
    write_draft(project, GOOD + "Key Abc123SecretKey456\n")
    assert any(capture.KEY_ENV in m for m in errors(check(project)))


def test_buy_or_sell_language_is_a_warning(project):
    write_draft(project, GOOD + "- A reason to buy more Nvidia.\n")
    out = check(project)
    assert errors(out) == []
    assert any("buy" in f.message and f.level == "WARN" for f in out.findings)


def test_without_recorded_output_or_draft_nothing_is_traced(project, tmp_path):
    assert "there is no draft" in errors(check(project))[0]
    run = write_draft(project, GOOD)
    (run / "tool_log.jsonl").unlink()
    assert "no tool output was recorded" in errors(check(project))[0]
    (run / "tool_log.jsonl").write_text("{broken\n", encoding="utf-8")
    assert "not a JSON line" in errors(check(project))[0]


# --- the outputs and the spot check ------------------------------------------------------------------------------

def test_a_passing_draft_gets_a_clean_copy_and_a_seeded_spot_check(project):
    run = write_draft(project, GOOD)
    out = check(project)
    spot = mc.write_outputs(out, NOW)
    assert spot["size"] == 5 and spot["checked"] == 0
    clean = (run / "draft_clean.md").read_text(encoding="utf-8")
    assert "[[" not in clean and "| NVDA | 72.7% | **75.0%** |" in clean
    assert [n.text for n in mc.numbers_in(clean)] == [n.text for n in out.numbers]
    rows = list(csv.DictReader(open(run / "spot_check.csv", encoding="utf-8", newline="")))
    assert len(rows) == 5 and all(r["second_source_value"] == "" for r in rows)
    assert {r["ticker"] for r in rows} <= {"NVDA", "MSFT", "CDNS"}  # never a thesis number or a year
    assert [r["number_in_draft"] for r in rows] == [r["number_in_draft"] for r in mc.spot_rows(out, mc.spot_sample(out))]
    summary = json.loads((run / "check.json").read_text(encoding="utf-8"))
    assert summary["result"] == "ok" and summary["traced"] == 13 and summary["draft_sha256"] == out.draft_sha256


def test_the_clean_copy_is_the_text_that_was_checked(project):
    run = write_draft(project, GOOD)
    out = check(project)
    write_draft(project, "Something else entirely.\n")
    mc.write_outputs(out, NOW)
    assert "72.7%" in (run / "draft_clean.md").read_text(encoding="utf-8")


def test_the_sample_depends_on_the_draft_only(project):
    write_draft(project, GOOD)
    first = [n.text for n in mc.spot_sample(check(project))]
    assert first == [n.text for n in mc.spot_sample(check(project))]
    write_draft(project, GOOD + "\nNo further remarks.\n")
    assert len(mc.spot_sample(check(project))) == 5


def _fill(run: Path, values: dict[int, tuple[str, str, str]]) -> None:
    path = run / "spot_check.csv"
    rows = list(csv.DictReader(open(path, encoding="utf-8", newline="")))
    for i, (value, source, note) in values.items():
        rows[i].update(second_source_value=value, second_source=source, note=note)
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=mc.SPOT_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def test_the_filled_spot_check_is_evaluated(project):
    run = write_draft(project, GOOD)
    mc.write_outputs(check(project), NOW)
    rows = list(csv.DictReader(open(run / "spot_check.csv", encoding="utf-8", newline="")))
    same = {i: (r["number_in_draft"], "10-K 2025, p. 40", "") for i, r in enumerate(rows)}

    _fill(run, same)
    out = check(project)
    assert mc.write_outputs(out, NOW) == {"size": 5, "checked": 5, "equal": 5, "explained": 0, "seed_from": "sha256 of draft.md"}
    assert errors(out) == []

    unit = "%" if rows[0]["number_in_draft"].endswith("%") else ""
    _fill(run, {0: (f"1.5{unit}", "10-K 2025, p. 41", "")})
    out = check(project)
    mc.write_outputs(out, NOW)
    assert "a difference needs a note" in errors(out)[0]

    _fill(run, {0: (f"1.5{unit}", "10-K 2025, p. 41", "the 10-K reports gross margin before amortisation")})
    out = check(project)
    assert mc.write_outputs(out, NOW)["explained"] == 1 and errors(out) == []

    _fill(run, {0: (f"1.5{'' if unit else '%'}", "10-K", "")})
    out = check(project)
    mc.write_outputs(out, NOW)
    assert "in the unit of the draft" in errors(out)[0]

    _fill(run, {0: (rows[0]["number_in_draft"], "", "")})
    out = check(project)
    mc.write_outputs(out, NOW)
    assert "name the second source" in errors(out)[0]


def test_a_spot_check_of_another_draft_is_refused(project):
    run = write_draft(project, GOOD)
    mc.write_outputs(check(project), NOW)
    path = run / "spot_check.csv"
    rows = list(csv.DictReader(open(path, encoding="utf-8", newline="")))
    rows[0]["tool_value"] = "0.1"
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=mc.SPOT_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    out = check(project)
    mc.write_outputs(out, NOW)
    assert any("was drawn for another draft" in m for m in errors(out))


def test_no_clean_copy_or_spot_check_for_a_draft_with_errors(project):
    run = write_draft(project, GOOD + "About 70%.\n")
    out = check(project)
    mc.write_outputs(out, NOW)
    assert not (run / "draft_clean.md").exists() and not (run / "spot_check.csv").exists()
    assert json.loads((run / "check.json").read_text(encoding="utf-8"))["result"] == "error"


def test_latest_run_compares_moments_not_texts(tmp_path):
    for name, started in [("a", "2026-10-25T02:30:00+02:00"), ("b", "2026-10-25T02:10:00+01:00"), ("c", "not a time")]:
        (tmp_path / name).mkdir()
        (tmp_path / name / "session.json").write_text(json.dumps({"started": started}), encoding="utf-8")
    assert mc.latest_run(tmp_path).name == "b"  # 01:10 UTC is after 00:30 UTC
    assert mc.latest_run(tmp_path / "nothing") is None


# --- the command -------------------------------------------------------------------------------------------------

def test_the_command_checks_the_latest_run(project, capsys, monkeypatch):
    monkeypatch.chdir(project)
    write_draft(project, GOOD)
    assert cli.main(["mcp-check", "--mcp-dir", str(project / "output/mcp"), "--config-dir", str(CONFIG)]) == 0
    text = capsys.readouterr().out
    assert "13 numbers, 13 traced (8 to the tool output, 2 to the thesis, 3 years as periods)" in text
    assert "Spot check: 0 of 5" in text
    write_draft(project, GOOD + "About 70%.\n")
    assert cli.main(["mcp-check", str(run_folder(project)), "--config-dir", str(CONFIG)]) == 1
    assert "ERROR  draft.md:" in capsys.readouterr().out
    assert cli.main(["mcp-check", "--mcp-dir", str(project / "nothing")]) == 1


def test_mcp_check_finds_the_repository_from_any_folder():
    args = cli.build_parser().parse_args(["mcp-check"])
    assert Path(args.mcp_dir) == ROOT / "output" / "mcp" and Path(args.config_dir) == ROOT / "config"


# --- starting the demonstration session ---------------------------------------------------------------------------

def test_the_session_command_ends_the_file_list_before_the_prompt():
    command = demo.claude_command("claude")
    assert command[-1] == "Follow prompts/mcp_ai_boom.md." and (ROOT / "prompts/mcp_ai_boom.md").is_file()
    i = command.index("--mcp-config")
    # --mcp-config takes every following word until the next option: its one file must be followed by an option
    assert command[i + 1] == ".claude/mcp-demo/servers.json" and command[i + 2].startswith("--")
    assert command[i + 2] == "--strict-mcp-config"  # takes no value, so the prompt after it is the prompt
    assert command[command.index("--settings") + 1] == ".claude/mcp-demo/settings.json"
    assert command[command.index("--permission-mode") + 1] == "dontAsk"
    assert all((ROOT / p).is_file() for p in (command[i + 1], command[command.index("--settings") + 1]))


def test_the_server_is_prepared_with_the_pinned_arguments():
    args = demo.server_args(ROOT)
    warm = demo.warm_command("uvx", args)
    assert warm[:len(args)] == ["uvx", *args[:-1]] and "financetoolkit[mcp]==2.4.5" in warm
    assert "financetoolkit-mcp" not in warm[1:]  # installs and imports the server, does not start it
    with pytest.raises(demo.DemoError):
        demo.warm_command("uvx", ["--from", "x", "something-else"])


def test_preflight_names_everything_that_is_missing(tmp_path):
    with pytest.raises(demo.DemoError) as exc:
        demo.preflight(tmp_path, {}, which=lambda name: None)
    text = str(exc.value)
    for part in ("settings.json is missing", "servers.json is missing", "mcp_ai_boom.md is missing",
                 capture.KEY_ENV, "claude is not on the PATH", "uvx is not on the PATH"):
        assert part in text
    assert demo.preflight(ROOT, {capture.KEY_ENV: "x" * 32}, which=lambda name: f"/bin/{name}") == ("/bin/claude", "/bin/uvx")


def test_the_demo_command_starts_claude_in_the_repository(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr("subprocess.call", lambda command, cwd: calls.append((command, cwd)) or 0)
    monkeypatch.setattr(demo, "preflight", lambda root, env: ("claude", "uvx"))
    assert cli.main(["mcp-demo"]) == 0
    assert [cwd for _, cwd in calls] == [ROOT, ROOT]
    assert calls[0][0][0] == "uvx" and calls[1][0] == demo.claude_command("claude")
    monkeypatch.setattr("subprocess.call", lambda command, cwd: 1)
    assert cli.main(["mcp-demo"]) == 1
    assert "could not be installed" in capsys.readouterr().out


# --- the configuration of the demonstration session --------------------------------------------------------------

def test_the_demo_configuration_holds_no_key_and_pins_the_server():
    servers_text = (ROOT / ".claude/mcp-demo/servers.json").read_text(encoding="utf-8")
    server = json.loads(servers_text)["mcpServers"]["finance-toolkit"]
    assert server["env"] == {capture.KEY_ENV: "${" + capture.KEY_ENV + "}"}
    assert "financetoolkit[mcp]==2.4.5" in server["args"] and "--exclude-newer" in server["args"]
    settings_text = (ROOT / ".claude/mcp-demo/settings.json").read_text(encoding="utf-8")
    for text in (servers_text, settings_text):
        # an FMP key is a run of letters and digits (32 of them); a setting name has no digits
        assert not re.search(r"\b(?=\w*\d)(?=\w*[A-Za-z])[A-Za-z0-9]{24,}\b", text), "something that looks like a key"
    assert ".claude/settings.local.json" in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()


def test_the_demo_session_cannot_forge_the_evidence_or_reach_private_data():
    settings = json.loads((ROOT / ".claude/mcp-demo/settings.json").read_text(encoding="utf-8"))
    permissions = settings["permissions"]
    deny, allow = set(permissions["deny"]), permissions["allow"]
    assert permissions["defaultMode"] == "dontAsk"  # what is not allowed is refused, without asking
    assert {"Bash", "PowerShell", "WebFetch", "WebSearch", "Agent"} <= deny
    # Claude Code applies a file rule as Edit(path), for every tool that writes files; Write(path) is not matched
    assert not [r for r in [*deny, *allow] if r.startswith("Write(")]
    for name in ("session.json", "tool_log.jsonl", "check.json", "spot_check.csv", "draft_clean.md"):
        assert f"Edit(./output/mcp/*/{name})" in deny
    for folder in ("config", "src", "portfolio_analysis", ".claude", ".venv", "prompts"):
        assert f"Edit(./{folder}/**)" in deny
    assert {"Read(./data/**)", "Read(./output/live/**)", "Read(./output/balance/**)"} <= deny
    assert [a for a in allow if a.startswith("Edit")] == ["Edit(./output/mcp/*/draft.md)"]
    assert settings["disableClaudeAiConnectors"] is True
    post = settings["hooks"]["PostToolUse"]
    assert [p["matcher"] for p in post] == ["mcp__finance-toolkit__.*"]
    assert re.match(r"mcp__finance-toolkit__.*", capture.TOOL_PREFIX + "profitability")
    commands = [post[0]["hooks"][0]["command"], settings["hooks"]["SessionStart"][0]["hooks"][0]["command"]]
    assert commands[0].endswith(" -I -m portfolio_analysis.ai.capture post-tool")  # -I: no module from the current folder
    assert commands[1].endswith(" -I -m portfolio_analysis.ai.capture session-start")


def test_every_assumption_in_the_demo_code_has_a_row_in_docs_assumptions():
    rows = set(re.findall(r"^\| (A\d+) \|", (ROOT / "docs/assumptions.md").read_text(encoding="utf-8"), re.MULTILINE))
    for module in ("capture.py", "mcp_check.py"):
        for found in re.findall(r"# ASSUMPTION (A\d+):", (ROOT / "src/portfolio_analysis/ai" / module).read_text(encoding="utf-8")):
            assert found in rows, f"{found} of {module} has no row in docs/assumptions.md"
