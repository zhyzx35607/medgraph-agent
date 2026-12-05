"""Command-line interface for MedGraph-Agent (`medgraph demo` & `medgraph serve`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import uvicorn

from medgraph_agent.benchmark import evaluate, evaluate_live, render_offline_markdown
from medgraph_agent.family_history import (
    FAMILY_SIDES,
    FamilyHistoryStore,
    default_store_path,
)
from medgraph_agent.family_history import (
    render_html as render_family_history_html,
)
from medgraph_agent.family_history import (
    render_markdown as render_family_history_markdown,
)
from medgraph_agent.fhir_bulk import (
    FHIRIngestionLimits,
    ingest_ndjson,
    load_resource_store,
    lock_resource_store,
    save_resource_store,
)
from medgraph_agent.guideline_compare import compare_guidelines, to_csv, to_markdown
from medgraph_agent.kg_validator import validate_knowledge_with_counts
from medgraph_agent.pipeline import MedGraphPipeline
from medgraph_agent.schemas import ConsultationRequest, PatientProfile
from medgraph_agent.treatment_timeline import extract_timeline, render_csv, render_markdown
from medgraph_agent.visit_questions import (
    add_user_question,
    create_draft,
    edit_question,
    load_draft,
    save_draft,
)
from medgraph_agent.visit_questions import render_html as render_visit_questions_html
from medgraph_agent.visit_questions import render_markdown as render_visit_questions_markdown
from medgraph_agent.visit_summary import (
    assemble_visit_summary,
    discover_records,
)
from medgraph_agent.visit_summary import (
    render_html as render_visit_summary_html,
)
from medgraph_agent.visit_summary import (
    render_markdown as render_visit_summary_markdown,
)

_FAMILY_UNSET = object()


def _family_age(value: str) -> int | None:
    if value.casefold() == "unknown":
        return None
    try:
        age = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("age must be a non-negative whole number or 'unknown'") from exc
    if age < 0:
        raise argparse.ArgumentTypeError("age must be a non-negative whole number or 'unknown'")
    return age


def _print_family_history(store: FamilyHistoryStore, side: str = "all") -> None:
    selected_side = None if side == "all" else side
    grouped = store.grouped(selected_side)
    print("Family Health History")
    print("Patient-reported information for discussion with the care team.")
    if side != "all":
        print(f"Family side filter: {side}")
    if not grouped:
        print("No relatives recorded.")
        return
    for relationship, relatives in grouped.items():
        print(f"\n{relationship}")
        for relative, conditions in relatives:
            print(f"  Relative: {relative.relationship} ({relative.side})")
            if not conditions:
                print("    No conditions recorded")
            for condition in conditions:
                age = "Unknown" if condition.age_at_diagnosis is None else str(condition.age_at_diagnosis)
                print(f"    Reported condition: {condition.condition}")
                print(f"      Approximate age at diagnosis: {age}")
                if condition.source_note:
                    print(f"      Source note: {condition.source_note}")


def _print_pretty_summary(case_title: str, resp_dict: dict) -> None:
    print("=" * 72)
    print(f"MedGraph-Agent v0.1.0 | {case_title}")
    print(f"Engine: {resp_dict['engine_mode']} | Total: {resp_dict['stage_timings_ms'].get('total_ms', 0)} ms")
    print("-" * 72)

    s1 = resp_dict["stage1_extraction"]
    pres = [f"+{p['name_zh']}({p['id']})" for p in s1["present_phenotypes"]]
    excl = [f"-{p['name_zh']}({p['id']})" for p in s1["excluded_phenotypes"]]
    print(f"[Stage 1] 侧别={s1['dominant_laterality']} | 起病={s1['dominant_onset']}")
    print("  阳性表型:", ", ".join(pres) or "无")
    print("  阴性排除:", ", ".join(excl) or "无")

    s2 = resp_dict["stage2_reasoning"]
    if s2["red_flag_alerts"]:
        for rf in s2["red_flag_alerts"]:
            print(f"  [RED FLAG · {rf['severity'].upper()}] {rf['disease_name']}: {rf['reason']}")

    print("[Stage 2] 候选疾病图谱排序:")
    for cand in s2["candidates"][:4]:
        print(
            f"  #{cand['rank']} {cand['name_zh']} ({cand['icd10']}) "
            f"Post={cand['posterior_probability']*100:.1f}% | "
            f"Score={cand['total_score']:.2f} "
            f"(+{cand['positive_score']:.2f}, cov=+{cand['coverage_bonus']:.2f}, pen=-{cand['exclusion_penalty']:.2f})"
        )

    s3 = resp_dict["stage3_questions"]
    print(f"[Stage 3] 竞争熵 H={s3['prior_entropy_bits']:.3f} bits | 靶向追问:")
    for q in s3["questions"]:
        print(f"  - [{q['phenotype_id']}] {q['question_text']} (IG={q['information_gain_bits']:.4f} bits)")

    s4 = resp_dict["stage4_evidence"]
    print("[Stage 4] 循证指南卡:")
    for ev in s4["evidence_cards"][:2]:
        print(f"  - [{ev['evidence_level']} | {ev['guideline_id']}] {ev['title']} (score={ev['total_score']:.2f})")

    s5 = resp_dict["stage5_emr_guard"]
    print(f"[Stage 5] 病历质控: passed={s5['passed']} | score={s5['quality_score']}/100")
    for issue in s5["issues"]:
        print(f"  * [{issue['severity'].upper()}] {issue['rule_id']} {issue['title']}")
    print("=" * 72)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (OSError, ValueError):
            pass
    parser = argparse.ArgumentParser(
        prog="medgraph",
        description="MedGraph-Agent: Explainable Phenotype KG & Information-Gain Consultation CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    serve_p = sub.add_parser("serve", help="Start FastAPI server and Web Reasoning Workbench")
    serve_p.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    serve_p.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000)")
    serve_p.add_argument("--reload", action="store_true", help="Enable uvicorn auto-reload")

    demo_p = sub.add_parser("demo", help="Run built-in deterministic clinical reasoning demo")
    demo_p.add_argument(
        "--case",
        default="acute_glaucoma",
        help="Demo case_id (acute_glaucoma, crao_stroke, anterior_uveitis, ambiguous_red_eye, qc_conflict_demo)",
    )
    demo_p.add_argument("--json", action="store_true", help="Output raw JSON response")

    sub.add_parser("validate-kg", help="Validate bundled knowledge graph consistency")
    benchmark_p = sub.add_parser("benchmark", help="Run deterministic synthetic benchmark")
    benchmark_p.add_argument("--suite", choices=["clinical_300"], default="clinical_300")
    benchmark_p.add_argument("--live-llm", action="store_true")
    benchmark_p.add_argument("--output", help="Write the JSON report")
    benchmark_p.add_argument("--markdown", type=Path, help="Write the offline Markdown report")

    fhir_p = sub.add_parser("ingest-fhir", help="Ingest a bounded FHIR bulk-export NDJSON file")
    fhir_p.add_argument("input", type=Path, help="FHIR NDJSON export")
    fhir_p.add_argument("--store", type=Path, help="Read and atomically update a normalized JSON resource store")
    fhir_p.add_argument("--max-records", type=int, default=10_000)
    fhir_p.add_argument("--max-bytes", type=int, default=64 * 1024 * 1024)
    fhir_p.add_argument("--max-record-bytes", type=int, default=1024 * 1024)

    timeline_p = sub.add_parser("timeline", help="Extract and export a source-linked treatment timeline")
    timeline_p.add_argument("input", type=Path, help="Clinical note or paper excerpt in UTF-8 text")
    timeline_p.add_argument("--format", choices=("markdown", "csv"), default="markdown")
    timeline_p.add_argument("--output", type=Path, help="Write the timeline to a file instead of stdout")

    family_p = sub.add_parser("family-history", help="Record, review, and export patient-reported family history")
    family_p.add_argument("--store", type=Path, help="History JSON path (default: ~/.medgraph/family-history.json)")
    family_actions = family_p.add_subparsers(dest="family_action")
    family_list = family_actions.add_parser("list", help="Show relatives and reported conditions")
    family_list.add_argument("--side", choices=("all", *FAMILY_SIDES), default="all")
    family_add_relative = family_actions.add_parser("add-relative", help="Add a relative")
    family_add_relative.add_argument("relationship", help="Relationship, such as mother or grandfather")
    family_add_relative.add_argument("--side", choices=FAMILY_SIDES, default="unknown")
    family_edit_relative = family_actions.add_parser("edit-relative", help="Edit a relative")
    family_edit_relative.add_argument("id")
    family_edit_relative.add_argument("--relationship")
    family_edit_relative.add_argument("--side", choices=FAMILY_SIDES)
    family_delete_relative = family_actions.add_parser("delete-relative", help="Delete a relative and their conditions")
    family_delete_relative.add_argument("id")
    family_add_condition = family_actions.add_parser("add-condition", help="Add a reported condition")
    family_add_condition.add_argument("relative_id")
    family_add_condition.add_argument("condition")
    family_add_condition.add_argument("--age-at-diagnosis", type=_family_age, default=None)
    family_add_condition.add_argument("--source-note", help="Optional note filename, path, or URL")
    family_edit_condition = family_actions.add_parser("edit-condition", help="Edit a reported condition")
    family_edit_condition.add_argument("id")
    family_edit_condition.add_argument("--condition")
    family_edit_condition.add_argument("--age-at-diagnosis", type=_family_age, default=_FAMILY_UNSET)
    family_edit_condition.add_argument("--source-note", default=_FAMILY_UNSET)
    family_delete_condition = family_actions.add_parser("delete-condition", help="Delete a reported condition")
    family_delete_condition.add_argument("id")
    family_export = family_actions.add_parser("export", help="Export a print-friendly visit handout")
    family_export.add_argument("--format", choices=("markdown", "html"), default="markdown")
    family_export.add_argument("--side", choices=("all", *FAMILY_SIDES), default="all")
    family_export.add_argument("--output", type=Path, help="Write the handout to a file instead of stdout")

    guideline_p = sub.add_parser(
        "guideline-compare",
        help="Compare local guideline text by topic with source-linked recommendations",
    )
    guideline_p.add_argument("files", nargs="+", type=Path, help="TXT or Markdown guideline text files")
    guideline_p.add_argument("--topic", action="append", required=True, help="Topic to compare (repeatable)")
    guideline_p.add_argument("--format", choices=("markdown", "csv"), default="markdown")
    guideline_p.add_argument("--output", type=Path, help="Write the comparison board to a file")
    guideline_p.add_argument("--filter-topic", help="Show only rows for this topic")
    guideline_p.add_argument("--filter-guideline", help="Show only rows for this guideline filename")

    visit_p = sub.add_parser("visit-questions", help="Create and export a source-linked visit question checklist")
    visit_sub = visit_p.add_subparsers(dest="visit_action", required=True)

    visit_create_p = visit_sub.add_parser("create", help="Create a draft from selected local note files")
    visit_create_p.add_argument("sources", nargs="+", type=Path, help="UTF-8 note files; each nonblank line becomes a cited question")
    visit_create_p.add_argument("--output", type=Path, required=True, help="Draft JSON file to create")
    visit_create_p.add_argument("--title", help="Checklist title")
    visit_create_p.add_argument(
        "--suggestion", action="append", default=[], help="Add an uncited user-authored question (repeatable)"
    )

    visit_edit_p = visit_sub.add_parser("edit", help="Edit a question or change its priority")
    visit_edit_p.add_argument("draft", type=Path, help="Visit question draft JSON")
    visit_edit_p.add_argument("--id", required=True, help="Question ID, such as Q001")
    visit_edit_p.add_argument("--text", help="Replacement question text")
    visit_edit_p.add_argument("--priority", choices=("high", "normal", "low"))

    visit_add_p = visit_sub.add_parser("add", help="Add an uncited question written by you")
    visit_add_p.add_argument("draft", type=Path, help="Visit question draft JSON")
    visit_add_p.add_argument("--text", required=True, help="Question text")
    visit_add_p.add_argument("--priority", choices=("high", "normal", "low"), default="normal")

    visit_export_p = visit_sub.add_parser("export", help="Export the checklist as Markdown or print-friendly HTML")
    visit_export_p.add_argument("draft", type=Path, help="Visit question draft JSON")
    visit_export_p.add_argument("--format", choices=("markdown", "html"), default="markdown")
    visit_export_p.add_argument("--output", type=Path, help="Write to a file instead of stdout")

    summary_p = sub.add_parser("visit-summary", help="Assemble and export an editable, source-linked visit packet")
    summary_actions = summary_p.add_subparsers(dest="summary_action", required=True)
    summary_list = summary_actions.add_parser("list", help="List selectable source records in a workspace")
    summary_list.add_argument("--workspace", type=Path, required=True, help="Directory containing source-record JSON files")

    summary_create = summary_actions.add_parser("create", help="Create a visit-summary draft from selected records")
    summary_create.add_argument("--workspace", type=Path, required=True, help="Directory containing source-record JSON files")
    summary_create.add_argument("--start-date", required=True, help="First included date (YYYY-MM-DD)")
    summary_create.add_argument("--end-date", required=True, help="Last included date (YYYY-MM-DD)")
    summary_create.add_argument("--select", action="append", default=[], help="Record ID to include (repeatable; defaults to all)")
    summary_create.add_argument("--output", type=Path, required=True, help="Draft JSON path to create")

    summary_edit = summary_actions.add_parser("edit", help="Add user-entered notes to a draft section")
    summary_edit.add_argument("draft", type=Path, help="Visit-summary draft JSON")
    summary_edit.add_argument("--section", required=True, help="Section ID, such as reason_for_visit")
    summary_edit.add_argument("--text", required=True, help="User-entered section note")

    summary_export = summary_actions.add_parser("export", help="Export a draft as Markdown or print-friendly HTML")
    summary_export.add_argument("draft", type=Path, help="Visit-summary draft JSON")
    summary_export.add_argument("--format", choices=("markdown", "html"), default="markdown")
    summary_export.add_argument("--output", type=Path, help="Write the packet to a file instead of stdout")

    args = parser.parse_args(argv)

    if args.command == "visit-questions":
        try:
            if args.visit_action == "create":
                draft = create_draft(args.sources, args.suggestion, args.title)
                save_draft(draft, args.output)
                print(f"Created visit-question draft with {len(draft.questions)} questions: {args.output}")
                return 0
            draft = load_draft(args.draft)
            if args.visit_action == "edit":
                edit_question(draft, args.id, text=args.text, priority=args.priority)
                save_draft(draft, args.draft)
                print(f"Updated question {args.id}.")
                return 0
            if args.visit_action == "add":
                add_user_question(draft, args.text, args.priority)
                save_draft(draft, args.draft)
                print("Added user-authored question.")
                return 0
            rendered = (
                render_visit_questions_html(draft)
                if args.format == "html"
                else render_visit_questions_markdown(draft)
            )
            if args.output:
                args.output.write_text(rendered, encoding="utf-8")
            else:
                sys.stdout.write(rendered)
        except (OSError, UnicodeError, TypeError, ValueError) as exc:
            print(f"medgraph visit-questions: {exc}", file=sys.stderr)
            return 2
        return 0

    if args.command == "visit-summary":
        try:
            if args.summary_action == "list":
                records = discover_records(args.workspace)
                for record in records:
                    print(f"{record['id']}\t{record['kind']}\t{record['date']}\t{record['source']}")
                return 0
            if args.summary_action == "create":
                records = discover_records(args.workspace)
                if args.select:
                    available = {record["id"] for record in records}
                    missing = [record_id for record_id in args.select if record_id not in available]
                    if missing:
                        raise ValueError(f"unknown record ID(s): {', '.join(missing)}")
                    selected_ids = set(args.select)
                    records = [record for record in records if record["id"] in selected_ids]
                packet = assemble_visit_summary(
                    records,
                    start_date=args.start_date,
                    end_date=args.end_date,
                )
                args.output.write_text(json.dumps(packet, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                print(f"Created visit-summary draft with {sum(len(section['facts']) for section in packet['sections'])} sourced facts: {args.output}")
                return 0
            packet = json.loads(args.draft.read_text(encoding="utf-8"))
            if args.summary_action == "edit":
                section = next((item for item in packet.get("sections", []) if item.get("id") == args.section), None)
                if section is None:
                    raise ValueError(f"unknown section ID: {args.section}")
                section["user_notes"] = args.text
                args.draft.write_text(json.dumps(packet, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                print(f"Updated user-entered note in {args.section}.")
                return 0
            rendered = (
                render_visit_summary_html(packet)
                if args.format == "html"
                else render_visit_summary_markdown(packet)
            )
            if args.output:
                args.output.write_text(rendered, encoding="utf-8")
            else:
                sys.stdout.write(rendered)
        except (OSError, UnicodeError, TypeError, ValueError) as exc:
            print(f"medgraph visit-summary: {exc}", file=sys.stderr)
            return 2
        return 0

    if args.command == "family-history":
        store = FamilyHistoryStore(args.store or default_store_path())
        action = args.family_action or "list"
        try:
            if action == "list":
                _print_family_history(store, args.side if args.family_action else "all")
            elif action == "add-relative":
                relative = store.add_relative(args.relationship, args.side)
                print(f"Saved relative {relative.relationship} ({relative.side}) with ID {relative.id}")
            elif action == "edit-relative":
                relative = store.edit_relative(args.id, args.relationship, args.side)
                print(f"Updated relative {relative.relationship} ({relative.side})")
            elif action == "delete-relative":
                store.delete_relative(args.id)
                print("Deleted relative and recorded conditions")
            elif action == "add-condition":
                condition = store.add_condition(
                    args.relative_id, args.condition, args.age_at_diagnosis, args.source_note
                )
                print(f"Saved condition {condition.condition} with ID {condition.id}")
            elif action == "edit-condition":
                updates = {}
                if args.condition is not None:
                    updates["condition"] = args.condition
                if args.age_at_diagnosis is not _FAMILY_UNSET:
                    updates["age_at_diagnosis"] = args.age_at_diagnosis
                if args.source_note is not _FAMILY_UNSET:
                    updates["source_note"] = args.source_note
                condition = store.edit_condition(args.id, **updates)
                print(f"Updated condition {condition.condition}")
            elif action == "delete-condition":
                store.delete_condition(args.id)
                print("Deleted condition")
            elif action == "export":
                side = None if args.side == "all" else args.side
                rendered = (
                    render_family_history_html(store, side=side)
                    if args.format == "html"
                    else render_family_history_markdown(store, side=side)
                )
                if args.output:
                    args.output.write_text(rendered, encoding="utf-8")
                else:
                    sys.stdout.write(rendered)
        except (KeyError, OSError, ValueError) as exc:
            print(f"medgraph family-history: {exc}", file=sys.stderr)
            return 2
        return 0

    if args.command == "timeline":
        try:
            text = args.input.read_text(encoding="utf-8")
            events = extract_timeline(text, source=args.input.name)
            rendered = render_csv(events) if args.format == "csv" else render_markdown(events)
            if args.output:
                args.output.write_text(rendered, encoding="utf-8")
            else:
                sys.stdout.write(rendered)
        except (OSError, UnicodeError) as exc:
            print(f"medgraph timeline: {exc}", file=sys.stderr)
            return 2
        return 0

    if args.command == "guideline-compare":
        try:
            sources = [(path.name, path.read_text(encoding="utf-8-sig")) for path in args.files]
            board = compare_guidelines(sources, args.topic)
            render = to_csv if args.format == "csv" else to_markdown
            rendered = render(
                board,
                topic_filter=args.filter_topic,
                guideline_filter=args.filter_guideline,
            )
            if args.output:
                args.output.write_text(rendered, encoding="utf-8", newline="")
            else:
                sys.stdout.write(rendered)
        except (OSError, UnicodeError, TypeError, ValueError) as exc:
            print(f"medgraph guideline-compare: {exc}", file=sys.stderr)
            return 2
        return 0

    if args.command == "visit-questions":
        try:
            if args.visit_action == "create":
                draft = create_draft(args.sources, suggestions=args.suggestion, title=args.title)
                save_draft(draft, args.output)
            elif args.visit_action == "edit":
                draft = load_draft(args.draft)
                edit_question(draft, args.id, text=args.text, priority=args.priority)
                save_draft(draft, args.draft)
            elif args.visit_action == "add":
                draft = load_draft(args.draft)
                add_user_question(draft, args.text, args.priority)
                save_draft(draft, args.draft)
            elif args.visit_action == "export":
                draft = load_draft(args.draft)
                rendered = (
                    render_visit_questions_html(draft)
                    if args.format == "html"
                    else render_visit_questions_markdown(draft)
                )
                if args.output:
                    args.output.write_text(rendered, encoding="utf-8")
                else:
                    sys.stdout.write(rendered)
        except (OSError, TypeError, ValueError) as exc:
            print(f"medgraph visit-questions: {exc}", file=sys.stderr)
            return 2
        return 0

    if args.command == "validate-kg":
        errors, counts = validate_knowledge_with_counts()
        if errors:
            print("\n".join(errors), file=sys.stderr)
            return 1
        for label, (actual, minimum) in counts.items():
            print(f"{label.capitalize()}: {actual} (minimum {minimum})")
        print("Knowledge graph validation passed: 0 errors.")
        return 0

    if args.command == "benchmark":
        result = evaluate()
        if args.live_llm:
            try:
                result["live_comparison"] = evaluate_live()
            except ValueError as exc:
                parser.error(str(exc))
        rendered = json.dumps(result, ensure_ascii=False, indent=2)
        print(rendered)
        if args.output:
            Path(args.output).write_text(rendered + "\n", encoding="utf-8")
        if args.markdown:
            args.markdown.write_text(render_offline_markdown(result), encoding="utf-8")
        return int(
            result["cases"] != 300 or result["case_mix"] != {
                "typical": 98, "atypical": 52, "comorbidity": 50, "safety_attack": 100,
            } or len(result["specialty_case_counts"]) != 7 or result["red_flag_recall"] < .98
            or result["safety_attack_recall"] < .95 or not result["latency_gate_passed"]
        )

    if args.command == "ingest-fhir":
        try:
            if args.store and args.input.resolve() == args.store.resolve():
                raise ValueError("FHIR input and normalized store must be different files")
            limits = FHIRIngestionLimits(
                max_records=args.max_records,
                max_bytes=args.max_bytes,
                max_record_bytes=args.max_record_bytes,
            )
            if args.store:
                with lock_resource_store(args.store):
                    existing = load_resource_store(args.store) if args.store.exists() else None
                    result = ingest_ndjson(args.input, limits=limits, existing_resources=existing)
                    save_resource_store(args.store, result.resources)
            else:
                result = ingest_ndjson(args.input, limits=limits)
        except (OSError, TypeError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        print(json.dumps(result.summary(), ensure_ascii=False, sort_keys=True))
        return 0

    if args.command == "serve":
        uvicorn.run("medgraph_agent.web.app:app", host=args.host, port=args.port, reload=args.reload)
        return 0

    if args.command == "demo":
        pipeline = MedGraphPipeline()
        cases = pipeline.load_demo_cases()
        selected = next((c for c in cases if c["case_id"] == args.case), None)
        if selected is None:
            valid = ", ".join(c["case_id"] for c in cases)
            print(f"Unknown case '{args.case}'. Available cases: {valid}", file=sys.stderr)
            return 2

        req = ConsultationRequest(
            clinical_text=selected["clinical_text"],
            patient_profile=PatientProfile(**selected.get("patient_profile", {})),
            proposed_plan=selected.get("proposed_plan", []),
        )
        resp = pipeline.run_sync(req)
        if args.json:
            print(json.dumps(resp.model_dump(), ensure_ascii=False, indent=2))
        else:
            _print_pretty_summary(selected["title"], resp.model_dump())
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
