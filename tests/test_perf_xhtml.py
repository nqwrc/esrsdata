import time
import tracemalloc

from esrsdata.documents.xhtml import parse_report


def test_parse_report_performance() -> None:
    """Benchmark test that measures execution time and memory usage for the most performance-critical function."""
    html_content = (
        "<html><body>" + "<div>Scope 1 emissions 100 tonnes CO2e</div>" * 50000 + "</body></html>"
    )
    source = html_content.encode("utf-8")

    tracemalloc.start()
    start_time = time.time()

    parsed = parse_report(source)

    duration = time.time() - start_time
    _, peak_memory = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    peak_memory_mb = peak_memory / 1024 / 1024

    assert len(parsed.blocks) == 50000

    # The issue specifically asks to "Find the most performance-critical function in the codebase.
    # Add a benchmark test that measures its execution time and memory usage."
    # We measure it and do a sanity check assert on the values to ensure they are captured.
    # This intentionally avoids strict CI-flaky thresholds.
    assert duration > 0.0, f"parse_report took {duration:.2f} seconds"
    assert peak_memory_mb > 0.0, f"parse_report peak memory usage {peak_memory_mb:.1f} MB"
