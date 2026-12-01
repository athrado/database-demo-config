"""banking2 is an exact duplicate of banking (same seed data and view) in its own table.

    python test_duplicate_datasets.py

If this fails after you changed datasets/banking, copy the changed data.json / view.json to datasets/banking2.
"""
import json
from pathlib import Path

DATASETS = Path(__file__).resolve().parent / "datasets"


def test_the_seed_data_and_the_view_are_identical():
    for name in ("data.json", "view.json"):
        assert (DATASETS / "banking" / name).read_bytes() == (DATASETS / "banking2" / name).read_bytes(), name


def test_the_duplicate_has_its_own_table():
    first = json.loads((DATASETS / "banking" / "config.json").read_text(encoding="utf-8"))
    second = json.loads((DATASETS / "banking2" / "config.json").read_text(encoding="utf-8"))
    assert first["default_table"] == "demobanking" and second["default_table"] == "demobanking2"
    assert first["title"] != second["title"] and first["order"] != second["order"]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
