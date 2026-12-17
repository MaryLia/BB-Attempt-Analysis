"""
Phase 3: Scrape attempt logs for all students x practice quizzes.

Flow per (student, quiz):
  1. Open gradebook grid
  2. Scroll that student's row into view; find the cell button for the quiz column
     -> clicking it opens the individual-grades panel (what you see when you click a name)
  3. In the panel, scroll to the quiz row, open its three-dot menu, click "Attempt Log"
  4. Parse the attempt log table into rows; handle pagination ("items per page")
  5. Append rows to out/attempt_logs.csv; checkpoint progress in checkpoint.json

Resumable: finished (student,quiz) pairs are skipped on later runs.

Usage:
  python scrape.py            # full run
  python scrape.py --limit 2  # just the first 2 pending combos (test mode)
"""
import csv, json, re, sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright

# ---------- Configuration (CLI args or defaults; see SKILL.md) ----------
def arg(name, default=None):
    if name in sys.argv:
        return sys.argv[sys.argv.index(name) + 1]
    return default

PROJ = Path(arg("--proj", str(Path(__file__).resolve().parent))).expanduser()
STATE = PROJ / "session.json"          # login session (shared across sections OK)
META = PROJ / "meta.json"              # base_url etc. from login.py
HARVEST = PROJ / "harvest.json"        # produced by harvest.py for THIS course
OUTDIR = Path(arg("--out", str(PROJ / "out")))
OUTDIR.mkdir(parents=True, exist_ok=True)
CSV_PATH = OUTDIR / "attempt_logs.csv"
CKPT_PATH = OUTDIR / "checkpoint.json"

QUIZ_RE = re.compile(arg("--quiz-pattern", r"Practice Quiz"), re.I)
# Course id: explicit --course-id wins; otherwise derive from a full --gradebook-url.
_cid = arg("--course-id")
if not _cid:
    _gurl = arg("--gradebook-url", "") or ""
    if "courses/" in _gurl: _cid = _gurl.split("courses/")[-1].split("/")[0]
if not _cid:
    sys.exit("Provide --course-id (e.g. _241773_1, visible in the gradebook URL) or a full --gradebook-url")
_base = (json.loads(META.read_text()).get("base_url", "https://courses.cscc.edu/") if META.exists() else "https://courses.cscc.edu/").rstrip("/")
COURSE_URL_TMPL = arg("--gradebook-url") or f"{_base}/ultra/courses/{_cid}/grades?gradebookView=grid"
FIELDS = ["student_name", "sis_id", "quiz", "chapter", "event_timestamp",
          "event", "question_number", "time_per_question_sec"]


def chapter_of(quiz_title):
    m = re.search(r"Chapter (\d+)", quiz_title)
    return int(m.group(1)) if m else 0


# ---------- parsing helpers ----------

def hms_to_seconds(s):
    """'6:03:08' or '0:00:09' -> seconds float. '' -> None."""
    s = (s or "").strip()
    if not re.fullmatch(r"\d+:\d{2}:\d{2}", s):
        return None
    h, m, sec = s.split(":")
    return int(h) * 3600 + int(m) * 60 + int(sec)


