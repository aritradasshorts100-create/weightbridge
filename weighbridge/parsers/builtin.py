"""Built-in parsers for common industrial weighbridge indicator formats."""

from __future__ import annotations

from datetime import datetime, timezone
import re

from weighbridge.parsers.base import (
    BaseParser,
    ParsedReading,
    invalid_reading,
    normalize_unit,
    to_kg,
)


class STGSParser(BaseParser):
    """Parses standard comma/header formats such as 'ST,GS,+012340kg' or 'US,NT,-00120.5 kg'."""

    name = "st_gs"
    display_name = "Standard ST,GS Format (e.g. ST,GS,+012340kg)"
    description = (
        "Supports Avery/Essae/Mettler-Toledo style comma-separated frames "
        "with stability status (ST/US/OL) and Gross/Net mode (GS/NT)."
    )

    _PATTERN = re.compile(
        r"^(?P<status>ST|US|OL|S|U)\s*[,\s]\s*"
        r"(?:(?P<mode>GS|NT|TR|G|N|T)\s*[,\s]\s*)?"
        r"(?P<weight>[+-]?\s*\d+(?:[.,]\d+)?)\s*"
        r"(?P<unit>kg|kgs|t|mt|ton|tons|tonne|tonnes|lb|lbs|g)?\s*$",
        re.IGNORECASE,
    )

    def parse(self, raw_line: str) -> ParsedReading:
        cleaned = self.clean_frame(raw_line)
        if not cleaned:
            return invalid_reading(raw_line, self.name, "Empty line")

        match = self._PATTERN.match(cleaned)
        if not match:
            return invalid_reading(raw_line, self.name, f"Does not match ST,GS format: {cleaned!r}")

        status = match.group("status").upper()
        mode_raw = (match.group("mode") or "").upper()
        weight_str = match.group("weight").replace(" ", "").replace(",", "")
        try:
            raw_val = float(weight_str)
        except ValueError:
            return invalid_reading(raw_line, self.name, f"Invalid numeric weight: {weight_str!r}")

        unit = normalize_unit(match.group("unit"))
        is_overload = status == "OL"
        is_stable: bool | None = True if status in ("ST", "S") else (False if status in ("US", "U", "OL") else None)
        mode_map = {"GS": "GROSS", "G": "GROSS", "NT": "NET", "N": "NET", "TR": "TARE", "T": "TARE"}
        weight_mode = mode_map.get(mode_raw, "UNKNOWN")

        return ParsedReading(
            weight_kg=to_kg(raw_val, unit),
            raw_value=raw_val,
            unit=unit,
            is_stable_flag=is_stable,
            weight_mode=weight_mode,
            is_overload=is_overload,
            raw_line=raw_line,
            parser_name=self.name,
            valid=not is_overload,
            error="Indicator overload (OL)" if is_overload else "",
            timestamp=datetime.now(timezone.utc),
        )


class PlainNumericParser(BaseParser):
    """Parses plain numeric strings such as '  12340 kg', '+012340', or '12.45 t'."""

    name = "plain_numeric"
    display_name = "Plain Numeric Format (e.g. '  12340 kg')"
    description = "Parses simple numeric weight strings with optional sign, thousands comma, and unit."

    _PATTERN = re.compile(
        r"^\s*(?P<weight>[+-]?\s*(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*"
        r"(?P<unit>kg|kgs|t|mt|ton|tons|tonne|tonnes|lb|lbs|g)?\s*$",
        re.IGNORECASE,
    )

    def parse(self, raw_line: str) -> ParsedReading:
        cleaned = self.clean_frame(raw_line)
        if not cleaned:
            return invalid_reading(raw_line, self.name, "Empty line")

        match = self._PATTERN.match(cleaned)
        if not match:
            return invalid_reading(raw_line, self.name, f"Does not match plain numeric format: {cleaned!r}")

        weight_str = match.group("weight").replace(" ", "").replace(",", "")
        try:
            raw_val = float(weight_str)
        except ValueError:
            return invalid_reading(raw_line, self.name, f"Invalid number: {weight_str!r}")

        unit = normalize_unit(match.group("unit"))
        return ParsedReading(
            weight_kg=to_kg(raw_val, unit),
            raw_value=raw_val,
            unit=unit,
            is_stable_flag=None,
            weight_mode="UNKNOWN",
            is_overload=False,
            raw_line=raw_line,
            parser_name=self.name,
            valid=True,
            timestamp=datetime.now(timezone.utc),
        )


