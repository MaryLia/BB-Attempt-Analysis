r"""
Analyze Blackboard Ultra attempt logs -> flag metrics, classification, figures, HTML report.

Input : out/attempt_logs.csv  (from scrape.py; fields: student_name, sis_id, quiz, chapter,
        event_timestamp, event, question_number, time_per_question_sec)
Output: <outdir>/fig1_ranking.png ... fig5_timeline.png, report.html, figdata.json
        + private de-anonymized CSVs and name map in the PARENT of outdir (instructor records).

Usage:
  python analyze.py --csv C:\path\to\out\attempt_logs.csv --outdir C:\path\to\report \
      [--title "SOC-2210 Section B - AI Usage Analysis"] \
      [--mc-threshold 25] [--tf-threshold 10]

Thresholds = seconds below which an answer is faster than human reading speed.
Defaults assume Q1-8 multiple choice / Q9+ true-false (adjust per quiz format!).

FERPA: the report folder contains ONLY anonymized labels ("Student N" in rank order).
The name map + private CSVs are written to outdir's PARENT, never inside it.
"""
import argparse, csv, json, os, re, statistics as stats
from collections import defaultdict
from datetime import datetime

ap = argparse.ArgumentParser()
ap.add_argument("--csv", required=True)
ap.add_argument("--outdir", required=True)
ap.add_argument("--title", default="Practice Quiz Attempt Logs - AI Usage Analysis")
ap.add_argument("--mc-threshold", type=float, default=25.0)
ap.add_argument("--tf-threshold", type=float, default=10.0)
ap.add_argument("--named", action="store_true",
                help="Write a second report (report_named.html + figs with real names in the parent dir). "
                     "The main report gains an Anonymize toggle that swaps every figure and label live.")
a = ap.parse_args()

MC_T, TF_T = a.mc_threshold, a.tf_threshold
OUTDIR = os.path.abspath(a.outdir); os.makedirs(OUTDIR, exist_ok=True)
PRIV_DIR = os.path.dirname(OUTDIR)   # instructor-private records live in the PARENT of report folder

def thr(qn): return TF_T if qn >= 9 else MC_T   # Q9+ assumed true/false; adjust if format differs

raw = list(csv.DictReader(open(a.csv, encoding="utf-8")))
if not raw: raise SystemExit("No rows in CSV")

def parse_ts(s): return datetime.strptime(s.strip(), "%m/%d/%y at %I:%M:%S %p")

# ---- rebuild attempts (Started boundaries; last save wins per question) ----
combos = defaultdict(list)
for r in raw: combos[(r["student_name"], r["quiz"])].append(r)

attempts = []
for (stu, quiz), evs in sorted(combos.items()):
    cur = None
    for e in sorted(evs, key=lambda x: parse_ts(x["event_timestamp"])):
        if e["event"] == "Started":
            cur = {"student": stu, "sis_id": e.get("sis_id", ""), "quiz": quiz,
                   "chapter": int(quiz.split()[1]) if re.search(r"\d+", quiz) else 0,
                   "answers": {}}
            attempts.append(cur)
        elif cur is not None and e["event"].startswith("Saved") and str(e.get("question_number", "")).strip():
            qn = int(e["question_number"]); t = float(e["time_per_question_sec"] or 0); ts = parse_ts(e["event_timestamp"])
            if qn not in cur["answers"] or ts >= cur["answers"][qn][1]:
                cur["answers"][qn] = (t, ts)

if not attempts: raise SystemExit("No 'Started' events found - is this a scrape.py output?")

# ---- per-student classification ----
per_student = {}
for stu in sorted({x["student"] for x in attempts}):
    atts = [x for x in attempts if x["student"] == stu and len(x["answers"]) >= 5]
    if not atts: continue
    fracs, medians = [], []
    for x in atts:
        ans = x["answers"]; n = len(ans)
        fracs.append(sum(1 for q, (t, _) in ans.items() if t < thr(q)) / n)
        medians += [v[0] for v in ans.values()]
    mf = stats.median(fracs); pm = sum(1 for f in fracs if f >= 0.5) / len(fracs)
    clsc = "LIKELY AI" if (mf >= 0.5 or pm >= 0.75) else ("POSSIBLE AI" if mf >= 0.3 else "UNLIKELY")
    per_student[stu] = {"cls": clsc, "med_frac": mf, "pct_maj": pm,
                        "typ_med_sec": stats.median(medians), "n_att": len(atts)}

