"""Export the deterministic engine example as a dashboard sample payload.

Run from the repository root:

    python -m frontend.backtesting.export_sample
"""

from __future__ import annotations

import json
from pathlib import Path

from examples.backtesting.run_sma_crossover import run_example


def main() -> None:
    result = run_example()
    output_path = Path(__file__).with_name("sample-result.js")
    payload = json.dumps(result.to_dict(), indent=2, sort_keys=True)
    output_path.write_text(
        "/* Generated from examples.backtesting.run_sma_crossover. Do not edit by hand. */\n"
        f"window.TRADEX_SAMPLE_RESULT = {payload};\n",
        encoding="utf-8",
    )
    print(f"Wrote {output_path}")


if __name__ == "__main__":
    main()