def parse_attempt_log(page, student_name, sis_id, quiz_title):
    """Extract all rows from the attempt-log table (handles pagination)."""
    ch = chapter_of(quiz_title)

    # Bump items-per-page if a selector exists (best effort; 25 default is fine too)
    try:
        sel = page.locator('select, [role="combobox"]').first
        # don't fight it - just proceed with whatever's rendered and follow pagination arrows
    except Exception:
        pass

    rows = []
    while True:
        # Grab table rows via DOM text. Attempt log tables in Ultra render as divs/tables;
        # we try a few strategies.
        data_rows = page.evaluate("""() => {
            const out = [];
            // The attempt log is the only table containing an element with
            // data-testid="eventType". Target that table specifically.
            for (const tbl of document.querySelectorAll('table')) {
                if (!tbl.querySelector('[data-testid="eventType"]')) continue;
                for (const tr of tbl.querySelectorAll('tr')) {
                    const cells = [...tr.querySelectorAll('td,th')].map(c => c.innerText.trim());
                    if (cells.length) out.push(cells);
                }
            }
            return out;
        }""")

        # Filter to event rows: first cell looks like a date "9/20/26 at 8:29:40 PM"
        for cells in data_rows:
            if not cells or not re.search(r"\d{1,2}/\d{1,2}/\d{2}", cells[0]):
                continue
            ts = cells[0]
            event = cells[1].strip() if len(cells) > 1 else ""
            qnum = cells[2].strip() if len(cells) > 2 else ""
            tsec = None
            # time is usually last cell; may be '' for Started/Submitted rows
            if len(cells) >= 4:
                tsec = hms_to_seconds(cells[-1])
            rows.append({
                "student_name": student_name, "sis_id": sis_id, "quiz": quiz_title,
                "chapter": ch, "event_timestamp": ts, "event": event,
                "question_number": int(qnum) if qnum.isdigit() else "",
                "time_per_question_sec": tsec if tsec is not None else "",
            })

        # Pagination: find the next-page arrow button; stop when disabled or absent.
        nxt = page.locator('button[aria-label*="next" i], [data-testid*="pagination"] button:last-child')
        advanced = False
        if nxt.count():
            btn = nxt.first
            try:
                if btn.is_enabled() and "disabled" not in (btn.get_attribute("class") or ""):
                    aria_disabled = btn.get_attribute("aria-disabled")
                    if aria_disabled != "true":
                        btn.click()
                        page.wait_for_timeout(1200)
                        advanced = True
            except Exception:
                pass
        if not advanced:
            break

    return rows


# ---------- navigation helpers ----------

def scroll_student_into_view(page, membership_id):
    """Scroll the grid until the student's row header exists in DOM; click its cell button? No -
    we just need the NAME LINK. Returns the <a> element or None."""
    for step in range(20):
        el = page.query_selector(f'a[href*="individual-grades"][href*="{membership_id}"]')
        if el:
            return el
        cx, cy = 950, 600
        try:
            cell = page.locator('[data-testid*="tableDataCell"]').first
            box = cell.bounding_box()
            cx, cy = box["x"] + 150, box["y"] + min(box["height"]/2, 300)
        except Exception:
            pass
        page.mouse.move(cx, cy)
        page.mouse.wheel(0, 400)
        time.sleep(1.0)
    return None


def open_student_panel(page, membership_id):
    for attempt in range(2):
        link = scroll_student_into_view(page, membership_id)
        if not link:
            raise RuntimeError(f"student row {membership_id} never appeared")
        try:
            link.click(timeout=10000)
        except Exception:
            # JS click fallback (row may re-render under us)
            page.evaluate("""(href) => {
                const a = document.querySelector(`a[href*="individual-grades"][href*="${href}"]`);
                if (a) a.click();
            }""", membership_id)
        try:
            # Panel shows the student's ID line ("ID:" text or username row) - wait for it
            page.wait_for_function("""() => /Last access|Username:/i.test(document.body.innerText)""", timeout=15000)
            page.wait_for_timeout(600)
            return True
        except Exception:
            if attempt == 0:
                print("   (panel did not open; retrying)")
                time.sleep(2)
    raise RuntimeError(f"student panel never opened for {membership_id}")


