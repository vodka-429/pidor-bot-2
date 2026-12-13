"""Tests for roulette table text and keyboard."""
import re

from bot.handlers.game.roulette_view import (
    MAX_TABLE_TEXT_LENGTH,
    build_table_keyboard,
    field_title,
    format_bets_compact,
    format_number,
    group_bets_by_field,
    render_closed_table_text,
    render_table_text,
)


def _flat(markup):
    return [button for row in markup.inline_keyboard for button in row]


def test_keyboard_has_eleven_rows_in_expected_layout():
    markup = build_table_keyboard(7, {})
    rows = markup.inline_keyboard
    assert len(rows) == 11
    assert [len(row) for row in rows] == [3, 4, 3, 6, 6, 6, 6, 6, 6, 4, 2]


def test_keyboard_is_compact():
    buttons = {b.callback_data: b.text for b in _flat(build_table_keyboard(7, {}))}
    assert buttons["rl_7_n1"] == "1"
    assert buttons["rl_7_n36"] == "36"
    assert buttons["rl_7_n0"].startswith("🟢")
    assert buttons["rl_7_red"] == "🔴"
    assert buttons["rl_7_black"] == "⚫"


def test_keyboard_shows_sums_only_when_positive():
    buttons = {b.callback_data: b.text for b in _flat(build_table_keyboard(
        7, {"red": 15, "n5": 3, "even": 0}))}
    assert buttons["rl_7_red"] == "🔴 · 15"
    assert buttons["rl_7_n5"] == "5·3"
    assert "·" not in buttons["rl_7_black"]
    assert "·" not in buttons["rl_7_even"]
    assert "·" not in buttons["rl_7_n6"]


def test_keyboard_callbacks_are_valid_and_short():
    pattern = re.compile(r"^rl_\d+_[a-z0-9]+$")
    codes = set()
    for button in _flat(build_table_keyboard(2_147_483_647, {})):
        assert pattern.match(button.callback_data), button.callback_data
        assert len(button.callback_data.encode("utf-8")) <= 64
        codes.add(button.callback_data.split("_", 2)[2])
    assert {"red", "black", "even", "odd", "low", "high", "d1", "d2", "d3"} <= codes
    assert {f"n{n}" for n in range(37)} <= codes
    assert {"c2", "c5", "c10", "c20", "x", "m"} <= codes


def test_keyboard_uses_configured_chips():
    codes = {b.callback_data for b in _flat(build_table_keyboard(1, {}, chips=[1, 3]))}
    assert "rl_1_c1" in codes and "rl_1_c3" in codes and "rl_1_c5" not in codes


def test_text_has_beta_badge_bank_and_last_numbers():
    text = render_table_text(500, 250, [7, 0, 12], {})
    assert "бета" in text
    assert "500" in text and "250" in text
    assert "🔴 7 🟢 0 🔴 12" in text
    assert "Пока никто не ставил" in text


def test_text_without_history():
    assert "пока нет" in render_table_text(10, 5, [], {})


def test_text_groups_bets_by_field_with_names():
    bets = {"red": [("Вася", 10), ("Петя", 5)], "n7": [("Вася", 2)], "d2": [("Петя", 5)]}
    text = render_table_text(100, 50, [], bets)
    assert "🔴 Красное: Вася 10, Петя 5" in text
    assert "13–24: Петя 5" in text
    assert "🔴 7: Вася 2" in text
    assert text.index("Красное") < text.index("13–24") < text.index("🔴 7:")


def test_text_escapes_html_in_names():
    text = render_table_text(1, 1, [], {"red": [("<b>x&y", 1)]})
    assert "&lt;b&gt;x&amp;y" in text
    assert "<b>x" not in text.replace("<b>Казино", "")


def test_text_is_truncated():
    bets = {f"n{n}": [(f"Игрок{i}" * 3, 5) for i in range(40)] for n in range(37)}
    text = render_table_text(1000, 500, [1], bets)
    assert len(text) <= MAX_TABLE_TEXT_LENGTH
    assert "ещё" in text


def test_group_bets_by_field():
    grouped = group_bets_by_field({1: {"red": 5, "n1": 2}, 2: {"red": 3}}, {1: "A", 2: "B"})
    assert grouped == {"red": [("A", 5), ("B", 3)], "n1": [("A", 2)]}


def test_titles_and_closed_text():
    assert format_number(0) == "🟢 0"
    assert field_title("black") == "⚫ Чёрное"
    assert field_title("n8") == "⚫ 8"
    assert "закрыт" in render_closed_table_text()


def test_number_buttons_are_colored_by_wheel():
    buttons = {b.callback_data: b for b in _flat(build_table_keyboard(7, {}))}
    assert buttons["rl_7_n1"].style == "danger"
    assert buttons["rl_7_n36"].style == "danger"
    assert buttons["rl_7_n2"].style is None
    assert buttons["rl_7_n0"].style == "success"
    assert buttons["rl_7_red"].style is None


def test_format_bets_compact_won_and_lost():
    assert format_bets_compact({"red": 30}, 30) == "🔴 30"
    assert format_bets_compact({"black": 5}, 30) == "<s>⚫ 5</s>"
    assert format_bets_compact({"n8": 25, "even": 10}, 30) == "Чёт 10, <s>№8 25</s>"


def test_format_bets_compact_groups_numbers_by_amount_and_outcome():
    bets = {"n30": 5, "n29": 5, "n7": 5, "n13": 5, "n1": 10}
    assert format_bets_compact(bets, 30) == "<s>№1 10</s>, <s>№7, 13, 29 по 5</s>, №30 5"
    assert format_bets_compact({"n3": 5, "n1": 5}, 3) == "<s>№1 5</s>, №3 5"


def test_format_bets_compact_order_outside_before_numbers():
    bets = {"n5": 1, "d3": 2, "red": 3, "low": 4}
    assert format_bets_compact(bets, 5) == "🔴 3, 1–18 4, <s>25–36 2</s>, №5 1"


def test_format_bets_compact_zero_and_empty():
    assert format_bets_compact({"n0": 5, "red": 5, "even": 5}, 0) == "<s>🔴 5</s>, <s>Чёт 5</s>, №0 5"
    assert format_bets_compact({}, 7) == ""
