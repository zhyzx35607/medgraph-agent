"""Load bundled specialty knowledge alongside the original catalog."""

import json
from functools import lru_cache
from pathlib import Path

DIRECTORY = Path(__file__).parent
SPECIALTIES = ("oph", "neu", "cv", "resp", "gi", "endo", "ed")


@lru_cache(maxsize=1)
def specialty_packs() -> tuple[dict, ...]:
    return tuple(
        json.loads((DIRECTORY / f"{code}.json").read_text(encoding="utf-8"))
        for code in SPECIALTIES
    )


def catalog_rows(path: Path, field: str, use_bundled: bool) -> list[dict]:
    rows = list(json.loads(path.read_text(encoding="utf-8"))[field])
    if use_bundled:
        rows.extend(row for pack in specialty_packs() for row in pack[field])
    return rows
