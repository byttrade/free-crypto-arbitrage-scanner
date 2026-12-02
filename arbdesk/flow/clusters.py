"""Кластеры (футпринт) цена × интервал и объём по ценам за окно. Контракт scalp.md §4.2, §4.3."""
from __future__ import annotations

import math

from .tape import px10

TF = {"15s": 15_000, "30s": 30_000, "1m": 60_000, "5m": 300_000, "15m": 900_000, "1h": 3_600_000}
WIN = {"30m": 1_800_000, "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000, "day": 0}
MIN, DAY = 60_000, 86_400_000


def row_of(p: float, row: float) -> float:
    """Нижняя граница ряда floor(p / row) × row; 1e-9 — от ошибки float (97001.3 / 0.1 = 970012.999…)."""
    return px10(math.floor(p / row + 1e-9) * row)


class Clusters:
    def __init__(self, tf: str, row: float, keep: int) -> None:
        self.tf_name, self.tf, self.row, self.keep = tf, TF[tf], row, keep
        self.cols: dict[int, list] = {}  # t столбца → [b, a, n, {цена ряда: [b, a]}]
        self.last = -1
        self.base_cvd = 0.0  # дельта выброшенных столбцов — cvd не обнуляется при сдвиге окна
        self.full_from = 0  # столбцы раньше — неполные (partial): данных до этого времени нет
        self.dcols: set[int] = set()
        self.dcells: set[tuple[int, float]] = set()

    def add(self, t: int, p: float, q: float, buy: bool) -> None:
        ct = t // self.tf * self.tf
        col = self.cols.get(ct)
        if col is None:
            if len(self.cols) >= self.keep and ct < min(self.cols):
                return  # старше хранимого окна
            col = self.cols[ct] = [0.0, 0.0, 0, {}]
            self.last = max(self.last, ct)
            while len(self.cols) > self.keep:
                old = min(self.cols)
                o = self.cols.pop(old)
                self.base_cvd += o[0] - o[1]
                self.dcols.discard(old)
        r = row_of(p, self.row)
        cell = col[3].get(r)
        if cell is None:
            cell = col[3][r] = [0.0, 0.0]
        i = 0 if buy else 1
        cell[i] += q
        col[i] += q
        col[2] += 1
        self.dcells.add((ct, r))
        self.dcols.add(ct)
        if ct < self.last:  # опоздавшая сделка меняет cvd всех следующих столбцов
            self.dcols.update(c for c in self.cols if c > ct)

    def msg(self, full: bool) -> dict | None:
        if not full and not self.dcells and not self.dcols:
            return None
        cols, cells, cvd = [], [], self.base_cvd
        for ct in sorted(self.cols):
            b, a, n, rows = self.cols[ct]
            cvd += b - a
            if full or ct in self.dcols:
                c = {"t": ct, "b": b, "a": a, "d": b - a, "cvd": cvd, "n": n}
                if ct < self.full_from:
                    c["partial"] = True
                cols.append(c)
            if full:
                cells.extend([ct, r, v[0], v[1]] for r, v in rows.items())
        if not full:
            cells = [[ct, r, *self.cols[ct][3][r]] for ct, r in self.dcells if ct in self.cols]
        self.dcols.clear()
        self.dcells.clear()
        m = {"full": full, "cols": cols, "cells": cells}
        if full:
            m.update(tf=self.tf_name, row=self.row)
        return m


class Profile:
    """Объём по ценам: корзины по минутам, окно скользит шагом 1 мин; `day` — с 00:00 UTC."""

    def __init__(self, win: str, row: float) -> None:
        self.win, self.span, self.row = win, WIN[win], row
        self.mins: dict[int, dict[float, list]] = {}
        self.rows: dict[float, list] = {}
        self.dirty: set[float] = set()
        self.frm = 0

    def _from(self, now: int) -> int:
        return now // DAY * DAY if self.win == "day" else (now - self.span) // MIN * MIN + MIN

    def add(self, t: int, p: float, q: float, buy: bool) -> None:
        m = t // MIN * MIN
        if m < self.frm:
            return
        r = row_of(p, self.row)
        i = 0 if buy else 1
        b = self.mins.setdefault(m, {}).setdefault(r, [0.0, 0.0])
        b[i] += q
        tot = self.rows.get(r)
        if tot is None:
            tot = self.rows[r] = [0.0, 0.0]
        tot[i] += q
        self.dirty.add(r)

    def slide(self, now: int) -> None:
        self.frm = self._from(now)
        for m in [m for m in self.mins if m < self.frm]:
            for r, (b, a) in self.mins.pop(m).items():
                tot = self.rows[r]
                nb, na = tot[0] - b, tot[1] - a
                tot[0] = nb if nb > 1e-9 * b else 0.0  # без остатка ошибки float
                tot[1] = na if na > 1e-9 * a else 0.0
                if tot[0] <= 0 and tot[1] <= 0:
                    del self.rows[r]
                self.dirty.add(r)

    def msg(self, full: bool, now: int) -> dict | None:
        self.slide(now)
        if not full and not self.dirty:
            return None
        if full:
            rows = [[r, v[0], v[1]] for r, v in self.rows.items()]
        else:
            rows = [[r, *self.rows.get(r, (0.0, 0.0))] for r in self.dirty]
        self.dirty.clear()
        return {"full": full, "win": self.win, "from": self.frm, "row": self.row, "rows": rows, **value_area(self.rows)}


def value_area(rows: dict[float, list], share: float = 0.7) -> dict:
    """POC — ряд с наибольшим b + a; VAH/VAL — границы 70 % объёма вокруг POC (на каждом шаге — больший сосед)."""
    if not rows:
        return {"poc": None, "vah": None, "val": None}
    px = sorted(rows)
    vol = [rows[p][0] + rows[p][1] for p in px]
    poc = max(range(len(px)), key=vol.__getitem__)
    lo = hi = poc
    acc, need = vol[poc], share * sum(vol)
    while acc < need and (lo > 0 or hi < len(px) - 1):
        up = vol[hi + 1] if hi < len(px) - 1 else -1.0
        dn = vol[lo - 1] if lo > 0 else -1.0
        if up >= dn:
            hi += 1
            acc += up
        else:
            lo -= 1
            acc += dn
    return {"poc": px[poc], "vah": px[hi], "val": px[lo]}
