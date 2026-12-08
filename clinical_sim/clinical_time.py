"""MIMIC de-identified calendar coordinates shared by extraction and publication.

This convention applies only to the unzoned clocks supplied by MIMIC. Native
FHIR timestamps from other sources retain their own precision and offsets.
"""
from datetime import datetime
import math
import re

CALENDAR_POLICY = (
    'MIMIC dates are de-identified. +00:00 is a fixed research coordinate for '
    'the supplied wall clock. The source timezone is unknown. Compare times '
    'within a patient only. Storage or documentation is a proxy for availability. '
    'Later edits may be present. Arrival is a proxy for ED triage, and ED chart '
    'times alone do not establish availability.'
)
CLOCK_BASIS = 'deidentified-wall-clock'

# Require seconds, including explicit midnight. Casting DATE directly to
# TIMESTAMP would invent midnight. Reject offsets, bad clocks and precision
# beyond DuckDB microseconds, rather than truncating or silently converting.
_PATTERN = (r'[0-9]{4}-(0[1-9]|1[0-2])-([0-2][0-9]|3[01])[ T]'
            r'([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]([.][0-9]{1,6})?')


def sql_clock(column):
    """SQL expression for an internal, trusted column name only."""
    text = f'trim({column}::VARCHAR)'
    return (f"CASE WHEN regexp_full_match({text}, '{_PATTERN}') "
            f"AND left({text},4)<>'0000' THEN try_cast({text} AS TIMESTAMP) END")


def parse(value):
    if not isinstance(value, str) or not re.fullmatch(_PATTERN, value):
        raise ValueError('Expected an unzoned MIMIC timestamp with explicit seconds')
    return datetime.fromisoformat(value)


def coordinate(value):
    """Serialize the supplied digits without converting local clock time."""
    parse(value)
    return value.replace(' ', 'T') + '+00:00'


def check_offset(admission, value, hours):
    """Reject source-clock drift even if a rounded hour passes the cutoff."""
    delta = (parse(value) - admission).total_seconds()
    if not math.isclose(delta, hours * 3600, rel_tol=0, abs_tol=1e-9):
        raise ValueError('Calendar and relative time disagree')
