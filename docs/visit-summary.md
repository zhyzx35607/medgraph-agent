# Source-linked visit summary

`medgraph visit-summary` builds an editable packet from dated JSON source records. Each record has an `id`, `kind` (`note`, `lab`, or `medication`), `date`, `source`, and `text`. The workspace folder can contain any number of these `.json` files. The builder includes records in the chosen date range, then uses `--select` to limit the packet to specific record IDs.

The packet has sections for reason for visit, timeline highlights, current medications, recent results, allergies, relevant history, and questions. Extracted facts retain their source filename and date. Edits are labeled as user-entered content and remain separate from sourced facts. Export Markdown for a text handout or HTML for print and save-as-PDF.

## Fixture walkthrough

The fictional Riley Example records in [`medgraph_agent/visit_summary/fixtures/riley/`](../medgraph_agent/visit_summary/fixtures/riley/) cover an emergency visit, a follow-up, an eye-pressure lab, an active medication, and one lab outside the selected period. Run the complete create, edit, and export check from the repository root:

```bash
python3 scripts/smoke-visit-summary.py
```

The walkthrough creates a temporary draft from the four records dated October 11–12, 2024, edits the reason-for-visit section, and checks that the final exports include source/date citations and the edited note. The September lab remains outside the packet’s date range.

The same flow can be run manually:

```bash
medgraph visit-summary create \
  --workspace medgraph_agent/visit_summary/fixtures/riley \
  --start-date 2024-10-10 --end-date 2024-10-13 \
  --select emergency-note-2024-10-11 \
  --select follow-up-note-2024-10-12 \
  --select eye-pressure-lab-2024-10-12 \
  --select timolol-active-2024-10-11 \
  --output ./riley-visit-summary.json

medgraph visit-summary edit ./riley-visit-summary.json \
  --section reason_for_visit \
  --text "Review persistent blurred vision and right-eye pressure."

medgraph visit-summary export ./riley-visit-summary.json \
  --format markdown --output ./riley-visit-summary.md
medgraph visit-summary export ./riley-visit-summary.json \
  --format html --output ./riley-visit-summary.html
```

The JSON records are intentionally small and human-readable. For example:

```json
{
  "id": "eye-pressure-lab-2024-10-12",
  "kind": "lab",
  "date": "2024-10-12",
  "source": "2024-10-12-eye-pressure-lab.json",
  "text": "Right intraocular pressure: 24 mmHg (reference 10–21)."
}
```
