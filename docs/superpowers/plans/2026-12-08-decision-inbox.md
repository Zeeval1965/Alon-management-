# Decision Inbox Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One screen per site, "תיבת החלטות", where every decision about open tasks is made, mostly in one click, and remembered names stop coming back.

**Architecture:** A new module `inbox.py` builds the three groups (pure functions over the DB, no Flask); `app.py` adds the site-scoped routes, the template, the nav item and the links from the old screens. Actions reuse the existing endpoints (`task_closure`, `task_triage`, `assign_task`) through the page's `data-ajax` forms; queue rows get site-scoped endpoints because their id carries no site.

**Tech Stack:** Flask, SQLite, Jinja in Python strings, vanilla JS, unittest, Playwright (manual browser check).

**Spec:** `docs/superpowers/specs/2026-12-08-decision-inbox-design.md`

## Global Constraints
- Hebrew UI, RTL. Words exactly as in the spec: "תיבת החלטות", "שורות חדשות שלא זוהו", "נעלמו מהפרוטוקול", "בלי אחראי", "קבל את כל ההצעות", "מהפרוטוקול", "הכול", "לא משימה", "זו הקיימת", "משימה חדשה".
- Who: `is_task_manager(me, site_id)` (site supervisor + admin) sees and acts on every group of their own site; `/admin/queue` stays admin-only.
- Nothing is erased: "לא משימה" on a recorded task sets status `בוטלה`; on a queue row sets `admin_queue.status='נסגר: לא משימה'`.
- Every POST form carries CSRF (the app injects it); JS-built FormData copies `csrf_token`.
- Three PRs into `deploy/render`, one per stage (Tasks 1-4, Task 5, Task 6).
- Test command: `APP_SECRET=t APP_DEV_EMAIL=owner@example.test python -m unittest discover -s tests -p "<file>"`; full suite baseline: only the 2 known errors (MultiUploadTests, ProtocolPicturesTests).

## Review Focus
1. Queue row of another site posted to this site's endpoint → 404, nothing changes (test in Task 2).
2. "קבל את כל ההצעות" when a row has no suggestion (no one matched) → that row is left untouched (test in Task 3).
3. Filter "מהפרוטוקול" with no protocol having open items → shows "הכול", no crash (test in Task 1).
4. Two people with the same first name and initial ("מאיר ק") → no green suggestion (test in Task 1).
5. A task in two groups (gone and without anyone) → shows once, in "נעלמו", with both tags (test in Task 1).

---

## Stage 1 (PR 1): the inbox

### Task 1: Building the groups — `inbox.py`

**Files:**
- Create: `inbox.py`
- Test: `tests/test_inbox.py`

**Interfaces:**
- Consumes (from `app.py`, passed in to keep `inbox.py` free of Flask): `db` connection; `queue_items(site_id)` = `app._queue_items`; `heading_tasks(site_id)` = `app.heading_tasks`; `looks_like_heading` from `protocol_parser`.
- Produces:
  - `build_inbox(db, site_id, meeting_id, queue_items, heading_tasks) -> dict` with keys `new`, `gone`, `who` (lists of row dicts), `meetings` (list of `{"id", "date", "open"}` newest first), `meeting_id` (int or None = all), `total` (int).
  - Row dict: `{"kind": "queue"|"heading"|"gone"|"who", "id": int (queue id or task id), "task_id": int|None, "date": "dd.mm.yy", "topic": str, "text": str, "hint": str, "suggest": {"action": str, "label": str, "value": str|None}|None, "tags": [str], "raw_name": str}`.
  - `suggest.action` values: `"same"` (queue → existing task), `"drop"` (queue → not a task), `"new"` (queue → new task), `"heading"` (recorded task → cancel), `"done"` (gone → בוצע), `"assign"` (who → `value` = contact id).
  - `default_meeting(db, site_id) -> int|None`: newest meeting of the site that has any open item in the three groups.
  - `match_contact(db, site_id, raw_name) -> int|None`: one contact id only when exactly one person matches (full name; or first name + last-name initial; or a unique first name); else None.

- [ ] **Step 1: Write the failing tests** in `tests/test_inbox.py` (class `InboxGroupsTests(AppTestCase)`), seeding a meeting `M` dated `2026-05-24` and an older one:
  - `test_groups_and_suggestions`: queue row with words of an existing task → `new[0]["suggest"]["action"] == "same"`; queue row "חריגים מאושרים" → `"drop"`; queue row unknown text → `"new"`; heading task "תכנון" → kind `"heading"`, action `"heading"`; closure pending task → in `gone`, action `"done"`; task without assignment, `assignee_text="ספיר"` and one contact ספיר לוי → in `who`, `suggest == {"action": "assign", "label": "ספיר לוי", "value": <id>}`.
  - `test_ambiguous_name_has_no_suggestion`: two contacts "מאיר קורן", "מאיר קליין", `assignee_text="מאיר ק..."` → `who[0]["suggest"] is None`.
  - `test_task_in_two_groups_shows_once`: a closure-pending task without assignment → appears only in `gone`, `tags == ["נעלמה", "בלי אחראי"]`.
  - `test_filter_by_meeting`: `meeting_id=M` → only rows whose meeting (queue `meeting_id`, closure `meeting_id`, task `last_meeting_id`) is M; `None` → all.
  - `test_default_meeting_none_when_nothing_open`: empty site → `default_meeting(...) is None`.

