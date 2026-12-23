"""Чистый расчёт FIFO: без базы и HTTP, поэтому легко проверяется тестами."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Lot:
    id: int
    date: str
    qty: int
    unit_cost: int


@dataclass(frozen=True)
class Sale:
    id: int
    date: str
    qty: int


@dataclass(frozen=True)
class Return:
    """Возврат годного товара. Брак сюда не передаётся: на склад он не возвращается."""
    id: int
    sale_id: int
    date: str
    qty: int


@dataclass(frozen=True)
class Allocation:
    sale_id: int
    purchase_id: int
    qty: int  # минус - товар вернулся в партию
    unit_cost: int
    return_id: int | None = None


class NotEnoughStock(Exception):
    def __init__(self, sale: Sale, missing: int):
        self.sale = sale
        self.missing = missing
        super().__init__(f"sale {sale.id}: missing {missing}")


def allocate(lots: list[Lot], sales: list[Sale], returns: list[Return] = ()) -> list[Allocation]:
    """Распределить продажи одного товара по партиям, от старых к новым.

    Порядок внутри дня: поступления, продажи, возвраты.
    Возврат идёт в те же партии по той же цене; первой возвращается
    единица, списанная последней.
    """
    lots = sorted(lots, key=lambda x: (x.date, x.id))
    left = [lot.qty for lot in lots]
    taken: dict[int, list[list[int]]] = {}  # продажа -> [номер партии, сколько ещё не возвращено]
    result: list[Allocation] = []
    first = 0  # все партии до этой пусты

    events = [(s.date, 0, s.id, s) for s in sales] + [(r.date, 1, r.id, r) for r in returns]
    for _, is_return, _, op in sorted(events, key=lambda e: e[:3]):
        need = op.qty
        if is_return:
            for part in reversed(taken[op.sale_id]):
                back = min(need, part[1])
                if back:
                    i = part[0]
                    part[1] -= back
                    left[i] += back
                    need -= back
                    first = min(first, i)
                    result.append(Allocation(op.sale_id, lots[i].id, -back, lots[i].unit_cost, op.id))
            if need:
                raise ValueError(f"return {op.id}: more than sold")
            continue

        parts = taken.setdefault(op.id, [])
        i = first
        while need:
            if i == len(lots) or lots[i].date > op.date:
                raise NotEnoughStock(op, need)
            take = min(need, left[i])
            if take:
                parts.append([i, take])
                left[i] -= take
                need -= take
                result.append(Allocation(op.id, lots[i].id, take, lots[i].unit_cost))
            if left[i] == 0:
                i += 1
        first = i
    return result
