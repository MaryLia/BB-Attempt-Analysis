# BB Attempt Analysis

Analyze **Blackboard Ultra attempt logs** for AI-assistance signals in unproctored quizzes, with FERPA-safe reporting built in.

Based on the hypothesis that students may copy quiz questions into chatbots or employ an AI agent resulting in answers posted faster than a human can read a quiz question. Blackboard's per-question timing exposes it: this pipeline scrapes the attempt logs for every student × quiz combination via Playwright, flags answers saved faster than reading-speed benchmarks (default: 25s multiple choice / 10s true-false), classifies students (LIKELY AI / POSSIBLE AI / UNLIKELY), and produces a shareable HTML report with five figures.

To protect student rights under FERPA, use only with an institutionally licensed AI or a local LLM running on your own machine. 

## What you get

- **`scripts/scrape.py`** — Playwright scraper for Blackboard Ultra attempt logs. Resumable via checkpoint, handles pagination, JS-level clicking through the gradebook's individual-grades panel, per-question-type timing extraction.
- **`scripts/analyze.py`** — one-command analysis + report: 5 figures (ranking bar chart, bimodal histogram, student×quiz heatmap, class-separation boxplot, term timeline), `report.html`, and `figdata.json`. Built-in FERPA audit scans every output file for student surnames.
- **Anonymize toggle** (`--named`): one HTML window with a sticky bar that swaps between the named edition (real names — your records) and an anonymized edition ("Student 1…N" in rank order — safe to print/share with faculty & administration). Print-to-PDF either mode from the same file.

## Quick start

```bash
pip install playwright && playwright install chromium

# 0. Log in once (any Blackboard Ultra course) and save session.json + meta.json - see SKILL.md step 1-2
#    for the login helper pattern, then harvest student IDs and quiz column IDs:

python scripts/scrape.py --proj C:\path\section_b --course-id _NNNNN_1 --quiz-pattern "Practice Quiz"
python scripts/analyze.py --csv C:\path\section_b\out\attempt_logs.csv \
    --outdir C:\path\section_b\report \
    --title "SOC-2210 Section B - AI Usage Analysis" [--named]
```

See **`SKILL.md`** for the full pipeline (login → harvest → scrape → analyze), output layout, thresholds, classification rules, and 11 hard-won lessons from production use.

## Methodology in one paragraph

Each answer saved within `time_per_question_sec` below a reading-speed benchmark is "flagged." Per student: median flag fraction across attempts; LIKELY AI if the median attempt ≥50% flagged or ≥75% of attempts are majority-flagged, POSSIBLE AI at 30–49%, UNLIKELY below. Timing shows *too fast to read*, not AI specifically — strong prior knowledge can clear the threshold legitimately. Pair with grade distributions and answer-wording analysis before drawing conclusions about individuals.

## Provenance

Developed and validated against a real section (25 students × 14 quizzes = 350 combos, 278 qualifying attempts): bimodal timing distribution, r ≈ −0.76 between flag rate and median answer time, FERPA audit clean in both editions.

## License

MIT — see [LICENSE](LICENSE).
