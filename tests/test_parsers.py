"""Unit tests for built-in and custom regex weighbridge indicator parsers."""

import pytest

from weighbridge.config import AppConfig
from weighbridge.parsers import (
    ContinuousStreamParser,
    CustomRegexParser,
    PlainNumericParser,
    STGSParser,
    auto_detect_pattern,
    create_parser,
)


def test_st_gs_parser_standard_and_units() -> None:
    parser = STGSParser()

    r1 = parser.parse("ST,GS,+012340kg")
    assert r1.valid is True
    assert r1.weight_kg == 12340.0
    assert r1.is_stable_flag is True
    assert r1.weight_mode == "GROSS"

    r2 = parser.parse("US,NT,-000450.5 kg")
    assert r2.valid is True
    assert r2.weight_kg == -450.5
    assert r2.is_stable_flag is False
    assert r2.weight_mode == "NET"

    r3 = parser.parse("ST,GS,14.25 t")
    assert r3.valid is True
    assert r3.weight_kg == 14250.0
    assert r3.unit == "t"

    overload = parser.parse("OL,GS,+999999kg")
    assert overload.valid is False
    assert overload.is_overload is True


def test_plain_numeric_parser() -> None:
    parser = PlainNumericParser()

    r1 = parser.parse("  12340 kg")
    assert r1.valid is True
    assert r1.weight_kg == 12340.0
    assert r1.is_stable_flag is None

    r2 = parser.parse("+28,450")
    assert r2.valid is True
    assert r2.weight_kg == 28450.0

    r3 = parser.parse("22.5 tonnes")
    assert r3.valid is True
    assert r3.weight_kg == 22500.0

    assert parser.parse("INVALID TEXT").valid is False


def test_continuous_stream_parser() -> None:
    parser = ContinuousStreamParser()

    r1 = parser.parse("\x02W:+028450kg ST\x03")
    assert r1.valid is True
    assert r1.weight_kg == 28450.0
    assert r1.is_stable_flag is True

    r2 = parser.parse("WT=10200kg US")
    assert r2.valid is True
    assert r2.weight_kg == 10200.0
    assert r2.is_stable_flag is False

    # Reversed indicator output "=043210" -> 012340
    r3 = parser.parse("=043210")
    assert r3.valid is True
    assert r3.weight_kg == 12340.0

    r4 = parser.parse("\x02S 018750kg\x03")
    assert r4.valid is True
    assert r4.weight_kg == 18750.0
    assert r4.is_stable_flag is True


def test_custom_regex_auto_detect() -> None:
    sample1 = "WT#0024680kg*ST"
    suggestion = auto_detect_pattern(sample1)
    assert suggestion.preview.valid is True
    assert suggestion.preview.weight_kg == 24680.0
    assert suggestion.preview.is_stable_flag is True

    # Verify generated regex also handles unstable variant of same format
    custom = CustomRegexParser(suggestion.regex, suggestion.stable_token)
    r_us = custom.parse("WT#0024650kg*US")
    assert r_us.valid is True
    assert r_us.weight_kg == 24650.0
    assert r_us.is_stable_flag is False

    # Sample without units
    suggestion2 = auto_detect_pattern("NET=19320")
    assert suggestion2.preview.valid is True
    assert suggestion2.preview.weight_kg == 19320.0

    with pytest.raises(ValueError):
        auto_detect_pattern("no numbers here")


def test_parser_registry_factory() -> None:
    cfg = AppConfig(parser_name="plain_numeric")
    assert isinstance(create_parser(cfg), PlainNumericParser)
    cfg.parser_name = "custom_regex"
    assert isinstance(create_parser(cfg), CustomRegexParser)
