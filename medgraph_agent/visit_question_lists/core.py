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

    def create(
        self,
        patient_id: str,
        visit_date: date | None,
        topic: str,
        follow_up_question_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            lists = self._read()
            candidates = self._follow_up_candidates(
                lists,
                patient_id,
                visit_date.isoformat() if visit_date else None,
            )
            selected_ids = follow_up_question_ids or []
            if len(selected_ids) != len(set(selected_ids)):
                raise ValueError("带入的问题不能重复")
            candidates_by_id = {item["question_id"]: item for item in candidates}
            if any(question_id not in candidates_by_id for question_id in selected_ids):
                raise ValueError("所选问题已解决或已不在可带入的复诊问题中")
            item = {
                "id": uuid.uuid4().hex,
                "patient_id": patient_id,
                "visit_date": visit_date.isoformat() if visit_date else "",
                "topic": topic.strip(),
                "created_at": datetime.now(timezone.utc).isoformat(),
                "questions": [],
            }
            for order, question_id in enumerate(selected_ids):
                candidate = candidates_by_id[question_id]
                source_question = candidate["question"]
                item["questions"].append(
                    {
                        "id": uuid.uuid4().hex,
                        "text": source_question["text"],
                        "topic": source_question.get("topic") or self._topic(None, topic),
                        "answer": "",
                        "important": bool(source_question.get("important", False)),
                        "communicated": False,
                        "carried": False,
                        "resolved": False,
                        "source": None,
                        "lineage_id": source_question.get("lineage_id") or question_id,
                        "follow_up": {
                            "visit_date": candidate["visit_date"],
                            "answer": candidate["answer"],
                            "answer_date": candidate["answer_date"],
                        },
                        "order": order,
                    }
                )
            lists.append(item)
            self._write(lists)
            return item

    def follow_up_candidates(
        self, patient_id: str, before_date: date | str | None = None
    ) -> list[dict[str, Any]]:
        with self._lock:
            lists = self._read()
            visit_date = before_date.isoformat() if isinstance(before_date, date) else before_date
            return [
                {
                    key: value
                    for key, value in candidate.items()
                    if key not in {"question", "sort_key"}
                }
                for candidate in self._follow_up_candidates(lists, patient_id, visit_date)
            ]

    def add_question(
        self,
        patient_id: str,
        list_id: str,
        text: str,
        source: dict[str, str] | None = None,
        topic: str | None = None,
    ) -> dict[str, Any] | None:
        text = text.strip()
        if not text:
            raise ValueError("问题内容不能为空")
        with self._lock:
            lists = self._read()
            item = self._find(lists, patient_id, list_id)
            if item is None:
                return None
            question_topic = self._topic(topic, item.get("topic"))
            question = {
                "id": uuid.uuid4().hex,
                "text": text,
                "topic": question_topic,
                "answer": "",
                "important": False,
                "communicated": False,
                "carried": False,
                "resolved": False,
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
            allowed = {"text", "topic", "answer", "important", "communicated", "carried", "resolved"}
            if set(changes) - allowed:
                raise ValueError("只能更新问题、主题、本人记录的答复和状态")
            if "text" in changes:
                text = changes["text"]
                if not isinstance(text, str) or not text.strip():
                    raise ValueError("问题内容不能为空")
                changes["text"] = text.strip()
            if "topic" in changes:
                changes["topic"] = self._topic(changes["topic"], item.get("topic"))
            if "answer" in changes and not isinstance(changes["answer"], str):
                raise ValueError("本人记录的答复必须是文字")
            if "answer" in changes:
                changes["answer"] = changes["answer"].strip()
                if changes["answer"]:
                    question["answer_date"] = (
                        item.get("visit_date") or str(item.get("created_at") or "")[:10]
                    )
                else:
                    question.pop("answer_date", None)
            if any(
                key in changes and not isinstance(changes[key], bool)
                for key in ("important", "communicated", "carried", "resolved")
            ):
                raise ValueError("标记状态必须为布尔值")
            question.update(changes)
            self._write(lists)
            return item

    def delete_question(
        self, patient_id: str, list_id: str, question_id: str
    ) -> dict[str, Any] | None:
        with self._lock:
            lists = self._read()
            item = self._find(lists, patient_id, list_id)
            if item is None:
                return None
            original_count = len(item["questions"])
            item["questions"] = [
                question for question in item["questions"]
                if question["id"] != question_id
            ]
            if len(item["questions"]) == original_count:
                return None
            for order, question in enumerate(item["questions"]):
                question["order"] = order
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
        # Older lists stored a single topic on the whole list. Keep them usable
        # and let the next edit persist the new per-question field.
        for item in content:
            for question in item.get("questions", []):
                question.setdefault("topic", self._topic(None, item.get("topic")))
                question.setdefault("answer", "")
                question.setdefault("important", False)
                question.setdefault("communicated", False)
                question.setdefault("carried", False)
                question.setdefault("resolved", False)
        return content

    @staticmethod
    def _follow_up_candidates(
        lists: list[dict[str, Any]], patient_id: str, before_date: str | None
    ) -> list[dict[str, Any]]:
        latest_by_lineage: dict[str, dict[str, Any]] = {}
        for question_list in lists:
            if question_list.get("patient_id") != patient_id:
                continue
            visit_date = str(question_list.get("visit_date") or "")
            created_at = str(question_list.get("created_at") or "")
            effective_date = visit_date or created_at[:10]
            if before_date and (not effective_date or effective_date >= before_date):
                continue
            for question in question_list.get("questions", []):
                question_id = str(question.get("id") or "")
                if not question_id:
                    continue
                lineage_id = str(question.get("lineage_id") or question_id)
                answer = str(question.get("answer") or "").strip()
                answer_date = ""
                if not answer:
                    prior_follow_up = question.get("follow_up") or {}
                    answer = str(prior_follow_up.get("answer") or "")
                    if answer:
                        answer_date = str(
                            prior_follow_up.get("answer_date")
                            or prior_follow_up.get("visit_date")
                            or ""
                        )
                else:
                    answer_date = str(
                        question.get("answer_date") or visit_date or created_at[:10]
                    )
                candidate = {
                    "question_id": question_id,
                    "source_list_id": question_list.get("id", ""),
                    "visit_date": visit_date,
                    "text": question.get("text", ""),
                    "topic": question.get("topic") or question_list.get("topic") or "未分类",
                    "answer": answer,
                    "answer_date": answer_date,
                    "question": question,
                    "sort_key": (
                        effective_date,
                        created_at,
                        int(question.get("order") or 0),
                    ),
                }
                previous = latest_by_lineage.get(lineage_id)
                if previous is None or candidate["sort_key"] > previous["sort_key"]:
                    latest_by_lineage[lineage_id] = candidate
        candidates = [
            item for item in latest_by_lineage.values()
            if not item["question"].get("resolved", False)
        ]
        candidates.sort(key=lambda item: (item["sort_key"], item["question_id"]))
        return candidates

    @staticmethod
    def _topic(value: Any, fallback: Any = None) -> str:
        if value is not None and not isinstance(value, str):
            raise ValueError("主题必须是文字")
        topic = (value or "").strip() or (str(fallback or "").strip()) or "未分类"
        if len(topic) > 200:
            raise ValueError("主题不能超过 200 个字符")
        return topic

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
