from vnote.timeline import IntervalSet, format_srt_time, format_timestamp


def test_interval_set_merge_and_gaps():
    iset = IntervalSet(eps=0.5)
    iset.add(0.0, 10.0)
    iset.add(10.2, 20.0)  # within eps -> merges
    iset.add(30.0, 40.0)
    assert iset.intervals == [(0.0, 20.0), (30.0, 40.0)]
    assert iset.contains(5.0)
    assert iset.contains(35.0)
    assert not iset.contains(25.0)
    assert iset.gaps() == [(20.0, 30.0)]
    assert iset.total_duration() == 30.0


def test_timestamp_formatting():
    assert format_timestamp(65) == "01:05"
    assert format_timestamp(3661) == "01:01:01"
    assert format_srt_time(12.345) == "00:00:12,345"
