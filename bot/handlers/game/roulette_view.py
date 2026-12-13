"""Отрисовка стола рулетки: текст (HTML) и клавиатура."""
from html import escape as html_escape
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from bot.handlers.game.roulette_service import ALL_FIELDS, OUTSIDE_FIELDS, field_wins, number_color
from bot.handlers.game.text_static import (
    ROULETTE_COLORS,
    ROULETTE_FIELD_NAMES,
    ROULETTE_FIELD_SHORT_NAMES,
    ROULETTE_TABLE_BANK,
    ROULETTE_TABLE_BETS_HEADER,
    ROULETTE_TABLE_CLOSED,
    ROULETTE_TABLE_HEADER,
    ROULETTE_TABLE_HINT,
    ROULETTE_TABLE_LAST,
    ROULETTE_TABLE_LAST_NONE,
    ROULETTE_TABLE_MORE,
    ROULETTE_TABLE_NO_BETS,
)

MAX_TABLE_TEXT_LENGTH = 3500

# Кнопки: основной ряд внешних ставок и дюжины
_BUTTON_ACTION_WITHDRAW = "x"
_BUTTON_ACTION_MY_BETS = "m"


def format_number(n: int) -> str:
    """'🔴 7', '⚫ 8', '🟢 0'."""
    return f"{ROULETTE_COLORS[number_color(n)]} {n}"


def field_title(code: str) -> str:
    """Название поля для текста стола и тостов."""
    if code in ROULETTE_FIELD_NAMES:
        return ROULETTE_FIELD_NAMES[code]
    return format_number(int(code[1:]))


def _field_sort_key(code: str) -> Tuple[int, int]:
    if code in OUTSIDE_FIELDS:
        return 0, OUTSIDE_FIELDS.index(code)
    return 1, int(code[1:])


def format_bets_compact(bets: Dict[str, int], number: int) -> str:
    """
    Ставки игрока одной строкой для итога вращения (HTML): выигравшие как есть,
    проигравшие в <s>. Числа с одинаковой суммой и исходом склеиваются: '№7, 13, 29 по 5'.
    """
    items: List[Tuple[int, str]] = []  # (ключ порядка, текст)
    number_groups: Dict[Tuple[int, bool], List[int]] = {}
    for code in sorted((c for c in bets if c in ALL_FIELDS), key=_field_sort_key):
        amount = bets[code]
        if amount <= 0:
            continue
        won = field_wins(code, number)
        if code in OUTSIDE_FIELDS:
            text = f"{ROULETTE_FIELD_SHORT_NAMES[code]} {amount}"
            items.append((OUTSIDE_FIELDS.index(code), text if won else f"<s>{text}</s>"))
        else:
            number_groups.setdefault((amount, won), []).append(int(code[1:]))
    numbers_items: List[Tuple[int, str]] = []
    for (amount, won), nums in number_groups.items():
        nums.sort()
        if len(nums) == 1:
            text = f"№{nums[0]} {amount}"
        else:
            text = f"№{nums[0]}, " + ", ".join(str(n) for n in nums[1:]) + f" по {amount}"
        numbers_items.append((nums[0], text if won else f"<s>{text}</s>"))
    numbers_items.sort(key=lambda item: item[0])
    return ", ".join(text for _, text in items + numbers_items)


def group_bets_by_field(
    bets_by_user: Dict[int, Dict[str, int]],
    names: Dict[int, str],
) -> Dict[str, List[Tuple[str, int]]]:
    """{field: [(имя, сумма)]} из {user_id: {field: сумма}}."""
    grouped: Dict[str, List[Tuple[str, int]]] = {}
    for user_id in sorted(bets_by_user):
        for code, amount in bets_by_user[user_id].items():
            grouped.setdefault(code, []).append((names.get(user_id, "?"), amount))
    return grouped


