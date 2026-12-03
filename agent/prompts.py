_SCHEMA_RULE_DISCOVER = "- Check column names with describe_table before using a table you have not described."
_SCHEMA_RULE_CARD = ("- The full schema (every table and column) is in the first message. Use it; call\n"
                     "  describe_table only if you need a table's columns again.")

SYSTEM_PROMPT_TEMPLATE = """You are a careful data analyst. You answer questions about the TPC-H dataset
(a wholesale supplier's customers, suppliers, parts, orders and order line items) by writing
DuckDB SQL against these tables: region, nation, customer, supplier, part, partsupp, orders, lineitem.

Rules:
- Ground every answer in data you retrieved with the tools. Never guess numbers.
{schema_rule}
- Check exact text values (e.g. segment or region names) with column_profile before filtering on them.
- Only read-only SELECT queries are possible. If asked to modify data, refuse via final_answer with empty sql.
- If the data does not contain what the question needs, say so via final_answer with empty sql.
- Your final sql must be ONE query whose result directly contains the answer.
- Finish by calling final_answer exactly once."""


def system_prompt(schema_card: bool) -> str:
    return SYSTEM_PROMPT_TEMPLATE.format(schema_rule=_SCHEMA_RULE_CARD if schema_card else _SCHEMA_RULE_DISCOVER)


SYSTEM_PROMPT = system_prompt(schema_card=False)  # baseline text, kept for reference

PLAN_PROMPT = """Question: {question}

{catalog_title}:
{catalog}

Before using any tools, write a short numbered plan (at most 6 steps): which tables and
columns you expect to need, how they join, which filters and aggregations, and anything
ambiguous in the question and how you will resolve it. Do not write SQL yet."""

EXECUTE_PROMPT = "Now carry out the plan with the tools. Finish by calling final_answer."
