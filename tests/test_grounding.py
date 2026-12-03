"""Regression tests for the Phase 2 grounding fix. Each case is a false alarm seen in the baseline eval."""
from agent.loop import ungrounded_numbers

RES = {"rows": [["AFRICA", 3036], ["ASIA", 3014]], "row_count": 2}


def test_list_ordinals_are_not_numbers():  # t01, t02
    assert ungrounded_numbers("1. AFRICA with 3,036\n2. ASIA with 3,014", RES) == []


def test_numbers_from_the_question_are_grounded():  # s04 "size greater than 45", j07 "in 1995"
    assert ungrounded_numbers("In 1995, AFRICA had 3,036.", RES, question="... shipped in 1995?") == []


def test_iso_dates_matched_whole():  # d05 "range from 1992-01-01 to 1998-08-02"
    seen = [["1992-01-01", "1998-08-02"]]
    assert ungrounded_numbers("Data spans 1992-01-01 to 1998-08-02; AFRICA 3,036.", RES, seen_rows=seen) == []
    assert ungrounded_numbers("Data spans 1992-01-01 to 1999-12-31.", RES, seen_rows=seen) == ["1999-12-31"]


def test_numbers_seen_in_earlier_tool_results():  # a03 order counts, g05 85,988
    assert ungrounded_numbers("AFRICA leads (85,988 rows scanned).", RES, seen_rows=[[85988]]) == []


def test_row_count_and_column_total():  # g04 "5 market segments", j01 "15,000 customers"
    assert ungrounded_numbers("2 regions, 6,050 customers in total.", RES) == []


def test_still_catches_a_wrong_number():
    assert ungrounded_numbers("AFRICA has 3,086 customers.", RES, question="How many?", seen_rows=[[1, 2]]) == [3086.0]
