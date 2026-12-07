from __future__ import annotations


class IntervalSet:
    """Maintains sorted, merged half-open/closed float intervals [start, end]."""

    def __init__(self, intervals: list[tuple[float, float]] | None = None, eps: float = 0.5) -> None:
        self._eps = eps
        self._intervals: list[tuple[float, float]] = []
        if intervals:
            for start, end in intervals:
                self.add(start, end)

    @property
    def intervals(self) -> list[tuple[float, float]]:
        return list(self._intervals)

    def add(self, start: float, end: float) -> None:
        if end < start:
            start, end = end, start
        new_list: list[tuple[float, float]] = []
        inserted = False
        for s, e in self._intervals:
            if e + self._eps < start:
                new_list.append((s, e))
            elif end + self._eps < s:
                if not inserted:
                    new_list.append((start, end))
                    inserted = True
                new_list.append((s, e))
            else:
                start = min(start, s)
                end = max(end, e)
        if not inserted:
            new_list.append((start, end))
        self._intervals = new_list

    def contains(self, t: float) -> bool:
        for s, e in self._intervals:
            if s <= t <= e:
                return True
            if t < s:
                break
        return False

    def total_duration(self) -> float:
        return sum(max(0.0, e - s) for s, e in self._intervals)

    def gaps(self) -> list[tuple[float, float]]:
        """Return uncovered gaps between covered intervals."""
        result: list[tuple[float, float]] = []
        for i in range(len(self._intervals) - 1):
            a_end = self._intervals[i][1]
            b_start = self._intervals[i + 1][0]
            if b_start > a_end:
                result.append((a_end, b_start))
        return result


def format_timestamp(seconds: float) -> str:
    """Format seconds as HH:MM:SS (or MM:SS if under 1 hour)."""
    total = max(0, int(round(seconds)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def format_timestamp_hms(seconds: float) -> str:
    """Always format seconds as HH-MM-SS for filenames."""
    total = max(0, int(round(seconds)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}-{m:02d}-{s:02d}"


def format_srt_time(seconds: float) -> str:
    """Format seconds as HH:MM:SS,mmm for SRT subtitles."""
    ms_total = max(0, int(round(seconds * 1000)))
    h, rem = divmod(ms_total, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
