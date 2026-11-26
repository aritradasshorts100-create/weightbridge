"""Base parser types and unit normalization helpers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
import re


UNIT_TO_KG: dict[str, float] = {
    "kg": 1.0,
    "kgs": 1.0,
    "t": 1000.0,
    "mt": 1000.0,
    "ton": 1000.0,
    "tons": 1000.0,
    "tonne": 1000.0,
    "tonnes": 1000.0,
    "lb": 0.45359237,
    "lbs": 0.45359237,
    "g": 0.001,
}


def normalize_unit(unit: str | None) -> str:
    if not unit:
        return "kg"
    cleaned = unit.strip().lower().rstrip(".")
    if cleaned in ("kgs",):
        return "kg"
    if cleaned in ("mt", "ton", "tons", "tonne", "tonnes"):
        return "t"
    if cleaned in ("lbs",):
        return "lb"
    return cleaned if cleaned in UNIT_TO_KG else "kg"


def to_kg(value: float, unit: str | None) -> float:
    norm = normalize_unit(unit)
    factor = UNIT_TO_KG.get(norm, 1.0)
    return round(value * factor, 3)


def from_kg(value_kg: float, target_unit: str) -> float:
    norm = normalize_unit(target_unit)
    factor = UNIT_TO_KG.get(norm, 1.0)
    return round(value_kg / factor, 3)


@dataclass(frozen=True)
class ParsedReading:
    """Normalized reading produced by a weighbridge indicator parser."""

    weight_kg: float
    raw_value: float
    unit: str
    is_stable_flag: bool | None
    weight_mode: str  # "GROSS", "NET", "TARE", "UNKNOWN"
    is_overload: bool
    raw_line: str
    parser_name: str
    valid: bool = True
    error: str = ""
    timestamp: datetime | None = None

    def with_timestamp(self, ts: datetime | None = None) -> "ParsedReading":
        return ParsedReading(
            weight_kg=self.weight_kg,
            raw_value=self.raw_value,
            unit=self.unit,
            is_stable_flag=self.is_stable_flag,
            weight_mode=self.weight_mode,
            is_overload=self.is_overload,
            raw_line=self.raw_line,
            parser_name=self.parser_name,
            valid=self.valid,
            error=self.error,
            timestamp=ts or datetime.now(timezone.utc),
        )


def invalid_reading(raw_line: str, parser_name: str, error: str) -> ParsedReading:
    return ParsedReading(
        weight_kg=0.0,
        raw_value=0.0,
        unit="kg",
        is_stable_flag=None,
        weight_mode="UNKNOWN",
        is_overload=False,
        raw_line=raw_line,
        parser_name=parser_name,
        valid=False,
        error=error,
        timestamp=datetime.now(timezone.utc),
    )


class BaseParser(ABC):
    """Interface for pluggable weighbridge line parsers."""

    name: str = "base"
    display_name: str = "Base Parser"
    description: str = ""

    @abstractmethod
    def parse(self, raw_line: str) -> ParsedReading:
        """Parse one incoming indicator frame or line."""

    @staticmethod
    def clean_frame(raw_line: str) -> str:
        # Strip STX/ETX/CR/LF and non-printable control chars while preserving spaces inside
        cleaned = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", raw_line)
        return cleaned.strip()