def find_and_click_menu(page, quiz_title, debug_tag=""):
    """Locate the three-dot menu button on a gradebook item row and click it.
    Verification: after clicking, look for 'Attempt Log' text in the DOM (the real signal)."""
    last_diag = ""
    for attempt in range(25):
        res = page.evaluate("""(title) => {
            const nodes = document.querySelectorAll('div, span');
            let target = null;
            for (const n of nodes) {
                if (n.childElementCount === 0 && n.textContent.trim() === title) { target = n; break; }
            }
            if (!target) return 'no-title';

            // Walk up ancestors until we find one containing exactly ONE menu-ish button.
            let node = target;
            for (let i = 0; i < 14 && node.parentElement; i++) {
                node = node.parentElement;
                const btns = [...node.querySelectorAll('button')].filter(b =>
                    b.getAttribute('aria-haspopup') || /menu|more options/i.test(b.getAttribute('aria-label') || ''));
                if (btns.length === 1) {
                    btns[0].scrollIntoView({block: 'center'});
                    btns[0].click();
                    return 'clicked';
                }
            }

            // Fallback: rightmost small visible button on the full-width row containing the title.
            node = target;
            for (let i = 0; i < 14 && node.parentElement; i++) {
                const r = node.getBoundingClientRect();
                if (r.width > window.innerWidth * 0.6) break;
                node = node.parentElement;
            }
            let best = null, bx = -1;
            for (const b of node.querySelectorAll('button')) {
                const r = b.getBoundingClientRect();
                if (r.width > 0 && r.width < 80 && r.right > bx) { best = b; bx = r.right; }
            }
            if (!best) return 'no-btn';
            best.scrollIntoView({block: 'center'});
            best.click();
            return 'clicked-fallback';
        }""", quiz_title)

        last_diag = res
        page.wait_for_timeout(800)  # let menu animate open

        if res in ("clicked", "clicked-fallback"):
            menu_open = page.evaluate("""() => {
                // Real signal: the dropdown contains an 'Attempt Log' item.
                const vis = [...document.querySelectorAll('div, span, li')]
                    .filter(e => e.childElementCount <= 2 && /attempt log/i.test(e.textContent.trim()));
                return vis.some(e => e.getBoundingClientRect().width > 0);
            }""")
            if menu_open:
                return True

        # scroll the panel and retry
        try:
            page.mouse.move(950, 620)
            page.mouse.wheel(0, 340)
        except Exception:
            pass
        time.sleep(0.7)

    if debug_tag:
        try:
            shot = OUTDIR / f"fail_menu_{debug_tag}.png"
            page.screenshot(path=str(shot))
            print(f"   [screenshot saved: {shot.name}]")
        except Exception:
            pass
    return False


def sanitize(s):
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_").lower()


def open_attempt_log(page, quiz_title, student_name=""):
    tag = sanitize(f"{student_name}_{quiz_title}")[:60]
    for round_no in range(3):
        if not find_and_click_menu(page, quiz_title, debug_tag=tag):
            raise RuntimeError(f"menu button never opened for '{quiz_title}'")

        clicked = page.evaluate("""() => {
            const items = [...document.querySelectorAll('[role="menuitem"], [role="option"], li, div, span')]
                .filter(e => e.childElementCount <= 2 && /attempt log/i.test(e.textContent.trim()));
            let best = null;
            for (const it of items) {
                const t = it.textContent.trim();
                if (!best || t.length < best.textContent.trim().length) best = it;
            }
            if (!best) return false;
            best.scrollIntoView({block: 'center'});
            best.click();
            return true;
        }""")
        if not clicked:
            page.keyboard.press("Escape")
            time.sleep(0.8)
            continue

        try:
            page.wait_for_function("() => location.href.includes('attempt-log')", timeout=15000)
            page.wait_for_timeout(1200)
            return True
        except Exception:
            body = page.inner_text("body")[:4000]
            if "Time Per Question" in body:
                page.wait_for_timeout(800)
                return True

        # Failed to navigate - diagnose once per quiz (first round only)
        if round_no == 0:
            try:
                shot = OUTDIR / f"fail_nav_{tag}.png"
                html_shot = OUTDIR / f"fail_nav_{tag}.html"
                page.screenshot(path=str(shot))
                html_shot.write_text(page.content(), encoding="utf-8")
                print(f"   [diagnostics saved: {shot.name}]")
            except Exception:
                pass
        # close menu, retry rounds
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        time.sleep(1.0)

    raise RuntimeError(f"'Attempt Log' click did not navigate for '{quiz_title}' (3 rounds)")


def back_to_grid(page, base):
    grid_url = COURSE_URL_TMPL
    page.goto(grid_url)
    try:
        page.wait_for_selector('[data-column-header-id]', timeout=30000)
    except Exception:
        pass


