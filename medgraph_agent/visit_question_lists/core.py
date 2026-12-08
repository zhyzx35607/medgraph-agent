"""本地持久化的就诊提问单。"""

from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any


class VisitQuestionListStore:
    """按患者隔离保存提问单，并以原子替换写入 JSON。"""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.RLock()

    def list_for_patient(self, patient_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return [
                item for item in self._read()
                if item["patient_id"] == patient_id
            ]

    def get(self, patient_id: str, list_id: str) -> dict[str, Any] | None:
        with self._lock:
            return next(
                (
                    item for item in self._read()
                    if item["patient_id"] == patient_id and item["id"] == list_id
                ),
                None,
            )

    def create(self, patient_id: str, visit_date: date | None, topic: str) -> dict[str, Any]:
        with self._lock:
            lists = self._read()
            item = {
                "id": uuid.uuid4().hex,
                "patient_id": patient_id,
                "visit_date": visit_date.isoformat() if visit_date else "",
                "topic": topic.strip(),
                "created_at": datetime.now(timezone.utc).isoformat(),
                "questions": [],
            }
            lists.append(item)
            self._write(lists)
            return item

    def add_question(
        self,
        patient_id: str,
        list_id: str,
        text: str,
        source: dict[str, str] | None = None,
    ) -> dict[str, Any] | None:
        text = text.strip()
        if not text:
            raise ValueError("问题内容不能为空")
        with self._lock:
            lists = self._read()
            item = self._find(lists, patient_id, list_id)
            if item is None:
                return None
            question = {
                "id": uuid.uuid4().hex,
                "text": text,
                "answer": "",
                "important": False,
                "communicated": False,
                "source": source,
                "order": len(item["questions"]),
            }
            item["questions"].append(question)
            self._write(lists)
            return item

    def update_question(
        self,
        patient_id: str,
        list_id: str,
        question_id: str,
        changes: dict[str, Any],
    ) -> dict[str, Any] | None:
        with self._lock:
            lists = self._read()
            item = self._find(lists, patient_id, list_id)
            if item is None:
                return None
            question = next(
                (entry for entry in item["questions"] if entry["id"] == question_id), None
            )
            if question is None:
                return None
            allowed = {"answer", "important", "communicated"}
            if set(changes) - allowed:
                raise ValueError("只能更新答复、重要标记和沟通状态")
            if "answer" in changes and not isinstance(changes["answer"], str):
                raise ValueError("本人记录的答复必须是文字")
            if any(
                key in changes and not isinstance(changes[key], bool)
                for key in ("important", "communicated")
            ):
                raise ValueError("标记状态必须为布尔值")
            question.update(changes)
            self._write(lists)
            return item

    def reorder(self, patient_id: str, list_id: str, question_ids: list[str]) -> dict[str, Any] | None:
        with self._lock:
            lists = self._read()
            item = self._find(lists, patient_id, list_id)
            if item is None:
                return None
            by_id = {question["id"]: question for question in item["questions"]}
            if len(question_ids) != len(by_id) or set(question_ids) != set(by_id):
                raise ValueError("问题顺序必须包含提问单中的全部问题")
            item["questions"] = [by_id[question_id] for question_id in question_ids]
            for order, question in enumerate(item["questions"]):
                question["order"] = order
            self._write(lists)
            return item

    def _read(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        os.chmod(self.path, 0o600)
        content = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(content, list):
            raise TypeError(f"{self.path}: 提问单数据必须是数组")
        return content

    def _write(self, lists: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary_path = self.path.with_suffix(self.path.suffix + ".tmp")
        file_descriptor = os.open(temporary_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as storage_file:
            json.dump(lists, storage_file, ensure_ascii=False, indent=2)
        os.replace(temporary_path, self.path)
        os.chmod(self.path, 0o600)

    @staticmethod
    def _find(
        lists: list[dict[str, Any]], patient_id: str, list_id: str
    ) -> dict[str, Any] | None:
        return next(
            (
                item for item in lists
                if item["patient_id"] == patient_id and item["id"] == list_id
            ),
            None,
        )
