"""Pluggable weighbridge indicator parser package."""

from weighbridge.parsers.base import BaseParser, ParsedReading, from_kg, normalize_unit, to_kg
from weighbridge.parsers.builtin import ContinuousStreamParser, PlainNumericParser, STGSParser
from weighbridge.parsers.custom import CustomRegexParser, PatternSuggestion, auto_detect_pattern
from weighbridge.parsers.registry import create_parser, list_parser_specs

__all__ = [
    "BaseParser",
    "ContinuousStreamParser",
    "CustomRegexParser",
    "ParsedReading",
    "PatternSuggestion",
    "PlainNumericParser",
    "STGSParser",
    "auto_detect_pattern",
    "create_parser",
    "from_kg",
    "list_parser_specs",
    "normalize_unit",
    "to_kg",
]
