"""Measure Streamlit server-side page runs with the locally installed data.

Run from the repository root: python scripts/benchmark_pages.py --rounds 2
Browser drawing and network latency are not included.
"""
import argparse
import json
import logging
from pathlib import Path
import sys
from time import perf_counter
import warnings

from streamlit.testing.v1 import AppTest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
PAGES = (
    "pages/1_overview.py", "pages/2_time.py", "pages/3_map.py",
    "pages/4_participants.py", "pages/5_methods.py", "app.py",
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=2)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be at least 1")
    warnings.filterwarnings("ignore", category=DeprecationWarning)
    warnings.filterwarnings("ignore", category=FutureWarning)
    logging.getLogger("streamlit").setLevel(logging.ERROR)

    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120)
    start = perf_counter()
    app.run()
    if app.exception:
        raise RuntimeError(str(app.exception))
    print(json.dumps({"page": "app.py", "cold_start_seconds": round(perf_counter() - start, 3)}), flush=True)
    for round_number in range(1, args.rounds + 1):
        for page in PAGES:
            start = perf_counter()
            app.switch_page(page).run()
            elapsed = perf_counter() - start
            if app.exception:
                raise RuntimeError(str(app.exception))
            print(json.dumps({
                "round": round_number, "page": page, "seconds": round(elapsed, 3),
            }), flush=True)


if __name__ == "__main__":
    main()
