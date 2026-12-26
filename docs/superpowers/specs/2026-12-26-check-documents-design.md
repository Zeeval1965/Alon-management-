# Check documents (מסמכי בדיקה)

**Why.** A trade list often says one thing in its table and another on the item's sheet or in the plans. The question goes to
whoever issued it, with the proof beside it, and somebody has to follow the answer. The user picked (26.12.2026) one page of
all the site's documents, shown also on "היום"; a trial on carpentry of התבור 46 was made by hand first.

**What it does**
- Questions that open a task (`plan_issues`, size, quantity, height, one number on two sheets; not remarks about versions)
  become items of a check document of their plan, by themselves. An item belongs to `doc_id` + `key`, never to a task or an
  edition, which move. Remarks of the reader may be added by hand, and so may an item in the supervisor's own words.
- State is worked out, not kept: *לטיפול* until it is marked as sent, *נשלח* until every item is answered, corrected by a later
  edition or its task closed, then *נסגר*. A question that comes after sending opens a new document.
- Cuttings are made by themselves when a document is opened, by the item's code: the row of the table, the item's sheet, and
  the marks on the valid plans of the building, with a count of the marks. Any of them can be replaced by a frame put by hand
  over the plan, which is the way for files whose text is drawn as lines.
- The PDF is A4. Marking as sent keeps the very file. The application sends nothing by itself.
- The count of marks is a reading aid: it never settles a question.

**Approaches.** A page of all documents (picked) / inside the list's page only (no place that shows what waits). Cutting on the
server in a process with a memory ceiling, as the plan viewer does (chosen) / in the browser (a phone cannot hold an A0 sheet).

**Files.** `plan_cuts.py` find codes in a PDF and cut (child process) · `check_docs.py` data, screens, routes · `check_pdf.py`
the PDF · small hooks in `plan_docs.py`, `plan_screens.py`, `app.py`.

**Steps** (each with its tests): 1 finding and cutting · 2 records and states · 3 screens and "היום" · 4 frame by hand · 5 PDF, sent, answers.

**Expected trouble**: file gone or too heavy (the item stays, says so, and can be cut by hand) · server without memory (tried
again on the next look) · pages whose origin is not 0 or that are turned · code `04.1B` written `4.1B` · two people opening at once.
