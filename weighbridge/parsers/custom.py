"""Custom regex parser and automatic sample-line pattern detector."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import re

from weighbridge.parsers.base import (
    BaseParser,
    ParsedReading,
    invalid_reading,
    normalize_unit,
    to_kg,
)


@dataclass(frozen=True)
class PatternSuggestion:
    """Result of auto-detecting a regex pattern from a user-provided raw indicator line."""

    regex: str
    stable_token: str
    preview: ParsedReading
    explanation: str


class CustomRegexParser(BaseParser):
    """User-configurable regex parser supporting named capture groups."""

    name = "custom_regex"
    display_name = "Custom Regex Parser"
    description = (
        "Uses a custom regular expression with named group (?P<weight>...) "
        "and optional (?P<unit>...) and (?P<stable>...)."
    )

    def __init__(
        self,
        pattern: str = r"(?P<weight>[+-]?\d+(?:\.\d+)?)\s*(?P<unit>kg|t|lb)?",
        stable_token: str = "ST",
    ) -> None:
        self.pattern_str = pattern
        self.stable_token = stable_token.strip().upper()
        try:
            self._compiled = re.compile(pattern, re.IGNORECASE)
            self._compile_error = ""
        except re.error as exc:
            self._compiled = None
            self._compile_error = str(exc)

    def parse(self, raw_line: str) -> ParsedReading:
        if self._compiled is None:
            return invalid_reading(raw_line, self.name, f"Invalid regex: {self._compile_error}")

        cleaned = self.clean_frame(raw_line)
        if not cleaned:
            return invalid_reading(raw_line, self.name, "Empty line")

        match = self._compiled.search(cleaned)
        if not match:
            return invalid_reading(raw_line, self.name, f"Custom regex did not match: {cleaned!r}")

        groups = match.groupdict()
        weight_raw = groups.get("weight")
        if weight_raw is None:
            # Fall back to first positional capture group if user omitted ?P<weight>
            if match.groups():
                weight_raw = match.group(1)
            else:
                return invalid_reading(
                    raw_line,
                    self.name,
                    "Regex matched but no (?P<weight>...) capture group was found.",
                )

        weight_clean = weight_raw.replace(" ", "").replace(",", "")
        try:
            raw_val = float(weight_clean)
        except ValueError:
            return invalid_reading(raw_line, self.name, f"Captured weight is not numeric: {weight_raw!r}")

        unit = normalize_unit(groups.get("unit"))
        stable_raw = (groups.get("stable") or "").strip().upper()
        is_stable: bool | None = None
        if stable_raw:
            if self.stable_token and stable_raw == self.stable_token:
                is_stable = True
            elif stable_raw in ("ST", "S", "OK", "STABLE"):
                is_stable = True
            elif stable_raw in ("US", "U", "M", "MOTION", "UNSTABLE"):
                is_stable = False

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


def auto_detect_pattern(sample_line: str) -> PatternSuggestion:
    """Analyze a sample raw indicator string and build a matching named-group regex."""
    cleaned = BaseParser.clean_frame(sample_line)
    if not cleaned:
        raise ValueError("Sample line cannot be empty.")

    # Locate candidate numeric tokens; prefer the token adjacent to a unit or the largest/longest digit run
    unit_regex = re.compile(
        r"(?P<num>[+-]?\s*(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(?P<unit>kg|kgs|mt|tonnes|tonne|tons|ton|t|lbs|lb|g)\b",
        re.IGNORECASE,
    )
    unit_match = unit_regex.search(cleaned)

    stable_candidates = re.findall(r"\b(ST|US|STABLE|UNSTABLE|MOTION|OK)\b", cleaned, re.IGNORECASE)
    detected_stable_token = ""
    if stable_candidates:
        first_flag = stable_candidates[0].upper()
        detected_stable_token = "ST" if first_flag in ("ST", "US") else first_flag

    if unit_match:
        num_start, num_end = unit_match.span("num")
        unit_start, unit_end = unit_match.span("unit")
        prefix = cleaned[:num_start]
        between = cleaned[num_end:unit_start]
        suffix = cleaned[unit_end:]

        prefix_regex = _generalize_context(prefix, capture_stable=bool(stable_candidates))
        suffix_regex = _generalize_context(suffix, capture_stable=bool(stable_candidates) and "(?P<stable>" not in prefix_regex)
        has_decimal = "." in unit_match.group("num")
        num_pattern = r"(?P<weight>[+-]?\s*\d+(?:\.\d+)?)" if has_decimal else r"(?P<weight>[+-]?\s*\d+(?:\.\d+)?)"
        between_esc = r"\s*" if between.strip() == "" else re.escape(between)
        unit_pattern = r"(?P<unit>kg|kgs|t|mt|ton|tons|tonne|tonnes|lb|lbs|g)"

        regex = f"{prefix_regex}{num_pattern}{between_esc}{unit_pattern}{suffix_regex}"
        explanation = (
            f"Detected weight token {unit_match.group('num')!r} with unit {unit_match.group('unit')!r}"
            + (f" and stability token {stable_candidates[0]!r}." if stable_candidates else ".")
        )
    else:
        num_matches = list(re.finditer(r"[+-]?\d+(?:\.\d+)?", cleaned))
        if not num_matches:
            raise ValueError("Could not find a numeric weight value in the sample line.")
        # Pick the longest numeric run (typical indicator weight field like 012340 rather than header code 01)
        chosen = max(num_matches, key=lambda m: len(re.sub(r"\D", "", m.group(0))))
        prefix = cleaned[: chosen.start()]
        suffix = cleaned[chosen.end() :]
        prefix_regex = _generalize_context(prefix, capture_stable=bool(stable_candidates))
        suffix_regex = _generalize_context(suffix, capture_stable=bool(stable_candidates) and "(?P<stable>" not in prefix_regex)
        regex = f"{prefix_regex}(?P<weight>[+-]?\\d+(?:\\.\\d+)?){suffix_regex}"
        explanation = (
            f"Detected numeric weight token {chosen.group(0)!r} (assuming kg)"
            + (f" with stability token {stable_candidates[0]!r}." if stable_candidates else ".")
        )

    parser = CustomRegexParser(regex, stable_token=detected_stable_token or "ST")
    preview = parser.parse(sample_line)
    if not preview.valid:
        # Fallback to a simpler permissive regex anchored only around weight+unit
        fallback = r"(?P<weight>[+-]?\d+(?:\.\d+)?)\s*(?P<unit>kg|kgs|t|mt|ton|tons|lb|lbs)?"
        parser = CustomRegexParser(fallback)
        preview = parser.parse(sample_line)
        regex = fallback
        explanation = "Used general weight+unit regex fallback."

    return PatternSuggestion(
        regex=regex,
        stable_token=detected_stable_token or "ST",
        preview=preview,
        explanation=explanation,
    )


def _generalize_context(text: str, capture_stable: bool = False) -> str:
    """Convert static prefix/suffix around the weight into a flexible regex fragment."""
    if not text:
        return ""
    stripped = text.strip()
    if not stripped:
        return r"\s*"

    # If text contains a stability keyword, generalize that token as (?P<stable>...)
    if capture_stable:
        m = re.search(r"\b(ST|US|STABLE|UNSTABLE|MOTION|OK)\b", text, re.IGNORECASE)
        if m:
            before = re.escape(text[: m.start()])
            after = re.escape(text[m.end() :])
            before = re.sub(r"(?:\\\s)+", r"\\s*", before)
            after = re.sub(r"(?:\\\s)+", r"\\s*", after)
            token = m.group(1).upper()
            choices = "ST|US" if token in ("ST", "US") else "STABLE|UNSTABLE|MOTION|OK"
            return f"{before}(?P<stable>{choices}){after}"

    escaped = re.escape(text)
    escaped = re.sub(r"(?:\\\s)+", r"\\s*", escaped)
    return escaped
