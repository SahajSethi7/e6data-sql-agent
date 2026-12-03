from dataclasses import replace

from agent.llm import LLMTurn, ScriptedLLM, ToolCall
from agent.logger import read_log
from agent.loop import run_agent

GOOD_SQL = "SELECT count(*) AS n FROM customer"


def plan():
    return LLMTurn(text="1. count customers")


def call(name, **args):
    return LLMTurn(calls=[ToolCall(id=name, name=name, args=args)])


def types_of(path):
    return [e["type"] for e in read_log(path)]


def test_happy_path_log_has_everything_a_stranger_needs(cfg):
    llm = ScriptedLLM([plan(), call("run_sql", sql=GOOD_SQL), call("final_answer", answer="15,000 customers", sql=GOOD_SQL)])
    r = run_agent("How many customers?", llm, cfg)
    assert r.status == "answered" and r.result["rows"] == [[15000]] and r.ungrounded_numbers == []
    ev = read_log(r.log_path)
    t = [e["type"] for e in ev]
    for needed in ("run_start", "plan", "llm_call", "tool_call", "final", "run_end"):
        assert needed in t
    assert t[0] == "run_start" and t[-1] == "run_end"
    assert [e["seq"] for e in ev] == list(range(1, len(ev) + 1))
    assert ev[-1]["totals"]["llm_calls"] == 3 and ev[-1]["duration_ms"] >= 0
    # the model saw the tool error-free result
    assert llm.received[0][0][1]["rows"] == [[15000]]


def test_hallucinated_number_is_flagged(cfg):
    llm = ScriptedLLM([plan(), call("final_answer", answer="There are 15,500 customers", sql=GOOD_SQL)])
    r = run_agent("How many customers?", llm, cfg)
    assert r.status == "answered" and r.ungrounded_numbers == [15500.0]


def test_decline(cfg):
    llm = ScriptedLLM([plan(), call("final_answer", answer="No email column exists.", sql="")])
    assert run_agent("Email of customer 1?", llm, cfg).status == "declined"


def test_bad_final_sql_is_not_reported_as_answered(cfg):
    llm = ScriptedLLM([plan(), call("final_answer", answer="42", sql="SELECT nope FROM customer")])
    assert run_agent("q", llm, cfg).status == "final_sql_error"


def test_max_steps(cfg):
    c = replace(cfg, max_steps=3)
    llm = ScriptedLLM([plan()] + [call("list_tables")] * 3)
    r = run_agent("q", llm, c)
    assert r.status == "max_steps" and "budget_exceeded" in types_of(r.log_path)


def test_llm_crash_still_closes_log(cfg):
    llm = ScriptedLLM([plan()])  # runs out of turns -> RuntimeError
    r = run_agent("q", llm, cfg)
    assert r.status == "crashed"
    t = types_of(r.log_path)
    assert "error" in t and t[-1] == "run_end"


def test_schema_card_puts_every_column_in_the_first_prompt(cfg):
    llm = ScriptedLLM([plan(), call("final_answer", answer="15,000", sql=GOOD_SQL)])
    r = run_agent("How many customers?", llm, replace(cfg, schema_card=True))
    first = llm.user_messages[0]
    assert "o_totalprice DECIMAL(15,2)" in first and "c_mktsegment VARCHAR" in first
    ev = read_log(r.log_path)
    assert any(e["type"] == "tool_call" and e["name"] == "schema_overview" and e["caller"] == "harness" for e in ev)
    assert "describe_table only if" in ev[0]["system_prompt"]


def test_schema_card_off_reproduces_baseline(cfg):
    llm = ScriptedLLM([plan(), call("final_answer", answer="15,000", sql=GOOD_SQL)])
    r = run_agent("How many customers?", llm, replace(cfg, schema_card=False))
    assert "o_totalprice" not in llm.user_messages[0]
    from agent.prompts import SYSTEM_PROMPT
    assert read_log(r.log_path)[0]["system_prompt"] == SYSTEM_PROMPT
