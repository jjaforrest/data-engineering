# DDR-G4 — Week 4: Semantic model & Power BI

**Baseline version:** v2.0.2 · **Effective:** 2026-10-15 · **Owner:** Data Engineering path owners

> Baseline DDR, provided centrally. Copy into `docs/ddr/` unchanged; record your own choices in `docs/ddr/DDR-ADDENDUM.md`.

**Purpose.** Publish a semantic model and report on Gold that answers each stakeholder's question with the exact DDR-G3 numbers. Effort 25–30 h. Inputs: G3 Gold tables.

**Outputs**

| Item | Contract |
|---|---|
| Semantic model `sm_bank_kpis` | Star schema over Gold: single-direction one-to-many relationships from each dimension to the facts; no flattened table. Storage mode is the engineer's choice (Import or Direct Lake), justified in the README. Mac/Linux engineers building in the browser will get Direct Lake by default, which is fine. |
| Measures | One display folder per KPI. All 8 KPIs plus secondary measures: KPI-03 mean, both KPI-05 rates, KPI-06 precision, KPI-08 not-evaluated count. Ratios use `DIVIDE` (blank on zero). Percentages to 2 decimals. |
| Report `rpt_bank_kpis` | One page per stakeholder: Lending (KPI-01–03), Payments (KPI-04, 07), Financial Crime (KPI-05, 06), Data Governance (KPI-08). No technical names on visuals. |
| Measure guide | `docs/measures.md`: each measure in plain language, tied to the DDR-G3 wording. |
| Source control | PBIP in Git (Desktop) or Fabric Git integration (browser). |

**Acceptance checks**
- G4-AC01 Reviewer opens the published report in the workspace.
- G4-AC02 Model has star relationships with correct cardinality and no bidirectional filters, unless justified.
- G4-AC03 Every KPI and secondary measure exists and matches Gold at the KPI grain for a documented spot check (at least 2 cells per KPI, plus the January totals for KPI-04 to 08).
- G4-AC04 Blank, not 0, where a denominator is 0 (e.g. KPI-06 precision on days with no flagged rows).
- G4-AC05 Four stakeholder pages, each answering its DDR-00 question.
- G4-AC06 Measure guide committed.

**Stretch hooks.** Row-level security for two stakeholder roles → *Data model: Exceeds*. Time intelligence on KPI-04/07 (7-day rolling or day-over-day) → *DAX correctness: Exceeds*. Drill-through and tooltip pages → *Dashboard usability: Exceeds*.