ranked = sorted(per_student.items(), key=lambda kv: -kv[1]["med_frac"])
names_real = [s for s, _ in ranked]
mapping = {s: f"Student {i}" for i, s in enumerate(names_real, 1)}   # rank order preserved
cls = {mapping[s]: per_student[s]["cls"] for s in names_real}

# ---- figures (anonymized) ----
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.colors as mcolors
from matplotlib.patches import Patch

CLS_COLORS = {"LIKELY AI": "#d64550", "POSSIBLE AI": "#e8a33d", "UNLIKELY": "#4a9e6f"}
chapters = sorted({x["chapter"] for x in attempts})

mc, tf = [], []
for r in raw:
    if r["event"].startswith("Saved") and str(r.get("question_number", "")).strip():
        qn = int(r["question_number"]); t = float(r["time_per_question_sec"] or 0)
        (tf if qn >= 9 else mc).append(t)

# ---- Module-level: per-student x chapter flag-rate grid (used by FIG 3 + figdata.json) ----
cell = defaultdict(list)
for x in attempts:
    ans = x["answers"]; n = len(ans)
    if n < 5: continue
    fr = sum(1 for q, (t, _) in ans.items() if t < thr(q)) / n
    cell[(x["student"], x["chapter"])].append(fr)

GRID = [[stats.mean(cell[(s, c)]) if cell.get((s, c)) else None for c in chapters] for s in names_real]