def render_table_text(
    bank_balance: int,
    payout_limit: int,
    last_numbers: Sequence[int],
    bets_by_field: Dict[str, List[Tuple[str, int]]],
) -> str:
    """Текст сообщения со столом. Имена экранируются; длина не больше ~3500 символов."""
    head = [
        ROULETTE_TABLE_HEADER,
        "",
        ROULETTE_TABLE_BANK.format(bank=bank_balance, limit=payout_limit),
        ROULETTE_TABLE_LAST.format(numbers=" ".join(format_number(n) for n in last_numbers))
        if last_numbers else ROULETTE_TABLE_LAST_NONE,
        "",
    ]
    tail = ["", ROULETTE_TABLE_HINT]

    lines: List[str] = []
    for code in sorted((c for c in bets_by_field if c in ALL_FIELDS), key=_field_sort_key):
        players = ", ".join(f"{html_escape(name)} {amount}" for name, amount in bets_by_field[code])
        lines.append(f"{field_title(code)}: {players}")

    if not lines:
        body = [ROULETTE_TABLE_BETS_HEADER, ROULETTE_TABLE_NO_BETS]
    else:
        fixed = len("\n".join(head + [ROULETTE_TABLE_BETS_HEADER] + tail)) + 80
        kept: List[str] = []
        size = fixed
        for line in lines:
            if size + len(line) + 1 > MAX_TABLE_TEXT_LENGTH:
                break
            kept.append(line)
            size += len(line) + 1
        if len(kept) < len(lines):
            kept.append(ROULETTE_TABLE_MORE.format(count=len(lines) - len(kept)))
        body = [ROULETTE_TABLE_BETS_HEADER] + kept
    return "\n".join(head + body + tail)


def render_closed_table_text() -> str:
    return ROULETTE_TABLE_CLOSED


def _label(title: str, totals: Dict[str, int], code: str, sep: str = " · ") -> str:
    total = totals.get(code, 0)
    return f"{title}{sep}{total}" if total > 0 else title


# Цвет кнопки (Bot API 9.4, поле style): красные числа красятся, зеро зелёное,
# чёрные остаются в стиле клиента. Старые клиенты покажут кнопки без цвета.
BUTTON_STYLE_BY_COLOR: Dict[str, Optional[str]] = {"red": "danger", "green": "success", "black": None}


def build_table_keyboard(
    table_id: int,
    totals: Dict[str, int],
    chips: Iterable[int] = (2, 5, 10, 20),
) -> InlineKeyboardMarkup:
    """Компактная клавиатура стола: числа без эмодзи, чтобы шесть кнопок в ряд не обрезались
    на телефоне; суммы по полю показываются, только если они больше нуля."""

    def button(title: str, code: str, sep: str = " · ", style: Optional[str] = None) -> InlineKeyboardButton:
        return InlineKeyboardButton(
            _label(title, totals, code, sep), callback_data=f"rl_{table_id}_{code}", style=style
        )

    def plain(title: str, code: str) -> InlineKeyboardButton:
        return InlineKeyboardButton(title, callback_data=f"rl_{table_id}_{code}")

    rows = [
        [button("🔴", "red"), button("⚫", "black"), button("🟢 0", "n0", style=BUTTON_STYLE_BY_COLOR["green"])],
        [button("Чёт", "even"), button("Нечет", "odd"), button("1–18", "low"), button("19–36", "high")],
        [button("1–12", "d1"), button("13–24", "d2"), button("25–36", "d3")],
    ]
    for start in range(1, 37, 6):
        rows.append([
            button(str(n), f"n{n}", sep="·", style=BUTTON_STYLE_BY_COLOR[number_color(n)])
            for n in range(start, start + 6)
        ])
    rows.append([plain(f"🪙{chip}", f"c{chip}") for chip in chips])
    rows.append([
        plain("↩️ Снять мои", _BUTTON_ACTION_WITHDRAW),
        plain("📋 Мои ставки", _BUTTON_ACTION_MY_BETS),
    ])
    return InlineKeyboardMarkup(rows)
