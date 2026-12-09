# "Open and check" (פתח ובדוק) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One screen per protocol draft with:
- an editable date and title line;
- the original PDF beside the rows;
- a per-row tag saying what publishing will do to existing tasks.

**Architecture:**
- The current review page (`meeting_review`, `/meetings/<id>/review`) is rebuilt in place.
- A new column `meetings.title`, and a new route that serves the kept original PDF.
- Held files get a third submit mode, `open`, that takes the file in and lands on the screen.
- PR 2 extracts publish's task-matching into `match_row`, so a read-only preview (`row_preview`) tags each row by the very rule publishing applies.

**Tech Stack:** Flask, SQLite, Jinja templates in `app.py`, unittest (`tests/`).

**Spec:** `docs/superpowers/specs/2026-12-09-protocol-check-design.md`

## Global Constraints
- All UI text is in Hebrew, RTL, in the app's plain style. No new dependencies.
- The preview never writes to the database.
- Publishing behaviour must not change. The full suite stays at "only the 2 known errors" (MultiUploadTests, ProtocolPicturesTests).
- Date format:
  - `meetings.meeting_date` is ISO (`YYYY-MM-DD`);
  - each staged row's `meeting_date` is `dd.mm.yy`;
  - typed dates go through `_normalize_day` (→ `dd.mm.yy`), then `parse_date` (→ ISO).
- Test run, one file:
  ```
  cd /home/user/alon-management- && APP_SECRET=t APP_DEV_EMAIL=owner@example.test python -m unittest discover -s tests -p "<file>"
  ```

## Review Focus
1. **A published protocol:** the review page must not save a date or title over it. Today it flashes "כבר פורסם", and that stays.
2. **A draft whose original PDF was purged** (`original_path` NULL or the file missing): the page shows the note, and `/original` returns 404, never 500.
3. **"פתח ובדוק" on a held file with `date_options`:** uses the radio choice (default: the first option) and never aborts 400.
4. **A typed date that is not a real date (e.g. 31/02/26):** nothing is saved, the page shows an error flash, and the rows are kept.
5. **Preview/publish agreement:** the same row twice in one protocol (the `used` set). The second row must not be tagged as matching the same task.

---

### Task 1: The title line of a protocol

**Files:**
- Modify: `app.py`
  - the migration list near line 448 (`ALTER TABLE meetings ADD COLUMN title TEXT`);
  - `_ingest_pdf_at`'s `INSERT INTO meetings` (~7259);
  - the `site_protocols` template (draft and published tables);
  - `meeting_view`.
- Test: `tests/test_protocol_check.py` (new)

**Interfaces:**
- Produces:
  - column `meetings.title TEXT`;
  - `protocol_title(m) -> str`: the title, else `source_name` without `.pdf`, else `""`. It is a Jinja global.

- [ ] **Step 1: Write failing tests** in `ProtocolTitleTests(AppTestCase)`:
  - `test_mail_subject_becomes_the_title`: call `A._ingest_pdf_at`'s INSERT path indirectly, by monkeypatching `A.extract_rows` to return one dated row and calling `A._ingest_pdf(1, b"%PDF", "a.pdf", meta={"subject": "סיכום פגישה שבועית"}, mode="keep_both")`. Assert `meetings.title == "סיכום פגישה שבועית"`.
  - `test_without_subject_the_file_name_is_the_title`: same with `meta=None`. Assert `title == "a"`.
  - `test_protocols_page_shows_the_title`: insert a draft with `title='כותרת בדיקה'`. As admin, GET `/sites/1/protocols` contains `כותרת בדיקה`.
- [ ] **Step 2: Run, expect FAIL** (no column `title`).
- [ ] **Step 3: Implement.**
  - Migration, and `title` in the INSERT: `(meta or {}).get("subject") or os.path.splitext(filename)[0]`.
  - `protocol_title`.
  - In the protocols page draft/published "קובץ" cells, show `protocol_title(m)`, with the file name in a `note` under it when they differ.
  - `meeting_view` shows `כותרת: …`.
- [ ] **Step 4: Run the file, expect PASS.**
- [ ] **Step 5: Commit** `Protocol title line: kept at intake, shown on the protocols pages`.