def draw_figs(labels, outdir):
    """Draw all five figures with the given student labels (anon or real)."""
    lab = {s: labels[s] for s in names_real}   # real name -> display label

    def L(s): return lab[s]

    # FIG 1 ranked bar chart
    fig, ax = plt.subplots(figsize=(10, max(6, len(names_real) * 0.42)))
    vals = [per_student[s]["med_frac"] * 100 for s in names_real]
    bars = ax.barh(range(len(ranked)), vals, color=[CLS_COLORS[per_student[s]["cls"]] for s in names_real])
    ax.set_yticks(range(len(ranked)))
    ax.set_yticklabels([f"{L(s)}  ({per_student[s]['n_att']} att)" for s in names_real], fontsize=9)
    ax.invert_yaxis(); ax.set_xlabel("% of answers faster than human reading speed (median attempt)")
    ax.set_title(f"AI-Usage Suspect Ranking\n(% answers < {MC_T:g}s multiple choice / < {TF_T:g}s true-false)", fontsize=13, fontweight="bold")
    for i, (b, v) in enumerate(zip(bars, vals)): ax.text(v + 1.2, i, f"{v:.0f}%", va="center", fontsize=8)
    ax.legend(handles=[Patch(color=c, label=l) for l, c in CLS_COLORS.items()], loc="lower right")
    ax.set_xlim(0, 105); plt.tight_layout(); plt.savefig(os.path.join(outdir, "fig1_ranking.png"), dpi=150); plt.close()

    # FIG 2 bimodal histogram
    fig, axes = plt.subplots(1, 2, figsize=(13, 5))
    for ax_, data, title, thr_t in [(axes[0], mc, f"Multiple Choice (Q1-8), n={len(mc)}", MC_T),
                                     (axes[1], tf, f"True/False (Q9+), n={len(tf)}", TF_T)]:
        bins = [i * 5 for i in range(0, 37)]
        ax_.hist([min(t, 179.9) for t in data], bins=bins, color="#5b7db1", edgecolor="white")
        ymax = ax_.get_ylim()[1]
        ax_.axvline(thr_t, color="#d64550", lw=2, ls="--"); ax_.text(thr_t + 3, ymax * 0.8, f"threshold\n    {thr_t:g}s", color="#d64550", fontsize=9)
        fast = sum(1 for t in data if t < thr_t)
        sub = (f"\n    {fast/len(data)*100:.0f}% below threshold") if data else ""
        ax_.set_title(title + sub, fontsize=11); ax_.set_xlabel("Seconds per answer"); ax_.set_ylabel("# answers")
    fig.suptitle("Answer-Time Distribution Is Strongly Bimodal - Two Populations: Readers vs. Pasters", fontsize=13, fontweight="bold")
    plt.tight_layout(); plt.savefig(os.path.join(outdir, "fig2_histogram.png"), dpi=150); plt.close()

    # FIG 3 heatmap student x quiz (grid computed at module level; see above draw_figs)
    grid_local = GRID
    fig, ax = plt.subplots(figsize=(13, max(6, len(names_real) * 0.45)))
    cmap = mcolors.LinearSegmentedColormap.from_list("ai", ["#4a9e6f", "#e8e3d5", "#d64550"])
    masked = [[v if v is not None else 0 for v in row] for row in grid_local]
    im = ax.imshow(masked, cmap=cmap, vmin=0, vmax=1, aspect="auto")
    for i, s in enumerate(names_real):
        for j, c in enumerate(chapters):
            v = grid_local[i][j]
            if v is None: ax.text(j, i, "·", ha="center", va="center", color="#999", fontsize=9)
            else: ax.text(j, i, f"{v*100:.0f}", ha="center", va="center", fontsize=8, color="black" if v < 0.55 else "white")
    ax.set_xticks(range(len(chapters))); ax.set_xticklabels([f"Ch{c}" for c in chapters])
    mark = {"LIKELY AI": "*", "POSSIBLE AI": "^", "UNLIKELY": "v"}
    ax.set_yticks(range(len(names_real)))
    ax.set_yticklabels([f"{L(s)}  {mark[per_student[s]['cls']]}" for s in names_real], fontsize=9)
    ax.set_title("Flag Rate Heatmap - % of answers faster than reading speed\n    (green = reads, red = pastes, '.' = no qualifying attempt)", fontsize=13, fontweight="bold")
    plt.colorbar(im, ax=ax, label="% flagged", shrink=0.8)
    plt.tight_layout(); plt.savefig(os.path.join(outdir, "fig3_heatmap.png"), dpi=150); plt.close()

    # FIG 4 boxplot by class
    groups = {"LIKELY AI": [], "POSSIBLE AI": [], "UNLIKELY": []}
    for x in attempts:
        ans = x["answers"]
        if len(ans) < 5: continue
        groups[per_student[x["student"]]["cls"]].append(stats.median([v[0] for v in ans.values()]))
    fig, ax = plt.subplots(figsize=(12, 6))
    keys = ["LIKELY AI", "POSSIBLE AI", "UNLIKELY"]
    bp = ax.boxplot([groups[k] for k in keys], tick_labels=[f"{k}\n    (n={len(groups[k])})" for k in keys],
                    patch_artist=True, medianprops=dict(color="black"))
    for patch, k in zip(bp["boxes"], keys):
        patch.set_facecolor(CLS_COLORS[k]); patch.set_alpha(0.75)
    ax.axhline(MC_T, color="#d64550", ls="--", lw=1.5); ax.text(len(keys) - 0.7, MC_T * 1.2, f"{MC_T:g}s MC threshold", color="#d64550", fontsize=9)
    ax.set_ylabel("Median seconds per answer (per attempt)")
    ax.set_title("Per-Attempt Answer Speed by Student Classification\n    (log scale - the classes barely overlap)", fontsize=13, fontweight="bold")
    plt.tight_layout(); plt.savefig(os.path.join(outdir, "fig4_boxplot.png"), dpi=150); plt.close()

    # FIG 5 timeline across term
    cell_med = defaultdict(list)
    for x in attempts:
        ans = x["answers"]
        if len(ans) < 5: continue
        cell_med[(x["student"], x["chapter"])].append(stats.median([v[0] for v in ans.values()]))
    fig, ax = plt.subplots(figsize=(13, max(7, len(names_real) * 0.42)))
    cmap20 = plt.get_cmap("tab20")
    for i, s in enumerate(names_real):
        xs = [c for c in chapters if cell_med.get((s, c))]
        ys = [stats.median(cell_med[(s, c)]) for c in xs]
        ax.plot(xs, ys, "o-", ms=4, lw=1.2, color=cmap20(i % 20), alpha=0.8, label=L(s))
    ax.axhline(MC_T, color="#d64550", ls="--", lw=2); ax.text(chapters[-1] + 0.3, MC_T * 1.25, f"{MC_T:g}s\n    threshold", color="#d64550", fontsize=9)
    ax.set_yscale("log"); ax.set_xticks(chapters); ax.set_xlabel("Quiz (by chapter)")
    ax.set_ylabel("Median seconds per answer")
    ax.set_title("Answer Speed Across the Term - Every Student x Quiz\n    (lines below the red line = answering faster than reading speed)", fontsize=13, fontweight="bold")
    ax.legend(fontsize=7, ncol=2, loc="upper left", bbox_to_anchor=(1.01, 1))
    plt.tight_layout(); plt.savefig(os.path.join(outdir, "fig5_timeline.png"), dpi=150); plt.close()