- [ ] **Step 2: Run** `... -p "test_inbox.py"` — Expected: FAIL, `ModuleNotFoundError: inbox`.

- [ ] **Step 3: Implement `inbox.py`.** Queue suggestion order: `looks_like_heading(text)` → drop; `found["sure"]` → same (hint `דומה ל־<date> "<text>" (<share>%)`); else new (hint `לא נמצאה משימה דומה`). "who" = open tasks (status not in בוצע/לידיעה/בוטלה) with no confirmed assignment (no row, or only `confirmed=0`); hint `בפרוטוקול: "<assignee_text>"`. Heading tasks excluded from `who`/`gone` (they are in `new`). `total` = sum of the three lists.

- [ ] **Step 4: Run** — Expected: 5 tests OK.

- [ ] **Step 5: Commit** `git add inbox.py tests/test_inbox.py && git commit -m "Decision inbox: build the three groups with a suggestion per row"`

### Task 2: Site-scoped actions for queue rows

**Files:**
- Modify: `app.py` — `admin_queue_complete` (≈3403): move the body to `_queue_complete(qid, site_id=None)`; new routes below it; `SECTION_OF` (≈2495).
- Test: `tests/test_inbox.py` (class `InboxQueueActionsTests`)

**Interfaces:**
- Produces routes (endpoint names matter for `SECTION_OF`, section `"tasks"`):
  - `POST /sites/<int:site_id>/inbox/queue/<int:qid>/<action>` → `inbox_queue_action`; `action` in `same|drop|new`. same → status `נסגר: קיימת כמשימה`; drop → `נסגר: לא משימה`; new → redirect to `inbox_queue_complete`. JSON reply `{"ok": true, "hide": true, "message": ...}` when `X-Requested-With: fetch`.
  - `GET|POST /sites/<int:site_id>/inbox/queue/<int:qid>/complete` → `inbox_queue_complete`, renders the same form as `admin_queue_complete`, back to the inbox.
- Both: 404 when `admin_queue.site_id != site_id` or status is not `פתוח`.

- [ ] **Step 1: Failing tests:** `test_supervisor_closes_a_queue_row_of_his_site` (sup@test, fetch header → 200 JSON, status changed); `test_queue_row_of_another_site_is_404` (row of site 2 posted under `/sites/1/...` → 404, status still `פתוח`); `test_new_opens_the_completion_form` (302 to `/sites/1/inbox/queue/<qid>/complete`; GET → 200 and contains the form); `test_consultant_cannot_act` (cons@test → 403/302, unchanged).
- [ ] **Step 2: Run** — Expected: FAIL (404 on unknown routes).
- [ ] **Step 3: Implement** the routes; `admin_queue_complete` keeps its admin check and calls `_queue_complete(qid)`; the inbox route checks `is_task_manager` and calls `_queue_complete(qid, site_id)`, whose `next` defaults to the inbox.
- [ ] **Step 4: Run** — Expected: OK. Also run `test_queue_complete.py`, `test_queue_existing.py` — OK.
- [ ] **Step 5: Commit** `"Decision inbox: site-scoped actions for queue rows"`

### Task 3: "Accept all suggestions"

