"""Validate readings and enforce a single cohort and date for each maintenance session."""

import re
from dataclasses import dataclass
from datetime import date

from .spec import COLUMNS, FEATURES, READING_LIMITS, SPLITS

_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_COLUMN_SET = frozenset(COLUMNS)


@dataclass(frozen=True, slots=True)
class Reading:
    reading_id: str
    vise_id: str
    family: str
    session_id: str
    session_date: date
    split: str
    values: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class InspectionLedger:
    readings: tuple[Reading, ...]


def _identifier(value: str, key: str, line: int) -> str:
    if not 1 <= len(value) <= 64 or not value.isprintable():
        raise ValueError(f"第 {line} 行的 {key} 须为 1 至 64 个可打印字符。")
    return value


def _reading(value: str, key: str, line: int) -> float:
    lower, upper, _ = READING_LIMITS[key]
    message = f"第 {line} 行的 {key} 须为 {lower} 至 {upper} 的有限数值。"
    try:
        number = float(value)
    except (ValueError, OverflowError) as error:
        raise ValueError(message) from error
    if not lower <= number <= upper:
        raise ValueError(message)
    return number


def parse_rows(raw_rows: list[dict[str, str]]) -> InspectionLedger:
    if not isinstance(raw_rows, list) or not raw_rows:
        raise ValueError("巡检台账至少需要一行。")

    readings = []
    ids = set()
    sessions: dict[str, tuple[date, str]] = {}
    vise_families: dict[str, str] = {}
    for line, raw in enumerate(raw_rows, start=2):
        if not isinstance(raw, dict) or raw.keys() != _COLUMN_SET:
            raise ValueError(f"第 {line} 行的列须与模板一致：{', '.join(COLUMNS)}。")
        if any(not isinstance(value, str) for value in raw.values()):
            raise ValueError(f"第 {line} 行须提供完整的 CSV 单元格。")
        cells = {key: value.strip() for key, value in raw.items()}
        reading_id, vise, family, session = (
            _identifier(cells[key], key, line) for key in ("reading_id", "vise_id", "family", "session_id")
        )
        if reading_id in ids:
            raise ValueError(f"第 {line} 行的 reading_id {reading_id} 重复。")
        ids.add(reading_id)
        day_text = cells["session_date"]
        if not _DATE.fullmatch(day_text):
            raise ValueError(f"第 {line} 行的 session_date 须使用 YYYY-MM-DD 格式。")
        try:
            day = date.fromisoformat(day_text)
        except ValueError as error:
            raise ValueError(f"第 {line} 行的巡检日期无效：{day_text}。") from error
        split = cells["split"]
        if split not in SPLITS:
            raise ValueError(f"第 {line} 行的 split 须为 baseline、calibration 或 candidate。")
        if sessions.setdefault(session, (day, split)) != (day, split):
            raise ValueError(f"场次 {session} 须使用同一日期和样本用途，不能跨拟合、校准或待巡检批次。")
        if vise_families.setdefault(vise, family) != family:
            raise ValueError(f"台钳 {vise} 的系列不一致。")
        values = tuple(_reading(cells[key], key, line) for key in FEATURES)
        readings.append(Reading(reading_id, vise, family, session, day, split, values))

    if not any(reading.split == "candidate" for reading in readings):
        raise ValueError("巡检台账至少需要一条 candidate 读数。")
    return InspectionLedger(tuple(sorted(readings, key=lambda reading: (reading.session_date, reading.reading_id))))
