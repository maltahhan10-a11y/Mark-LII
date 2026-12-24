---
name: research-report
description: Produces a researched, CITED brief from real web sources (Markdown + designed HTML + Word, PDF when the GUI is up). Use when the user asks to research something and write it up, wants a report, literature review, comparison or white paper "with sources", or says "find sources on X and summarise". Not for a quick factual question (answer with web_search).
version: 1.0.0
license: MIT
allowed-tools: [pipeline, web_search, doc_studio]
---

# Research report

Run it with the `pipeline` tool: `action=run, pipeline=research_report,
request=<the question with every constraint the user gave>`. Optional
`theme` (paper for formal, mono for clean, nebula/carbon for bold).

## Before starting

1. Restate the question in one line, with scope: time range, region,
   audience, depth. If the user gave none, assume "current, general
   audience, 1-2 pages" and say so.
2. If the ask is one fact ("when did X happen"), do NOT run the pipeline:
   answer with `web_search`.

## What the pipeline does (so you can explain it truthfully)

- plans 2-4 searches, reads up to 8 pages (PDFs too), ranks them primary
  (.gov/.edu) > reference (journals, wires, encyclopaedias) > .org >
  commercial;
- writes a brief that may only cite sources it actually read; citation
  numbers that name no source are deleted and counted;
- refuses to write anything if no source could be read.

## Reporting back

- Say how many sources, how many citations survived the check, and any
  caveat from the run (e.g. "only 2 readable sources", "draft cited
  nothing"). A degraded run is not a success: say what degraded.
- Never add claims or sources that are not in the report.
- If most sources are commercial, say so and offer a second run aimed at
  primary sources (e.g. add "official statistics" to the request).

## Quality bar

Bottom line first; every factual sentence cited; a Gaps section that names
what the sources did not settle; dates on time-sensitive figures.