**Files:**
- Modify: `app.py` (new route next to Task 2's)
- Test: `tests/test_inbox.py` (class `InboxAcceptAllTests`)

**Interfaces:**
- Consumes: `build_inbox`, Task 2's status words, `log_task_status`.
- Produces: `POST /sites/<int:site_id>/inbox/accept` → `inbox_accept`; form: `group` in `new|gone|who`, `meeting` (id or `all`), repeated `row` = `"<kind>:<id>"` (the rows shown when the page was drawn). Applies each row's suggestion only if it is still open and still has one; `new` suggestions are skipped (they need the form). Flash: `"בוצעו N החלטות."` Redirect to the inbox with the same `meeting`.

- [ ] **Step 1: Failing tests:** `test_accept_all_applies_only_rows_with_a_suggestion` (who group with one matched and one ambiguous → matched gets confirmed assignment, ambiguous unchanged); `test_accept_all_gone_closes_as_done` (status בוצע, pending row deleted, log `"נסגרה לאחר היעלמה מפרוטוקול מלא"`); `test_accept_all_ignores_rows_of_another_site`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.** assign = insert `task_assignments(confirmed=1)` (as `assign_task` does) ; heading → `בוטלה` + log `"כותרת בפרוטוקול, לא משימה"`; done → as `closure_bulk` approve.
- [ ] **Step 4: Run** — OK.
- [ ] **Step 5: Commit** `"Decision inbox: accept all suggestions of a group"`

### Task 4: The page, the nav item and the links

**Files:**
- Modify: `app.py` — new route `site_inbox`; `SIDE_SITE_ITEMS` (≈5501) add `("משימות", "תיבת החלטות", "site_inbox", "tasks")` after לוח בקרה, with the count badge; `SITE_HUB` "מחכה להחלטה" first item; `site_warnings` and `admin_queue` pages get a top note linking to the inbox; the protocols intake row (`INTAKE_QUEUE_TPL`) of a done job links "<N> החלטות מהפרוטוקול הזה ← לתיבת ההחלטות".
- Test: `tests/test_inbox.py` (class `InboxPageTests`)

**Interfaces:**
- Produces: `GET /sites/<int:site_id>/inbox?meeting=<id|all>` → `site_inbox`; `inbox_count(site_id) -> int` (total, all meetings) for the badge.
- Row buttons (forms with `data-ajax`, row `data-row`): gone → `task_closure` approve/keep + info menu (reuse the `info_buttons` macro from `site_warnings`, moved to a module constant `INFO_BUTTONS_MACRO`); who → suggestion button posts `assign_task` with `contact_id`; "אחר ▾" = select starting with `בחר…` (empty value, `required`); heading → `task_triage` `action=delete`, "השאר כמשימה" → Task 5 (hidden until then); queue → Task 2 routes.
- "קבל את כל ההצעות": confirm text built from the rows: `"<a> יקושרו לקיימות, <b> יבוטלו ככותרת, <c> ייסגרו כבוצע, <d> ישויכו"` (only non-zero parts).

- [ ] **Step 1: Failing tests:** `test_page_shows_three_groups_with_counts`; `test_default_is_latest_protocol_and_all_is_offered` (both labels present, `מהפרוטוקול 24.05.26` selected); `test_nav_has_the_inbox_with_count` (site page contains `תיבת החלטות` and the number); `test_supervisor_sees_new_rows_group` (sup@test sees queue rows of site 1 only); `test_warnings_page_links_to_inbox`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** the template following the approved mockup (`scratchpad/mock/a.html` look: sticky top bar with segmented filter, progress bar `טופלו X מתוך Y`, sections with colored tags `t-new/t-gone/t-who`, one line per row, phone: buttons under the text). JS: on `row-gone` update group counts, the total and the bar; remove an empty group.
- [ ] **Step 4: Run** the file, then the full suite — only the 2 known errors.
- [ ] **Step 5: Browser check** on the local copy (desktop + iPhone 13): one action per group, accept-all with its confirm, filter switch; screenshots sent to the user.
- [ ] **Step 6: Commit, push, PR** "תיבת החלטות: מסך אחד לכל ההחלטות על משימות פתוחות".

## Stage 2 (PR 2): the details panel

### Task 5: Panel

**Files:** Modify `app.py` (route + template part); Test `tests/test_inbox_panel.py`.

**Interfaces:**
- Produces: `GET /sites/<int:site_id>/inbox/task/<int:task_id>` → `inbox_task_panel` returns an HTML fragment (task text, topic, date, history from `task_occurrences` newest first: date + text + target, assignee select with `remember` checkbox checked, status buttons via `task_status`, target buttons via `task_target` `in_days` 7/14/30 and a date input, info menu, cancel via `task_triage delete`). For a queue row: `GET /sites/<int:site_id>/inbox/queue/<int:qid>` → the completion form of Task 2 as a fragment.
- `POST /sites/<int:site_id>/inbox/task/<int:task_id>/keep` → `inbox_keep_task`: sets `tasks.not_heading=1` (new column, migration) so `heading_tasks` skips it.

- [ ] Step 1: failing tests: fragment contains history rows in order; other site's task → 404; keep → task no longer in `heading_tasks`.
- [ ] Step 2: run — FAIL. Step 3: implement; JS opens the fragment in a side drawer (desktop, 420px, left) / bottom sheet (≤640px); saving reloads the row's group counts. Step 4: run — OK; full suite. Step 5: browser check, commit, PR.

## Stage 3 (PR 3): remembered names

### Task 6: Name memory

**Files:** Modify `app.py` (schema, `suggest_assignees` ≈4093, `assign_task`, inbox assign paths, site management page); `inbox.py` (`match_contact` checks aliases first); Test `tests/test_name_aliases.py`.

**Interfaces:**
- Table `name_aliases(id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL, raw TEXT NOT NULL, contact_id INTEGER NOT NULL, UNIQUE(site_id, raw))`; `raw` = `normalize_alias(text) -> str` (strip, collapse spaces, drop trailing dots).
- `remember_alias(site_id, raw_text, contact_id) -> None`; called from `assign_task` and inbox accept when the form's `remember` is on (default on in the inbox).
- `suggest_assignees` checks `name_aliases` first: a hit links `confirmed=1` and stops.
- Site management: "שמות שנזכרו" list with delete (`POST /sites/<id>/aliases/<alias_id>/delete` → `site_alias_delete`, section `"tasks"`).

- [ ] Step 1: failing tests: assign with remember → alias row; next task with the same text → assigned confirmed by `suggest_assignees`; deleted alias → no longer applied; alias of another site never applies.
- [ ] Step 2: run — FAIL. Step 3: implement. Step 4: run — OK; full suite. Step 5: commit, PR.
