"""Lightweight deterministic rule-based task classifier."""

from collections.abc import Sequence
from dataclasses import dataclass
import math
import re
from typing import Any, Literal

TaskCategory = Literal["general", "coding", "reasoning", "summarization"]

VALID_TASK_CATEGORIES: frozenset[str] = frozenset(
    {"general", "coding", "reasoning", "summarization"}
)

_CODING_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("code_fence", re.compile(r"```")),
    ("function_keyword", re.compile(r"\b(def|class|function|const|let|async\s+def|import)\b", re.I)),
    ("code_terms", re.compile(r"\b(python|typescript|javascript|sql|docker|regex|api|refactor|debug|stack\s*trace|traceback|compile|algorithm|unit\s+test)\b", re.I)),
)

_SUMMARIZATION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("summarize_verb", re.compile(r"\b(summarize|summarise|summary|tl;?dr|recap|condense|abstract)\b", re.I)),
    ("key_points", re.compile(r"\b(key\s+points|bullet\s+points|takeaways|highlights|executive\s+summary)\b", re.I)),
)

_REASONING_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("reasoning_terms", re.compile(r"\b(step\s+by\s+step|reason|analyze|analyse|compare|trade-?offs?|evaluate|prove|deduce|explain\s+why|logic)\b", re.I)),
    ("pros_cons", re.compile(r"\b(pros\s+and\s+cons|advantages\s+and\s+disadvantages)\b", re.I)),
)


@dataclass(frozen=True)
class TaskClassification:
    """Output of deterministic rule-based request classification."""

    category: TaskCategory
    source: Literal["explicit_hint", "rule_heuristic", "default_fallback"]
    matched_signals: list[str]
    estimated_input_tokens: int


class TaskClassifier:
    """Deterministic rule-based classifier (does not claim semantic accuracy)."""

    def classify(
        self,
        messages: Sequence[Any],
        *,
        metadata: dict[str, Any] | None = None,
    ) -> TaskClassification:
        """Classify a chat request using optional explicit hints or keyword rules."""
        total_chars = 0
        text_parts: list[str] = []
        for msg in messages:
            content = getattr(msg, "content", None)
            if content is None and isinstance(msg, dict):
                content = msg.get("content", "")
            if isinstance(content, str):
                total_chars += len(content)
                text_parts.append(content)

        # Conservative character-to-token heuristic (~4 chars/token)
        estimated_input_tokens = max(1, math.ceil(total_chars / 4)) if total_chars > 0 else 1

        if metadata:
            for key in ("task_type", "task", "task_category"):
                hint = metadata.get(key)
                if isinstance(hint, str):
                    normalized_hint = hint.strip().lower()
                    if normalized_hint in VALID_TASK_CATEGORIES:
                        return TaskClassification(
                            category=normalized_hint,  # type: ignore[arg-type]
                            source="explicit_hint",
                            matched_signals=[f"metadata.{key}={normalized_hint}"],
                            estimated_input_tokens=estimated_input_tokens,
                        )

        combined_text = "\n".join(text_parts)
        scores: dict[TaskCategory, int] = {
            "coding": 0,
            "summarization": 0,
            "reasoning": 0,
            "general": 0,
        }
        signals: dict[TaskCategory, list[str]] = {
            "coding": [],
            "summarization": [],
            "reasoning": [],
            "general": [],
        }

        for label, pattern in _CODING_PATTERNS:
            if pattern.search(combined_text):
                scores["coding"] += 1
                signals["coding"].append(f"coding:{label}")

        for label, pattern in _SUMMARIZATION_PATTERNS:
            if pattern.search(combined_text):
                scores["summarization"] += 1
                signals["summarization"].append(f"summarization:{label}")

        for label, pattern in _REASONING_PATTERNS:
            if pattern.search(combined_text):
                scores["reasoning"] += 1
                signals["reasoning"].append(f"reasoning:{label}")

        ranked = sorted(
            ("coding", "summarization", "reasoning"),
            key=lambda cat: scores[cat],  # type: ignore[index]
            reverse=True,
        )
        best_cat: TaskCategory = ranked[0]  # type: ignore[assignment]
        second_cat: TaskCategory = ranked[1]  # type: ignore[assignment]

        # If no rule matched or top two categories are tied, use deterministic general fallback
        if scores[best_cat] == 0 or scores[best_cat] == scores[second_cat]:
            return TaskClassification(
                category="general",
                source="default_fallback",
                matched_signals=[],
                estimated_input_tokens=estimated_input_tokens,
            )

        return TaskClassification(
            category=best_cat,
            source="rule_heuristic",
            matched_signals=signals[best_cat],
            estimated_input_tokens=estimated_input_tokens,
        )
