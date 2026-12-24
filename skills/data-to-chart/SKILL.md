---
name: data-to-chart
description: Turns data into a clean Excel workbook (table, live summary formulas, native chart) plus a PNG chart. Use when the user gives a CSV/Excel/JSON file or pastes a table and wants a spreadsheet, chart, graph or plot, or asks to "visualise this data". Can also pull numbers from web sources, clearly flagged. Not for a plain list with no numbers (use creator for a simple sheet).
version: 1.0.0
license: MIT
allowed-tools: [pipeline, file_controller]
---

# Data to spreadsheet to chart

Run: `pipeline action=run pipeline=data_to_chart request=<what to show>`
plus ONE data input:

- `path` — a file the user named (csv, tsv, xlsx, json). Resolve "my
  downloads/sales" to a real path first with the file tools; never guess.
- `table` — pasted text (CSV, TSV or a Markdown table), passed verbatim.
- neither — the pipeline reads web sources and extracts rows that each name
  their source page. This run is always "degraded": tell the user the
  numbers were model-extracted and must be checked.

Optional: `chart` (bar | line | pie | scatter) if the user asked for one;
`title`.

## What comes out

`workbook.xlsx` with sheets Data (formatted Excel table), Summary (COUNT,
SUM, AVERAGE, MIN, MAX as live formulas), Chart (native, editable Excel
chart, right-hand axis when two series differ 20x in scale) and Notes
(where the data came from); `chart.png`; `data.csv` (cleaned).

Cleaning handles thousands separators, currency, %, and k/m/b suffixes;
years stay integers.

## Choosing the chart (the pipeline's default rules)

Time on x (year, month, date) -> line. Categories -> bar (horizontal past
12 bars). Pie only when asked and only one series. Override with `chart`.

## Reporting back

Name the chart, the row count, and anything degraded. Never describe a
trend the numbers do not show; read the CSV if you need to quote values.
