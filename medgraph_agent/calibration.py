"""Temperature scaling and probability calibration metrics for offline evaluation."""

from __future__ import annotations

import math


def _validate(labels: list[int], probabilities: list[list[float]]) -> None:
    if len(labels) != len(probabilities) or not labels:
        raise ValueError("labels and probabilities must have equal non-zero lengths")
    width = len(probabilities[0])
    if width < 2 or any(len(row) != width for row in probabilities):
        raise ValueError("every probability row must have the same class count of at least two")
    if any(label < 0 or label >= width for label in labels):
        raise ValueError("label is outside the probability class range")
    if any(value < 0 or not math.isfinite(value) for row in probabilities for value in row):
        raise ValueError("probabilities must be finite and non-negative")
    if any(not math.isclose(sum(row), 1.0, rel_tol=1e-5, abs_tol=1e-5) for row in probabilities):
        raise ValueError("each probability row must sum to one")


def _scaled(row: list[float], temperature: float) -> list[float]:
    logits = [math.log(max(value, 1e-15)) for value in row]
    peak = max(logits)
    exp_values = [math.exp((value - peak) / temperature) for value in logits]
    total = sum(exp_values)
    return [value / total for value in exp_values]


def expected_calibration_error(labels: list[int], probabilities: list[list[float]], bins: int = 10) -> float:
    _validate(labels, probabilities)
    if bins < 1:
        raise ValueError("bins must be positive")
    buckets: list[list[tuple[float, bool]]] = [[] for _ in range(bins)]
    for label, row in zip(labels, probabilities):
        prediction = max(range(len(row)), key=row.__getitem__)
        confidence = row[prediction]
        index = min(int(confidence * bins), bins - 1)
        buckets[index].append((confidence, prediction == label))
    count = len(labels)
    return sum(
        len(bucket) / count
        * abs(sum(confidence for confidence, _ in bucket) / len(bucket)
              - sum(correct for _, correct in bucket) / len(bucket))
        for bucket in buckets if bucket
    )


def brier_score(labels: list[int], probabilities: list[list[float]]) -> float:
    _validate(labels, probabilities)
    return sum(
        sum((probability - float(index == label)) ** 2 for index, probability in enumerate(row))
        for label, row in zip(labels, probabilities)
    ) / len(labels)


def fit_temperature(labels: list[int], probabilities: list[list[float]]) -> float:
    """Fit a positive scalar by golden-section minimization of multiclass NLL."""
    _validate(labels, probabilities)

    def loss(temperature: float) -> float:
        return -sum(math.log(max(_scaled(row, temperature)[label], 1e-15))
                    for label, row in zip(labels, probabilities)) / len(labels)

    left, right = 0.05, 10.0
    ratio = (math.sqrt(5) - 1) / 2
    first = right - ratio * (right - left)
    second = left + ratio * (right - left)
    for _ in range(100):
        if loss(first) <= loss(second):
            right, second = second, first
            first = right - ratio * (right - left)
        else:
            left, first = first, second
            second = left + ratio * (right - left)
    return (left + right) / 2


def apply_temperature(probabilities: list[list[float]], temperature: float) -> list[list[float]]:
    if temperature <= 0 or not math.isfinite(temperature):
        raise ValueError("temperature must be a finite positive number")
    if not probabilities:
        raise ValueError("probabilities must not be empty")
    return [_scaled(row, temperature) for row in probabilities]