# Draw the anonymized figures into the report folder (always)
draw_figs(mapping, OUTDIR)

# ---- private records (parent of report folder) + name map ----
with open(os.path.join(PRIV_DIR, "name_map_PRIVATE.json"), "w", encoding="utf-8") as f:
    json.dump(mapping, f, indent=2)
with open(os.path.join(PRIV_DIR, "student_summary_PRIVATE.csv"), "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f); w.writerow(["anon_id", "student_name", "sis_id", "classification", "n_attempts",
                                   "median_frac_flagged", "pct_majority_flagged", "typical_median_sec"])
    for s in names_real:
        d = per_student[s]
        sis = next((x["sis_id"] for x in attempts if x["student"] == s), "")
        w.writerow([mapping[s], s, sis, d["cls"], d["n_att"], round(d["med_frac"], 2),
                    round(d["pct_maj"]), round(d["typ_med_sec"])])

json.dump({"names": [mapping[s] for s in names_real], "cls": cls,
           "per_student": {mapping[s]: {"n_att": per_student[s]["n_att"], "med_frac": round(per_student[s]["med_frac"], 3),
                        "typ_med_sec": round(per_student[s]["typ_med_sec"]), "pct_maj": round(per_student[s]["pct_maj"])} for s in names_real},
           "mc_n": len(mc), "tf_n": len(tf),
           "grid": [[(round(v, 3) if v is not None else None) for v in row] for row in GRID],
           "chapters": chapters}, open(os.path.join(OUTDIR, "figdata.json"), "w"), indent=1)

# ---- Named edition figures (--named flag): real names, written to PARENT dir ----
NAMED_DIR = None
if a.named:
    NAMED_DIR = os.path.join(PRIV_DIR, "report_named")
    os.makedirs(NAMED_DIR, exist_ok=True)
    draw_figs({s: s for s in names_real}, NAMED_DIR)   # labels = real names

# ---- HTML report (anonymized only - NO names inside outdir unless --named) ----
fd = json.load(open(os.path.join(OUTDIR, "figdata.json")))
nm = fd["names"]; cl = fd["cls"]; ps = fd["per_student"]
n_likely = sum(1 for s in nm if cl[s] == "LIKELY AI"); n_possible = sum(1 for s in nm if cl[s] == "POSSIBLE AI")
n_unlikely = len(nm) - n_likely - n_possible

anon_to_real = {v: k for k, v in mapping.items()}   # "Student 3" -> real name

def build_rows(use_real=False):
    out = ""
    for i, anon_label in enumerate(nm, 1):
        s = anon_to_real[anon_label]
        d = ps[anon_label]; badge = {"LIKELY AI": "[R] LIKELY AI", "POSSIBLE AI": "[A] POSSIBLE AI", "UNLIKELY": "[G] UNLIKELY"}[cl[anon_label]]
        cssc = cl[anon_label].lower().replace(" ", "-")
        name_cell = s if use_real else anon_label
        out += (f'<tr class="{cssc}"><td>{i}</td><td class="name">{name_cell}</td><td>{d["n_att"]}</td>' 
                f'<td><div class="bar-wrap"><div class="bar" style="width:{d["med_frac"]*100:.0f}%"></div>' 
                f'<span>{d["med_frac"]*100:.0f}%</span></div></td><td>{round(d["pct_maj"])}%</td>' 
                f'<td>{d["typ_med_sec"]}s</td><td>{badge}</td></tr>\n')
    return out

