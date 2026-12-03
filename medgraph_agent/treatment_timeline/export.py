"""Render the same source-linked event rows in both export formats."""

from __future__ import annotations

import csv
import html
from collections.abc import Iterable
from dataclasses import astuple
from io import StringIO

from medgraph_agent.treatment_timeline.core import TreatmentEvent


def render_csv(events: Iterable[TreatmentEvent]) -> str:
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(("date", "treatment", "outcome", "source_quote", "source_reference"))
    writer.writerows(astuple(event) for event in events)
    return output.getvalue()


def render_markdown(events: Iterable[TreatmentEvent]) -> str:
    lines = [
        "| Date | Treatment | Outcome | Source quotation | Source reference |",
        "| --- | --- | --- | --- | --- |",
    ]
    for event in events:
        cells = [
            html.escape(value, quote=False).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")
            for value in astuple(event)
        ]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"
