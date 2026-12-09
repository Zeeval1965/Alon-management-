# "פתח ובדוק": one screen to check a protocol before it is published

## Why
A protocol that arrives today is handled blind.
- A file held for review ("נשמר לבדיקה") can only be taken in or ignored, without seeing it.
- A draft's rows can be edited ("בדיקה ופרסום"), but:
  - the file is not shown next to them;
  - the protocol date and its title cannot be changed there;
  - nothing says which rows change a task that already exists.

The owner wants to open the protocol, see its topics, and fix the relevant fields before publishing. The relevant fields are:
- the date;
- the protocol's title line;
- beside each task, when it changes something, the changed values.

## Goals
- One screen, "פתח ובדוק", per protocol draft:
  - **Header:** protocol date and title line, both editable.
  - **Side:** the original PDF.
  - **Main:** the rows.
- **One tag per row,** from the same matching rule publishing uses:
  - **חדשה**: no existing task matches; publishing creates a task.
  - **ללא שינוי**: matches a task, and target, assignee and wording are the same.
  - **השתנה**: matches a task, and the target, the assignee or the wording differs. The old value is shown beside the new one, with a "השאר הקודם" button per changed field that puts the old value back into the row.
  - **תת-משימה של…**: the row becomes a sub-task (as publishing would).
- Every row stays editable (number, topic, task, assignee, target, "לא משימה" = skip), as today.
- **Ways in:**
  - The draft list's "בדיקה ופרסום" link opens this screen. It replaces the current review page at the same address, `/meetings/<id>/review`.
  - A held file gets a "פתח ובדוק" button. It takes the file in as a draft (keep both), then opens the screen. When the file was held for a date conflict, it uses the file-name date; the date stays editable on the screen.
- **Buttons:** "שמירה", "אישור ופרסום" (as today), "מחק טיוטה".

## Non-goals
- Editing a protocol that is already published (dates of published protocols stay in "עריכת תאריכים וסוגים").
- Changing how publishing matches or updates tasks.
- Choosing the assignee from contacts, or linking a row by hand to a different task.

## Anti-goals
- The preview must never write anything: computing the tags only reads.
- The tags must not disagree with what publishing then does. Both use one matching function.

## Approaches (picked: A)
- **A, one new screen** that replaces "בדיקה ופרסום", with tags per row. *Picked by the owner*, because the per-task change marking is the heart of the request.
- **B, small additions to existing screens:** a file link, and date/title fields on the review page. It has no per-row comparison, so it misses the main ask.

## Decisions
- **Title line:**
  - New column `meetings.title`.
  - When a protocol is taken in, it is filled from the mail subject, else from the file name without ".pdf".
  - Shown on the protocols page (draft and published lists) in place of the file name when it is set, and on the protocol view.
- **Date:** editing the date on the screen sets `meetings.meeting_date` and every row's `meeting_date` (the same effect as choosing a date for a held file), and marks `date_confirmed=1`.
- **PDF:**
  - Served inline from `meetings.original_path` by a new route `/meetings/<id>/original`, for the same people who may open the review.
  - Originals are kept 365 days. When the file is gone, the side says "הקובץ המקורי כבר לא שמור" and the rows still work.
  - On a phone the PDF is a link, not a side pane.
- **Matching:**
  - The candidate-matching part of `publish_meeting` moves into one function, `match_row(site_id, kind, row, used, m_id)` → `(task or None, parent_id or None)`, used by both publishing and the preview.
  - The preview follows publish's per-day `used` bookkeeping, so tags agree row by row.
  - Yellow (flagged) rows get the tag "צהוב" and no comparison (publishing drops them unless released).
- **Change test:**
  - **Target:** text differs. Publishing updates it unless the protocol is older than the latest one, "history only".
  - **Assignee:** the word sets differ. This is the same test publishing uses.
  - **Wording:** `task_hygiene.exact_text` differs.
  - In a history-only protocol, the tag says "פרוטוקול ישן: לא ישנה משימות קיימות" instead of "השתנה".
- **Permissions:** unchanged from the current review page (the "protocols" section; saving and publishing need its write permission). "פתח ובדוק" on a held file has the same rule as "הקלט".

## Left to the builder
- Layout details (the side pane is about 45% wide on desktop, and the rows are cards on a phone).
- The wording of tags and notes, kept in the app's plain Hebrew.

## Delivery
- **PR 1:** the screen with title and date editing, the PDF, and "פתח ובדוק" on held files.
- **PR 2:** the row tags and "השאר הקודם", with `match_row` extracted.
