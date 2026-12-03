from decimal import Decimal

from eval.compare import compare


def test_exact_and_decimal():
    assert compare([(Decimal("1.50"),)], [(1.5,)])[0]


def test_agent_rounding_to_2dp_accepted():
    assert compare([(4403.51012857602,)], [(4403.51,)])[0]


def test_rounding_to_integer_rejected():
    assert not compare([(15.5025,)], [(16,)])[0]


def test_wrong_number_rejected():
    assert not compare([(861029316.89,)], [(3444117267.56,)])[0]


def test_extra_agent_columns_ok_and_column_order_free():
    gold = [("ASIA", 3014), ("EUROPE", 2968)]
    agent = [(2968, "EUROPE", "x"), (3014, "ASIA", "y")]
    assert compare(gold, agent)[0]


def test_unordered_rows_must_still_pair_correctly():
    gold = [("A", 1), ("B", 2)]
    swapped = [("A", 2), ("B", 1)]  # each column matches as a multiset, rows don't
    ok, reason = compare(gold, swapped)
    assert not ok and "pair" in reason


def test_ordered_requires_order():
    gold = [("x", 3), ("y", 2)]
    assert compare(gold, gold, ordered=True)[0]
    assert not compare(gold, list(reversed(gold)), ordered=True)[0]


def test_row_count_mismatch():
    assert not compare([(1,)], [(1,), (1,)])[0]


def test_empty():
    assert compare([], [])[0]