### Task 2: The "פתח ובדוק" screen: date, title, PDF, delete

**Files:**
- Modify: `app.py`, the `meeting_review` route and template; a new route `meeting_original`; `SECTION_OF`.
- Test: `tests/test_protocol_check.py`

**Interfaces:**
- Consumes: `meetings.title`, `protocol_title` (Task 1).
- Produces:
  - `GET /meetings/<id>/original` → `meeting_original`. It serves the PDF inline (`send_file(path, mimetype="application/pdf")`), or 404 when it is missing. `SECTION_OF["meeting_original"] = "protocols"`.
  - The review POST accepts `meeting_date` (typed `dd/mm/yy`, or `dd.mm.yy`) and `title`.

- [ ] **Step 1: Write failing tests** in `ProtocolCheckScreenTests`. A helper `_draft()` inserts a draft with 2 rows (`meeting_date '01.12.26'`), `meeting_date='2026-12-01'`, and keeps a PDF via `A.keep_original_pdf`. Tests:
  - `test_screen_has_date_title_and_pdf`: GET review → contains `name="meeting_date"`, `name="title"`, and `/meetings/<id>/original`.
  - `test_saving_a_new_date_moves_the_protocol_and_every_row`: POST `meeting_date=07/12/26`, `action=save`, plus the row fields. Then `meetings.meeting_date == '2026-12-07'`, `date_confirmed == 1`, and every staged row `meeting_date == '07.12.26'`.
  - `test_saving_the_title`: POST `title=חדש` → `meetings.title == 'חדש'`.
  - `test_bad_date_saves_nothing`: POST `meeting_date=31/02/26` → the date is unchanged, and the response (follow redirects) contains `תאריך לא תקין`.
  - `test_original_pdf_is_served_inline`: GET `/meetings/<id>/original` → 200, `application/pdf`.
  - `test_missing_original_is_404_and_page_says_so`: set `original_path=NULL` → `/original` is 404; the review page contains `הקובץ המקורי כבר לא שמור`.
  - `test_published_protocol_is_not_changed`: status `published`; POST a new title → the title is unchanged.
  - `test_same_date_warning`: a second draft with the same site, kind and date → the review page contains `יש כבר פרוטוקול לאותו תאריך`.
  - `test_owner_cannot_open_original`: as `owner@test` → 403.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
  - **Header form fields:** date (prefilled `dd/mm/yy` from the meeting) and title, inside the same `<form>` as the rows.
  - **Saving the date:** on POST, when `meeting_date` is given and differs, run `_normalize_day`. If it is invalid, flash `תאריך לא תקין: לא נשמר דבר` and redirect without saving. Otherwise set every row's `meeting_date` and `meetings.meeting_date=parse_date(day)`, `date_confirmed=1`.
  - **Saving the title:** save `title` when given.
  - **Layout:** a two-column layout, the PDF `<iframe>` about 45% wide, collapsing on narrow screens to a link "פתיחת הקובץ המקורי". When the PDF is missing, show the note.
  - **Same-date warning:** list the other meetings with the same site, the same `kind_group`, and the same `meeting_date`.
  - **"מחק טיוטה":** a separate form posting `ids=<id>` to `site_drafts_delete`, with confirm.
  - **Renames:** page title "פתח ובדוק"; the drafts list link text becomes "פתח ובדוק".
- [ ] **Step 4: Run the file, expect PASS.**
- [ ] **Step 5: Commit** `Open-and-check screen: edit date and title, see the original PDF, delete the draft`.

### Task 3: "פתח ובדוק" on a held file

**Files:**
- Modify: `app.py`:
  - `mail_review_ingest`;
  - both held-file forms (the admin mail page ~7336 and the site protocols page ~8901).
- Test: `tests/test_protocol_check.py`

**Interfaces:**
- Consumes: the screen (Task 2).
- Produces: `mode=open` on `/admin/mail-review/<id>/ingest`. It acts as `keep_both`, then redirects to `meeting_review` of the first new draft. If no draft was made, it redirects back as today.

