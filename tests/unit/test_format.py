from pyload.core.utils import format


def test_time_literal_includes_all_elapsed_days():
    assert format.time(31 * 86400) == "31 days"
    assert format.time(365 * 86400 + 3661) == "365 days, 1 hour, 1 minute, 1 second"


def test_time_literal_pluralization_and_zero_parts():
    assert format.time(1) == "1 second"
    assert format.time(2 * 3600 + 5) == "2 hours, 5 seconds"
    assert format.time(0) == ""


def test_time_literal_uses_absolute_value_for_negative_input():
    assert format.time(-86402) == "1 day, 2 seconds"


def test_time_clock_format_includes_days_only_when_present():
    assert format.time(31 * 86400, literally=False) == "31:00:00:00"
    assert format.time(86400 + 3661, literally=False) == "1:01:01:01"
    assert format.time(3661, literally=False) == "01:01:01"
    assert format.time(0, literally=False) == "00:00:00"


def test_time_clock_format_clamps_negative_input_to_zero():
    assert format.time(-1, literally=False) == "00:00:00"
    assert format.time(-86402, literally=False) == "00:00:00"