class ContinuousStreamParser(BaseParser):
    """Parses continuous-stream serial indicator formats (STX/ETX, prefixed, reversed, Toledo-like)."""

    name = "continuous_stream"
    display_name = "Continuous Stream Format (STX/ETX, Toledo, Prefixed)"
    description = (
        "Handles continuous RS-232 stream protocols such as STX/ETX frames, "
        "W:+012340kg, '=012340', or multi-field status+weight stream frames."
    )

    _PREFIX_PATTERN = re.compile(
        r"(?:WT|W|WT1|GROSS|NET|G|N)\s*[:=]\s*"
        r"(?P<weight>[+-]?\s*\d+(?:\.\d+)?)\s*"
        r"(?P<unit>kg|kgs|t|mt|ton|tons|lb|lbs|g)?\b"
        r"(?:.*?\b(?P<stable>ST|US|S|U|OK|M)\b)?",
        re.IGNORECASE,
    )

    _TOLEDO_CONTINUOUS = re.compile(
        r"^(?P<sw>[0-9A-Za-z@#\s]{1,4})\s*(?P<sign>[+-]?)\s*(?P<digits>\d{5,7}(?:\.\d+)?)\s*"
        r"(?P<tare>\d{5,7})?\s*(?P<unit>kg|lb|t)?\s*(?P<flag>[SMU\?])?$",
        re.IGNORECASE,
    )

    _REVERSED_STREAM = re.compile(r"^=\s*(?P<rev_digits>[0-9\.\-\+]{5,9})$")

    _GENERIC_FRAME = re.compile(
        r"(?:(?P<pre_flag>ST|US|S|U|M)\s*[,:\s]\s*)?"
        r"(?P<weight>[+-]?\d{1,7}(?:\.\d{1,3})?)\s*"
        r"(?P<unit>kg|kgs|t|mt|ton|tons|lb|lbs|g)?\s*"
        r"(?:[,:\s]?(?P<post_flag>ST|US|OK|MOTION|M))?$",
        re.IGNORECASE,
    )

    def parse(self, raw_line: str) -> ParsedReading:
        has_stx = "\x02" in raw_line
        cleaned = self.clean_frame(raw_line)
        if not cleaned:
            return invalid_reading(raw_line, self.name, "Empty continuous frame")

        # 1. Reversed string protocol (common in older Chinese/Indian indicators: "=043210" -> 012340)
        rev_match = self._REVERSED_STREAM.match(cleaned)
        if rev_match:
            unreversed = rev_match.group("rev_digits")[::-1]
            try:
                raw_val = float(unreversed)
                return ParsedReading(
                    weight_kg=raw_val,
                    raw_value=raw_val,
                    unit="kg",
                    is_stable_flag=None,
                    weight_mode="UNKNOWN",
                    is_overload=False,
                    raw_line=raw_line,
                    parser_name=self.name,
                    valid=True,
                    timestamp=datetime.now(timezone.utc),
                )
            except ValueError:
                pass

        # 2. Key-value continuous stream: "W:+012340kg ST" or "WT=12340"
        pref_match = self._PREFIX_PATTERN.search(cleaned)
        if pref_match:
            raw_val = float(pref_match.group("weight").replace(" ", ""))
            unit = normalize_unit(pref_match.group("unit"))
            flag = (pref_match.group("stable") or "").upper()
            is_stable = True if flag in ("ST", "S", "OK") else (False if flag in ("US", "U", "M") else None)
            mode = "GROSS" if "GROSS" in cleaned.upper() else ("NET" if "NET" in cleaned.upper() else "UNKNOWN")
            return ParsedReading(
                weight_kg=to_kg(raw_val, unit),
                raw_value=raw_val,
                unit=unit,
                is_stable_flag=is_stable,
                weight_mode=mode,
                is_overload=False,
                raw_line=raw_line,
                parser_name=self.name,
                valid=True,
                timestamp=datetime.now(timezone.utc),
            )

        # 3. STX-framed or status+digits stream (e.g. "\x02+012340 00\x03" or "\x02S 012340kg\x03")
        gen_match = self._GENERIC_FRAME.match(cleaned)
        if gen_match:
            raw_val = float(gen_match.group("weight"))
            unit = normalize_unit(gen_match.group("unit"))
            flag = (gen_match.group("pre_flag") or gen_match.group("post_flag") or "").upper()
            is_stable = True if flag in ("ST", "S", "OK") else (False if flag in ("US", "U", "M", "MOTION") else None)
            return ParsedReading(
                weight_kg=to_kg(raw_val, unit),
                raw_value=raw_val,
                unit=unit,
                is_stable_flag=is_stable,
                weight_mode="UNKNOWN",
                is_overload=False,
                raw_line=raw_line,
                parser_name=self.name,
                valid=True,
                timestamp=datetime.now(timezone.utc),
            )

        # 4. Toledo-style continuous frame with status bytes + 6-digit weight + optional 6-digit tare
        tol_match = self._TOLEDO_CONTINUOUS.match(cleaned)
        if tol_match and (has_stx or len(cleaned) >= 6):
            sign = -1.0 if tol_match.group("sign") == "-" else 1.0
            raw_val = sign * float(tol_match.group("digits"))
            unit = normalize_unit(tol_match.group("unit"))
            flag = (tol_match.group("flag") or "").upper()
            is_stable = True if flag == "S" else (False if flag in ("M", "U", "?") else None)
            return ParsedReading(
                weight_kg=to_kg(raw_val, unit),
                raw_value=raw_val,
                unit=unit,
                is_stable_flag=is_stable,
                weight_mode="GROSS",
                is_overload=False,
                raw_line=raw_line,
                parser_name=self.name,
                valid=True,
                timestamp=datetime.now(timezone.utc),
            )

        return invalid_reading(raw_line, self.name, f"Unrecognized continuous frame: {cleaned!r}")
