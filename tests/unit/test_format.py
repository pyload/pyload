from pyload.core.utils import format


def test_wait_time_includes_all_elapsed_days():
    assert format.time(31 * 86400) == "31 days"
    assert format.time(365 * 86400 + 3661) == "365 days, 1 hour, 1 minute, 1 second"
    assert format.time(-86402) == "1 day, 2 seconds"
    assert format.time(31 * 86400, literally=False) == "744:00:00"
