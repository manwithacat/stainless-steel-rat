"""Legacy alias: research ``complete_peak_cover`` static cover (``information`` stays in research)."""
from ssr.crosscut import rule  # noqa: F401
from ssr.crosscut.interval_cover import minimum_interval_cover as minimum_cover  # noqa: F401
from ssr.crosscut.peak_cover import MAX_GAPS, MAX_OPS, MAX_WIDTH, collect, nearest_lifetimes, scan  # noqa: F401
