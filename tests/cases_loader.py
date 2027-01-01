"""Load hand-written test cases from tests/cases/*.csv.

The CSV files are the specification: I write the inputs and expected answers
myself (by hand, from an official source, or worked out on paper), and the
AI only writes the code that has to match them.
"""

import csv
from pathlib import Path

CASES_DIR = Path(__file__).parent / "cases"


def load_cases(name: str) -> list[dict[str, str]]:
    """Rows of tests/cases/<name>.csv, one dict per case."""
    with (CASES_DIR / f"{name}.csv").open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def as_list(cell: str) -> list[str]:
    """Split a 'a|b|c' cell; an empty cell is an empty list."""
    return [part for part in cell.split("|") if part]


def as_floats(cell: str) -> list[float]:
    """Split a 'a|b|c' cell into floats; an empty cell is an empty list."""
    return [float(part) for part in cell.split("|") if part]


def case_ids(rows: list[dict[str, str]]) -> list[str]:
    """Use the 'case' column so a failure names the case."""
    return [row["case"] for row in rows]
