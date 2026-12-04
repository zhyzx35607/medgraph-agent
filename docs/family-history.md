# Family health history

Family history keeps relatives and conditions together for a visit. Entries are patient-reported. A diagnosis age can be approximate or `unknown`, and a source-note link is optional. The overview groups conditions by relationship and can be filtered by maternal or paternal side. Exports are available as Markdown and print-friendly HTML.

## Fictional example

Riley Example is preparing for a primary-care visit. The family interview reports breast cancer in a maternal grandmother at about 61, hypertension in a maternal aunt with an unknown diagnosis age, and type 2 diabetes in a paternal grandfather with an unknown diagnosis age. The source-note labels below are fictional.

## Save, edit, reload, and export from the CLI

The following commands use one explicit file for both the CLI and workbench. Run `medgraph serve` from this shell later so the workbench reads the same file. Replace each uppercase ID placeholder with the ID printed when that entry is added.

```bash
export MEDGRAPH_FAMILY_HISTORY_PATH=/tmp/riley-family-history.json
medgraph family-history add-relative grandmother --side maternal
medgraph family-history add-condition GRANDMOTHER_ID "breast cancer" --age-at-diagnosis 60 --source-note "fictional intake note, page 1"
medgraph family-history edit-relative GRANDMOTHER_ID --relationship "maternal grandmother"
medgraph family-history edit-condition BREAST_CANCER_ID --age-at-diagnosis 61

medgraph family-history add-relative aunt --side maternal
medgraph family-history add-condition AUNT_ID "hypertension" --age-at-diagnosis unknown --source-note "fictional family interview"
medgraph family-history add-relative grandfather --side paternal
medgraph family-history add-condition GRANDFATHER_ID "type 2 diabetes" --age-at-diagnosis unknown

# A fresh CLI invocation reloads the saved file and shows the grouped overview.
medgraph family-history
medgraph family-history list --side maternal
medgraph family-history export --format markdown --output /tmp/riley-family-history.md
medgraph family-history export --format html --output /tmp/riley-family-history.html
medgraph serve
```

Use `delete-relative ID` or `delete-condition ID` to remove an entry. `--age-at-diagnosis unknown` records an unknown age without estimating one. The overview supports `--side maternal`, `--side paternal`, `--side unknown`, and `--side all`.

With `medgraph serve` running, open `http://127.0.0.1:8000/` and choose **Family history** to open the same saved file. Review the grouped summary, then open the HTML export in a browser and print it or save it as PDF. The handout labels reported information and does not infer diagnoses or calculate risk scores.
