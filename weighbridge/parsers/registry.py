"""Parser registry and factory functions."""

from __future__ import annotations

from weighbridge.config import AppConfig
from weighbridge.parsers.base import BaseParser
from weighbridge.parsers.builtin import ContinuousStreamParser, PlainNumericParser, STGSParser
from weighbridge.parsers.custom import CustomRegexParser


BUILTIN_PARSERS: dict[str, type[BaseParser]] = {
    STGSParser.name: STGSParser,
    PlainNumericParser.name: PlainNumericParser,
    ContinuousStreamParser.name: ContinuousStreamParser,
}


def list_parser_specs() -> list[tuple[str, str, str]]:
    """Return (name, display_name, description) for all available parsers."""
    specs = [
        (cls.name, cls.display_name, cls.description)
        for cls in BUILTIN_PARSERS.values()
    ]
    specs.append((CustomRegexParser.name, CustomRegexParser.display_name, CustomRegexParser.description))
    return specs


def create_parser(config: AppConfig) -> BaseParser:
    """Instantiate the configured parser."""
    name = config.parser_name
    if name == CustomRegexParser.name:
        return CustomRegexParser(
            pattern=config.custom_regex,
            stable_token=config.custom_stable_token,
        )
    cls = BUILTIN_PARSERS.get(name, STGSParser)
    return cls()