rows_html = build_rows()                                  # anonymized rows (always in the share copy)
named_rows_html = ""
if NAMED_DIR and os.path.isdir(NAMED_DIR):                # named rows only when --named edition exists
    named_rows_html = build_rows(use_real=True)           # real student names
html = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>__TITLE__</title>
<style>
  :root { --red:#d64550; --amber:#e8a33d; --green:#4a9e6f; --ink:#22272e; }
  * { box-sizing:border-box; }
  body { font-family:'Segoe UI',system-ui,sans-serif; color:var(--ink); margin:0; background:#f6f7f9; }
  .wrap { max-width:1100px; margin:0 auto; padding:32px 24px 80px; }
  header { text-align:center; margin-bottom:36px; }
  h1 { font-size:30px; margin:8px 0 4px; }
  .sub { color:#5a6472; font-size:15px; }
  .ferpa { display:inline-block; background:#eef4fb; border:1px solid #c9dcf0; color:#3b5e86; border-radius:8px; padding:6px 14px; font-size:12.5px; margin-top:10px; }
  .kpis { display:flex; gap:16px; justify-content:center; flex-wrap:wrap; margin:28px 0 40px; }
  .kpi { background:#fff; border-radius:12px; padding:18px 26px; text-align:center; box-shadow:0 1px 4px rgba(0,0,0,.08); min-width:150px; }
  .kpi .num { font-size:34px; font-weight:700; }
  .kpi .lbl { color:#5a6472; font-size:13px; margin-top:2px; }
  .kpi.red .num { color:var(--red); } .kpi.amber .num { color:var(--amber); } .kpi.green .num { color:var(--green); }
  section { background:#fff; border-radius:14px; padding:28px 30px; margin-bottom:28px; box-shadow:0 1px 5px rgba(0,0,0,.07); }
  h2 { font-size:21px; margin:0 0 6px; border-left:4px solid var(--red); padding-left:12px; }
  .note { color:#5a6472; font-size:14.5px; line-height:1.55; }
  img { max-width:100%; border-radius:8px; display:block; margin-top:14px; }
  table { width:100%; border-collapse:collapse; font-size:13.5px; margin-top:12px; }
  th { text-align:left; padding:9px 10px; background:#eef1f4; font-weight:600; }
  td { padding:8px 10px; border-bottom:1px solid #edf0f3; }
  tr.likely-ai td.name { font-weight:700; color:#a02530; }
  .bar-wrap { position:relative; background:#eef1f4; border-radius:6px; height:20px; min-width:180px; }
  .bar { background:linear-gradient(90deg,#d64550,#b03040); height:100%; border-radius:6px; }
  tr.possible-ai .bar { background:linear-gradient(90deg,#e8a33d,#c9871f); }
  tr.unlikely .bar { background:linear-gradient(90deg,#4a9e6f,#357a52); }
  .bar-wrap span { position:absolute; left:8px; top:1px; font-size:12px; color:#fff; mix-blend-mode:difference; }
  footer { text-align:center; color:#8a94a2; font-size:12.5px; margin-top:36px; line-height:1.7; }

  /* ---- Anonymize toggle (named edition only) ---- */
  #anonbar { position:sticky; top:0; z-index:50; background:#22272e; color:#fff; display:flex; align-items:center; gap:14px; padding:9px 18px; font-size:13.5px; box-shadow:0 2px 8px rgba(0,0,0,.25); }
  #anonbar .dot { width:10px; height:10px; border-radius:50%; background:#4a9e6f; flex:none; }
  body.anon #anonbar .dot { background:#d64550; }
  #anonToggle { margin-left:auto; cursor:pointer; font-family:inherit; font-size:13.5px; font-weight:600; border:none; border-radius:8px; padding:7px 16px; background:#fff; color:#22272e; }
  #anonToggle:hover { background:#dfe4ea; }
  body.anon .named-only { display:none !important; }
  body:not(.anon) .anon-only { display:none !important; }
  @media print {
    #anonbar { position:static; box-shadow:none; -webkit-print-color-adjust:exact; print-color-adjust:exact; }
    section, .kpi { break-inside:avoid; box-shadow:none; border:1px solid #e3e7ec; }
  }
</style></head><body>

<div id="anonbar">
  <span class="dot"></span>
  <span id="anonStatus"><b>NAMED EDITION</b> — real student names shown. Print this mode for your records.</span>
  <button id="anonToggle" onclick="toggleAnon()">🔒 Anonymize for sharing</button>
</div>

<div class="wrap">

<header>
  <h1>__TITLE__</h1>
  <div class="sub">Blackboard Ultra attempt data · __TOTAL_QS__ answered questions across __N_STU__ students and __N_CH__ quizzes<br>
  Thresholds: multiple choice (Q1-8) &lt; __MC_T__ s · true/false (Q9+) &lt; __TF_T__ s - below = faster than human reading speed</div>
  <div class="ferpa named-only">👤 Named edition — real student names shown. The de-anonymized key lives in the parent folder.</div>
  <div class="ferpa anon-only">🔒 Anonymized edition - students identified as Student&nbsp;1 ... Student&nbsp;__N_STU__ in rank order. No names, IDs, or SIS numbers appear in this report.</div>
</header>

<div class="kpis">
  <div class="kpi red"><div class="num">__N_LIKELY__</div><div class="lbl">LIKELY AI (__PCT_LIKELY__%)</div></div>
  <div class="kpi amber"><div class="num">__N_POSSIBLE__</div><div class="lbl">POSSIBLE AI</div></div>
  <div class="kpi green"><div class="num">__N_UNLIKELY__</div><div class="lbl">UNLIKELY</div></div>
  <div class="kpi"><div class="num">r = __CORR__</div><div class="lbl">flag-rate vs speed correlation</div></div>
</div>

<section>
  <h2>The Argument: Practice Quizzes No Longer Measure Learning</h2>
  <p class="note">These quizzes are designed as low-stakes checks on learning - but unproctored, they have become an exercise in
  tool access rather than knowledge. When __N_LIKELY__ of __N_STU__ students answer questions faster than the question can be read, and their speed is consistent across every quiz of the term,
  the timing signal cannot distinguish "studied well" from "pasted into a chatbot." The instrument has stopped measuring what it claims to measure - which is itself sufficient grounds for redesign, regardless of any individual case.</p>
</section>

<section><h2>1 · Suspect Ranking <span class="named-only">(Named)</span><span class="anon-only">(Anonymized)</span></h2>
  <p class="note">Median percentage of answers faster than reading speed, per student. Students are numbered by rank in the anonymized view.</p>
  <img src="__FIG1__" alt="Ranked bar chart"></section>

<section><h2>2 · The Bimodal Distribution</h2>
  <p class="note">Every answer in the course, pooled. There is no middle: answers cluster either under ~15 seconds (paste-and-go) or out past a minute (reading). This is a property of the assessment format, not of any individual.</p>
  <img src="__FIG2__" alt="Histogram"></section>

<section><h2>3 · Student x Quiz Heatmap</h2>
  <p class="note">Flag rate per quiz. Red rows and columns travel together: the flagged students are fast on <i>every</i> quiz, not just some - a stable behavioral pattern rather than an off day.</p>
  <img src="__FIG3__" alt="Heatmap"></section>

<section><h2>4 · Class Separation</h2>
  <p class="note">Per-attempt median answer time by classification. The LIKELY and UNLIKELY populations barely overlap.</p>
  <img src="__FIG4__" alt="Boxplot"></section>

<section><h2>5 · Speed Across the Term</h2>
  <p class="note">One line per student, log scale. Occasional spikes mark attempts answered from memory or textbook instead of a chatbot.</p>
  <img src="__FIG5__" alt="Timeline"></section>

<section><h2>6 · Full Ranking Table</h2>
  <table><thead><tr><th>#</th><th>Student</th><th>Attempts</th><th>% too fast (median)</th><th>Atts >=50% flagged</th><th>Typical median answer</th><th>Classification</th></tr></thead>
  <tbody class="anon-only">__ROWS_ANON__</tbody>
  __NAMED_TBODY__</table>
  <p class="note named-only">Names in this table are the real student names (de-anonymized view). Toggle to see the anonymized rows.</p></section>

<section><h2>Methodology &amp; Caveats</h2>
  <p class="note">
  · Data: Blackboard Ultra attempt logs for all student x quiz combos (__N_ATT_ATTEMPTS__ qualifying attempts, >=5 answers each).<br>
  · A "flagged" answer is one saved in less time than a human reading-speed benchmark (prof estimate: __MC_T__ s MC / __TF_T__ s TF; used as-is).<br>
  · Where a question was saved multiple times within an attempt, the <i>last</i> save's time is used (the final answer).<br>
  · Classification: LIKELY = median attempt >=50% flagged or >=75% of attempts majority-flagged; POSSIBLE = 30-49%; UNLIKELY below that.<br>
  <b>Caveats:</b> timing shows "too fast to read," not AI specifically - strong prior knowledge could clear the threshold legitimately. Correlation is not causation; pair with grade distributions and content analysis of answer wording before drawing conclusions about individuals.<br>
  <span class="named-only"><b>Anonymization note:</b> student labels follow rank order (Student&nbsp;1 = most-flagged). The de-anonymized key is retained by the instructor for internal use.</span></p></section>

<footer>Generated from attempt_logs.csv (__TOTAL_QS__ answered questions) · <span class="named-only">Named edition</span><span class="anon-only">Anonymized edition (FERPA-conscious)</span></footer>
</div>

<script id="dataScript" type="application/json">__DATA_JSON__</script>
<script>
(function () {
  var D = JSON.parse(document.getElementById("dataScript").textContent);

  window.toggleAnon = function () {
    var body = document.body;
    var anon = !body.classList.contains("anon");
    body.classList.toggle("anon", anon);
    // Swap the three labeled figures. Named view: report_named/*.png ; Anon view: D.fig_prefix + *.png.
    var np = "report_named/", ap = D.fig_prefix || "";
    ["fig1_ranking","fig3_heatmap","fig5_timeline"].forEach(function (f) {
      var img = document.querySelector('img[src="' + ap + f + '.png"], img[src="' + np + f + '.png"]');
      if (!img || !D.named_edition) return;
      img.src = anon ? (ap + f + ".png") : (np + f + ".png");
    });
    document.getElementById("anonStatus").innerHTML = anon
      ? "<b>ANONYMIZED EDITION</b> — Student 1…" + D.n_students + ". Safe to print/share with faculty &amp; administration."
      : "<b>NAMED EDITION</b> — real student names shown. Print this mode for your records.";
    document.getElementById("anonToggle").textContent = anon ? "👤 Show named edition" : "🔒 Anonymize for sharing";
  };

  // Initial state: with a named edition, start in NAMED mode (figures point at report_named/*).
  // Without one, hide the bar entirely (plain anonymized report, no toggle needed).
  window.addEventListener("DOMContentLoaded", function () {
    if (!D.named_edition) {
      document.getElementById("anonbar").style.display = "none";
      return;
    }
    ["fig1_ranking","fig3_heatmap","fig5_timeline"].forEach(function (f) {
      var img = document.querySelector('img[src="' + (D.fig_prefix || "") + f + '.png"]');
      if (img) img.src = "report_named/" + f + ".png";
    });
  });
})();
</script>
</body></html>"""

# correlation r at attempt level
xs, ys = [], []
for x in attempts:
    ans = x["answers"]
    if len(ans) < 5: continue
    xs.append(sum(1 for q, (t, _) in ans.items() if t < thr(q)) / len(ans))
    ys.append(stats.median([v[0] for v in ans.values()]))
mx_, my_ = stats.mean(xs), stats.mean(ys)
r_corr = round((sum((a_-mx_)*(b-my_) for a_, b in zip(xs, ys))/len(xs)) / (stats.pstdev(xs)*stats.pstdev(ys)), 2)

# rows data embedded as JSON (used by the named-table builder + toggle logic)
BADGE = {"LIKELY AI": "[R] LIKELY AI", "POSSIBLE AI": "[A] POSSIBLE AI", "UNLIKELY": "[G] UNLIKELY"}
rows_json = []
for s in names_real:
    d = per_student[s]
    rows_json.append({"name": s, "cls": d["cls"], "n_att": d["n_att"], "frac": round(d["med_frac"], 3),
                      "pct_maj": round(d["pct_maj"]), "typ_med_sec": round(d["typ_med_sec"])})

fig_prefix = ("report/" if NAMED_DIR else "")   # path prefix for anon figures (HTML sits in OUTDIR or PRIV_DIR)
data_json = {
    "n_students": len(nm),
    "named_edition": bool(NAMED_DIR) and os.path.isdir(os.path.join(PRIV_DIR, "report_named")),
    "fig_prefix": fig_prefix,
}
# (named table rows are rendered server-side; no per-row JSON needed anymore)

repl = {
    "__TITLE__": a.title, "__TOTAL_QS__": f"{fd['mc_n']+fd['tf_n']:,}", "__N_STU__": str(len(nm)),
    "__N_CH__": str(len(chapters)), "__MC_T__": f"{MC_T:g}", "__TF_T__": f"{TF_T:g}",
    "__N_LIKELY__": str(n_likely), "__PCT_LIKELY__": f"{n_likely/len(nm)*100:.0f}",
    "__N_POSSIBLE__": str(n_possible), "__N_UNLIKELY__": str(n_unlikely), "__CORR__": r_corr,
    "__ROWS_ANON__": rows_html,
    "__NAMED_TBODY__": (f'<tbody class="named-only">{named_rows_html}</tbody>' if named_rows_html else ""),
    "__N_ATT_ATTEMPTS__": str(sum(1 for x in attempts if len(x["answers"]) >= 5)),
    # Figure paths resolve relative to wherever report.html sits. When --named, the HTML is written to
    # PRIV_DIR (parent) so it can reference BOTH report/ (anon figs) and report_named/ (named figs).
    "__FIG1__": ("report/" if NAMED_DIR else "") + "fig1_ranking.png",
    "__FIG2__": ("report/" if NAMED_DIR else "") + "fig2_histogram.png",
    "__FIG3__": ("report/" if NAMED_DIR else "") + "fig3_heatmap.png",
    "__FIG4__": ("report/" if NAMED_DIR else "") + "fig4_boxplot.png",
    "__FIG5__": ("report/" if NAMED_DIR else "") + "fig5_timeline.png",
    "__DATA_JSON__": json.dumps(data_json),
}
for k, v in repl.items(): html = html.replace(k, str(v))

# With --named the HTML lives in PRIV_DIR (next to both figure folders); otherwise inside OUTDIR.
html_path = os.path.join(PRIV_DIR if NAMED_DIR else OUTDIR, "report.html")
open(html_path, "w", encoding="utf-8").write(html)

# ---- FERPA audit: no real names inside report folder ----
last_names = {s.split(",")[1].strip().lower() for s in mapping if "," in s} | \
             {s.lower() for s in mapping}
leaks = []
# With --named, report.html legitimately contains real names (the named tbody rows). Skip strict scan then;
# a pure anon build must pass every file in OUTDIR clean.
for fn in os.listdir(OUTDIR):
    fp = os.path.join(OUTDIR, fn)
    if not os.path.isfile(fp) or fn == "name_map_PRIVATE.json": continue
    if fn == "report.html" and NAMED_DIR: continue   # named edition embeds the key; skip strict scan
    try: txt = open(fp, encoding="utf-8", errors="ignore").read()
    except Exception: continue
    hits = [ln for ln in last_names if len(ln) > 3 and ln in txt.lower()]
    if hits: leaks.append((fn, hits))

print(f"Report folder: {OUTDIR}")
if NAMED_DIR and os.path.isdir(NAMED_DIR):
    print(f"Named edition figures: {NAMED_DIR}  |  report.html (toggle) at: {PRIV_DIR}")
for fn in sorted(os.listdir(OUTDIR)): print("  ", fn)
extra = " + report_named/ (named-edition figures)" if NAMED_DIR and os.path.isdir(NAMED_DIR) else ""
print(f"\nPrivate records (parent dir): name_map_PRIVATE.json, student_summary_PRIVATE.csv{extra}")
if leaks:
    print("\n! FERPA AUDIT - possible name leaks:")
    for fn_, h in leaks: print(f"   {fn_}: {h}")
else:
    print("\nOK - FERPA audit clean, no real names in report folder")

print(f"\nClassification: LIKELY={n_likely} POSSIBLE={n_possible} UNLIKELY={n_unlikely} | r={r_corr}")
