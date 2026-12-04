"""Persistent, patient-reported family health history."""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import asdict, dataclass, replace
from pathlib import Path

FAMILY_SIDES = ("maternal", "paternal", "unknown")
_UNSET = object()


def default_store_path() -> Path:
    """Return the shared per-user history path, with an environment override for workspaces."""
    configured = os.environ.get("MEDGRAPH_FAMILY_HISTORY_PATH")
    return Path(configured).expanduser() if configured else Path.home() / ".medgraph" / "family-history.json"


@dataclass(frozen=True)
class Relative:
    id: str
    relationship: str
    side: str


@dataclass(frozen=True)
class Condition:
    id: str
    relative_id: str
    condition: str
    age_at_diagnosis: int | None = None
    source_note: str | None = None


class FamilyHistoryStore:
    """Read and update a small JSON record for one patient workspace."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._relatives: list[Relative] = []
        self._conditions: list[Condition] = []
        self.load()

    def load(self) -> FamilyHistoryStore:
        if not self.path.exists():
            self._relatives = []
            self._conditions = []
            return self

        data = json.loads(self.path.read_text(encoding="utf-8"))
        self._relatives = [Relative(**row) for row in data["relatives"]]
        self._conditions = [Condition(**row) for row in data["conditions"]]
        return self

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "version": 1,
            "relatives": [asdict(relative) for relative in self._relatives],
            "conditions": [asdict(condition) for condition in self._conditions],
        }
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def add_relative(self, relationship: str, side: str = "unknown") -> Relative:
        relative = Relative(_new_id(), _required_text(relationship, "relationship"), _side(side))
        self._relatives.append(relative)
        self.save()
        return relative

    def edit_relative(
        self, relative_id: str, relationship: str | None = None, side: str | None = None
    ) -> Relative:
        current = self._relative(relative_id)
        updated = replace(
            current,
            relationship=current.relationship if relationship is None else _required_text(relationship, "relationship"),
            side=current.side if side is None else _side(side),
        )
        self._relatives[self._relatives.index(current)] = updated
        self.save()
        return updated

    def delete_relative(self, relative_id: str) -> None:
        relative = self._relative(relative_id)
        self._relatives.remove(relative)
        self._conditions = [condition for condition in self._conditions if condition.relative_id != relative_id]
        self.save()

    def add_condition(
        self,
        relative_id: str,
        condition: str,
        age_at_diagnosis: int | None = None,
        source_note: str | None = None,
    ) -> Condition:
        self._relative(relative_id)
        entry = Condition(
            _new_id(),
            relative_id,
            _required_text(condition, "condition"),
            _age(age_at_diagnosis),
            _optional_text(source_note),
        )
        self._conditions.append(entry)
        self.save()
        return entry

    def edit_condition(
        self,
        condition_id: str,
        condition: str | None = None,
        age_at_diagnosis: int | None | object = _UNSET,
        source_note: str | None | object = _UNSET,
    ) -> Condition:
        current = self._condition(condition_id)
        updated = replace(
            current,
            condition=current.condition if condition is None else _required_text(condition, "condition"),
            age_at_diagnosis=(
                current.age_at_diagnosis if age_at_diagnosis is _UNSET else _age(age_at_diagnosis)
            ),
            source_note=(current.source_note if source_note is _UNSET else _optional_text(source_note)),
        )
        self._conditions[self._conditions.index(current)] = updated
        self.save()
        return updated

    def delete_condition(self, condition_id: str) -> None:
        self._conditions.remove(self._condition(condition_id))
        self.save()

    def relatives(self, side: str | None = None) -> list[Relative]:
        if side is None:
            return list(self._relatives)
        selected_side = _side(side)
        return [relative for relative in self._relatives if relative.side == selected_side]

    def conditions_for_relative(self, relative_id: str) -> list[Condition]:
        self._relative(relative_id)
        return [condition for condition in self._conditions if condition.relative_id == relative_id]

    def grouped(self, side: str | None = None) -> dict[str, list[tuple[Relative, list[Condition]]]]:
        groups: dict[str, list[tuple[Relative, list[Condition]]]] = {}
        for relative in self.relatives(side):
            groups.setdefault(relative.relationship, []).append(
                (relative, self.conditions_for_relative(relative.id))
            )
        return {relationship: groups[relationship] for relationship in sorted(groups, key=str.casefold)}

    def _relative(self, relative_id: str) -> Relative:
        try:
            return next(relative for relative in self._relatives if relative.id == relative_id)
        except StopIteration as error:
            raise KeyError(f"Unknown relative: {relative_id}") from error

    def _condition(self, condition_id: str) -> Condition:
        try:
            return next(condition for condition in self._conditions if condition.id == condition_id)
        except StopIteration as error:
            raise KeyError(f"Unknown condition: {condition_id}") from error


def _new_id() -> str:
    return uuid.uuid4().hex


def _required_text(value: str, label: str) -> str:
    text = value.strip()
    if not text:
        raise ValueError(f"{label} cannot be empty")
    return text


def _optional_text(value: str | None | object) -> str | None:
    if value is None or value is _UNSET:
        return None
    text = str(value).strip()
    return text or None


def _side(value: str) -> str:
    side = value.strip().lower()
    if side not in FAMILY_SIDES:
        raise ValueError(f"side must be one of {', '.join(FAMILY_SIDES)}")
    return side


def _age(value: int | None | object) -> int | None:
    if value is None or value is _UNSET:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError("age at diagnosis must be a non-negative whole number or unknown")
    return value