- [ ] **Step 1: Write failing tests** in `HeldFileOpenTests`:
  - `test_open_takes_the_file_in_and_lands_on_the_screen`: insert `mail_review` (status ממתין, site 1, a stored PDF via `_save_review`), with `extract_rows` monkeypatched to 1 dated row. POST `mode=open`, `kind=ביצוע` → 302 to `/meetings/<new>/review`, and the review status is `טופל`.
  - `test_open_with_date_options_uses_the_chosen_date`: `date_options` set; POST `mode=open`, `date=05.12.26` → the draft's `meeting_date == '2026-12-05'`.
  - `test_held_file_shows_open_button`: the site protocols page contains `value="open"`.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement:** accept `open` in the mode check, pass `keep_both` to `_ingest_pdf`, and redirect. Add `<button name="mode" value="open">פתח ובדוק</button>` first in both forms.
- [ ] **Step 4: Run the file, expect PASS.**
- [ ] **Step 5: Commit** `Held files: 'open and check' takes the file in and opens the screen`. **PR 1 ends here.**

### Task 4: One matching rule for publish and preview

**Files:**
- Modify: `app.py`, `publish_meeting` (lines ~779-825), and a new `match_row` and `row_preview`.
- Test: `tests/test_protocol_check.py`

**Interfaces:**
- Produces:
  - `match_row(site_id, kind, r, used, tasks=None) -> (task_row | None, parent_id | None)`. This is exactly publish's candidate → hits → parent logic, with `_head_of` applied. `tasks` is an optional preloaded list of the site's tasks.
  - `row_preview(meeting) -> (list[dict], history_only: bool)`, one dict per staged row:
    - `{"tag": "new"|"same"|"changed"|"sub"|"yellow"|"skip", "task": row|None, "parent": row|None, "diff": {field: (old, new)}}`;
    - the fields are `target`, `assignee`, `task`;
    - `history_only` is computed as publish does.

- [ ] **Step 1: Write failing tests** in `RowPreviewTests`. Publish a first protocol with tasks A (target 15.11.26, assignee "ספיר") and B. Then make a draft with:
  - A with target 30.11.26 → tag `changed`, `diff["target"] == ("15.11.26","30.11.26")`;
  - B unchanged → `same`;
  - a new text → `new`;
  - A again a second time → not `same`/`changed` on A's id (the `used` rule);
  - a flagged row → `yellow`.

  Also `test_preview_writes_nothing`: `total_changes` is the same before and after. And `test_publish_agrees_with_preview`: after `publish_meeting`, the task ids hit match the preview's `task` ids for `same`/`changed` rows.
- [ ] **Step 2: Run, expect FAIL** (`match_row` is not defined).
- [ ] **Step 3: Implement:** move the logic into `match_row`, and call it from `publish_meeting` with the same `used` set. Then `row_preview`. The wording diff uses `task_hygiene.exact_text`, and the assignee diff uses `frozenset(_words())`, as in publish.
- [ ] **Step 4: Run this file and `test_app.py`, `test_multi_match_subitem.py`, `test_subitems.py`, `test_kind_separation.py`; all PASS** (the 2 known errors aside).
- [ ] **Step 5: Commit** `Publishing's task matching as one function, and a read-only preview of each row`.

### Task 5: Tags and "השאר הקודם" on the screen

**Files:**
- Modify: `app.py`, the `meeting_review` template.
- Test: `tests/test_protocol_check.py`

**Interfaces:**
- Consumes: `row_preview` (Task 4).

- [ ] **Step 1: Write failing tests** in `ReviewTagsTests` (the Task 4 fixture): the review page contains:
  - `חדשה`, `ללא שינוי`, `השתנה`;
  - the old target `15.11.26` next to the row;
  - a `data-keep` button carrying the old value.

  With a history-only draft, it contains `פרוטוקול ישן`.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement:**
  - a tag chip per row;
  - for `changed`, a line per field: `היה: <old>` with a button `השאר הקודם` (`data-keep="<old>" data-for="<input name>"`, with a tiny script that sets the input's value);
  - for `sub`: `תת-משימה של: <parent text>`.
- [ ] **Step 4: Run the file, expect PASS.**
- [ ] **Step 5: Commit** `Open-and-check: per-row tags and 'keep the previous value'`. **PR 2 ends here.**
