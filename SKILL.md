---
name: bb-attempt-analysis
description: Scrape Blackboard Ultra quiz attempt logs for a course (Playwright browser automation) and produce an anonymized, FERPA-safe AI-usage analysis report with figures. Use when asked to pull "attempt logs" from the LMS gradebook, analyze per-question answer times for suspected AI use on practice quizzes, or build the suspect-ranking/heatmap/bimodal-histogram report for any course section.
---

# Blackboard Ultra Attempt-Log Scraper + AI Usage Analysis

End-to-end pipeline: **login -> harvest IDs -> scrape attempt logs -> classify students by answer speed -> anonymized HTML report.**
Proven on a real section: 25 students x 14 quizzes = 350 combos.

## When to use this skill

The professor wants to know whether students are copy/pasting quiz questions into AI tools. The signal:
answers saved in less time than a human can read the question. Blackboard Ultra records per-question
"Time Per Question" in each attempt log; no API access is needed (IT won't approve it) - we drive a real
browser session with Playwright instead.

## Prerequisites

- Windows + Python 3.12, `playwright` installed (`pip install playwright && playwright install chromium`)
- A project folder per section, e.g. `C:\Users\<user>\bb_scraper_section_b\`, containing:
  - `login.py` - opens Chromium at the course gradebook; professor logs in via SSO once; saves `session.json` + `meta.json` (base_url)
  - `harvest.py` - scrolls the gradebook grid and discovers students/columns -> `harvest.json`
- Both scripts are copied from a previous section's folder (they're course-parameterized already), or re-created.

## Pipeline steps

### 1. Login (once per LMS domain, reusable across sections)
Run `login.py`; professor logs in manually; verify `session.json` + `meta.json` exist. If the session expires mid-project, just rerun login.py - checkpoints survive.

### 2. Harvest IDs (`harvest.py`)
Scrolls gradebook (vertical + horizontal, virtualization-aware) and merges into `harvest.json`:
- `students`: membershipId -> {name, userId, sis_id}
- `columns`: columnId -> title (filter to quizzes with the right pattern)
- Verify: student count matches roster; quiz columns all present.

### 3. Scrape (`scripts/scrape.py`)
```bash
python scrape.py --proj C:\path\to\section_b --course-id _241773_1 \
    [--gradebook-url "https://courses.cscc.edu/ultra/courses/_241773_1/grades?gradebookView=grid"] \
    [--quiz-pattern "Practice Quiz"] [--limit 2]
```
- Opens visible Chromium; ~35-45 min for a full section (polite delays, resumable via `checkpoint.json`)
- **Run `--limit 2` first** and eyeball the captured rows before committing to a full run.

### 4. Analyze (`scripts/analyze.py`)
```bash
python analyze.py --csv C:\path\section_b\out\attempt_logs.csv \
    --outdir C:\path\section_b\report \
    --title "SOC-2210 Section B - AI Usage Analysis" \
    [--mc-threshold 25] [--tf-threshold 10] [--named]
```

**Without `--named` (anonymized edition):** report.html + 5 figures + figdata.json all inside `report/`.
FERPA-audited: no real names anywhere in the folder. Safe to hand over as-is.

**With `--named` (dual-edition toggle):** additionally draws a second set of labeled figures into
`<parent>/report_named/`, writes `report.html` at the **parent** level with a sticky Anonymize bar:
- Opens in NAMED mode by default (real names, real-name figure labels)
- Click "🔒 Anonymize for sharing" -> every label swaps to Student 1..N live: table rows toggle between
  two server-rendered tbodies, the three labeled figures swap src to `report_named/` vs `report/`,
  header badges and footer switch. Print-to-PDF either mode from the same window - one file, two editions.
- The bar hides automatically when no named edition exists (plain anon report).

Private records in the parent dir either way: name_map_PRIVATE.json, student_summary_PRIVATE.csv.

## Hard-won lessons (do not regress on these)

1. **JS quoting layers.** Embedded JavaScript lives inside Python strings. In triple-quoted Python strings use DOUBLE quotes for JS selectors (`querySelectorAll('[role="menuitem"]')`) - a `\'` escape collapses to `'` and breaks the selector -> `SyntaxError: missing ) after argument list`. After any edit, extract every evaluate/wait_for_function payload and parse-check it before running.
2. **Verify navigation by URL**, not DOM: attempt-log pages contain `attempt-log` in the location; menus don't navigate. Menu-open verification should look for "Attempt Log" text being visible (real signal), not `[role=menu]`.
3. **Click via JS inside one evaluate call** - find + scrollIntoView + click atomically, or React virtualization detaches the node between finding and clicking (`Element is not attached to the DOM`).
4. **Target the attempt-log table by `data-testid="eventType"`** elements - a naive `<table>` scan grabs background gradebook rows (phantom data).
5. **Checkpoint records only successes**; resume retries exactly the failures. Never mark done before rows are written.
6. **Dedupe repeated saves**: within an attempt, keep the LAST save per question number (the final answer's time).
7. **Split attempts on "Started" events** - students retake quizzes; one combo can hold several attempts.
8. **Zero-second answers are real data** (click-through), not parse errors. Keep them; they flag hardest.
9. **Thresholds come from the professor's reading-speed benchmark**, per question type: MC questions slower to read than true/false. Confirm which question numbers are TF in each course before setting thresholds.
10. **FERPA split**: report folder ships anonymized ("Student N" in rank order); name map + private CSVs live one level up; run the built-in audit (it scans every report-folder file for surnames).
11. **Dual-edition HTML**: with `--named`, report.html lives ONE LEVEL UP from both figure folders and references them via relative paths (`report/` vs `report_named/`). The JS derives its prefixes from `D.fig_prefix` in the embedded dataScript - keep those in sync if you move files. Named table rows are server-rendered into a second `<tbody class="named-only">`; toggling is pure CSS + img.src swap, no rebuild.

## Classification rules (defaults, tunable)

- Flag an answer if `time_per_question_sec < threshold` for its question type.
- Per attempt: flagged fraction = flagged answers / answered questions (>=5 answers to qualify).
- LIKELY AI: median attempt >=50% flagged OR >=75% of attempts majority-flagged; POSSIBLE: 30-49%; UNLIKELY below.
- Attempt-level correlation r between flag rate and median answer time should be strongly negative (~-0.7) if the signal is real.

## Caveats to state in any report

- Timing shows "too fast to read," not AI specifically - prior knowledge could clear 25s legitimately (sub-2-second answers across many quizzes are harder to explain).
- Thin-data students (few qualifying attempts) need manual review before conclusions.
- Correlation is not causation; pair with grade distributions and content analysis of answer wording.

## Known environment quirks

- matplotlib >=3.9: `boxplot(labels=...)` renamed to `tick_labels=`.
- No Node on PATH - validate JS blocks by extracting + bracket/quote balance checks, or a tiny Python-side parser.
- Windows console prints fine; CSVs must be written with `encoding="utf-8"` (international student names contain apostrophes and diacritics).

## Scripts

- `scripts/scrape.py` - generalized scraper (CLI: --proj/--course-id/--gradebook-url/--quiz-pattern/--limit)
- `scripts/analyze.py` - full analysis pipeline with FERPA audit built in