# ---------- main ----------

def load_checkpoint():
    if CKPT_PATH.exists():
        return json.loads(CKPT_PATH.read_text())
    return {"done": []}


def save_checkpoint(ck):
    CKPT_PATH.write_text(json.dumps(ck))


def write_csv(rows, append=False):
    mode = "a" if (append and CSV_PATH.exists()) else "w"
    new_file = not CSV_PATH.exists()
    with open(CSV_PATH, mode, newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new_file or not append:
            w.writeheader()
        for r in rows:
            w.writerow(r)


def main():
    limit = 0
    if "--limit" in sys.argv:
        limit = int(sys.argv[sys.argv.index("--limit") + 1])

    harvest = json.loads(HARVEST.read_text())
    meta = json.loads(META.read_text()) if META.exists() else {}
    base = meta.get("base_url", "https://courses.cscc.edu/")

    students = harvest["students"]          # membershipId -> {name,userId}
    quizzes = {c: n for c, n in harvest["columns"].items() if QUIZ_RE.search(n)}
    combos = []
    for mem, s in sorted(students.items(), key=lambda kv: kv[1]["name"]):
        for col, title in sorted(quizzes.items(), key=lambda kv: chapter_of(kv[1])):
            combos.append((mem, col, s["name"], s.get("sis_id", ""), title))

    ck = load_checkpoint()
    done_set = set(map(tuple, ck["done"]))
    pending = [c for c in combos if (c[0], c[4]) not in done_set]  # key on student+quiz title
    print(f"Total combos: {len(combos)} | already done: {len(done_set)} | pending: {len(pending)}")
    if limit:
        pending = pending[:limit]
        print(f"--limit {limit}: testing first {len(pending)} combo(s)")

    total_rows = 0
    failures = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        ctx = browser.new_context(storage_state=str(STATE), viewport={"width": 1900, "height": 1000})
        page = ctx.new_page()
        back_to_grid(page, base)

        for i, (mem, col, name, sis, title) in enumerate(pending, 1):
            tag = f"[{i}/{len(pending)}] {name} - {title}"
            print(f"\n=== {tag}")
            try:
                open_student_panel(page, mem)
                open_attempt_log(page, title, name)

                # The attempt log may show "no attempts" for students who haven't taken it.
                page_html = page.content()
                if not re.search(r"Time Per Question|Started", page_html):
                    print("   (no attempt log table on page - no attempts yet?)")
                    rows = []
                else:
                    rows = parse_attempt_log(page, name, sis or students[mem].get("sis_id", ""), title)

                # Probe aid (first run): save one attempt-log snapshot for verification
                probe_name = OUTDIR / f"probe_{re.sub(r'[^A-Za-z0-9]+', '_', name)}_{chapter_of(title)}.html"
                if not any(OUTDIR.glob("probe_*.html")):
                    try:
                        probe_name.write_text(page.content(), encoding="utf-8")
                        print(f"   [saved probe snapshot for structure verification]")
                    except Exception:
                        pass

                if rows:
                    write_csv(rows, append=(CSV_PATH.exists()))
                    total_rows += len(rows)
                    print(f"   -> {len(rows)} event rows captured")
                else:
                    print("   -> 0 rows (no attempts yet?)")

                ck["done"].append([mem, title])
                save_checkpoint(ck)

            except Exception as e:
                print(f"   !! FAILED: {type(e).__name__}: {e}")
                failures.append({"student": name, "quiz": title, "error": str(e)})
                # recover to grid and continue
                try:
                    back_to_grid(page, base)
                except Exception:
                    page.goto(COURSE_URL_TMPL)
                    time.sleep(5)

        browser.close()

    print("\n=== RUN COMPLETE ===")
    print(f"Rows captured this run: {total_rows}")
    print(f"Failures: {len(failures)}")
    for f in failures:
        print("   ", f["student"], "|", f["quiz"], "|", f["error"][:80])


if __name__ == "__main__":
    main()
