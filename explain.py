"""A small question mark beside what the system worked out or guessed (the user, 1.1.2027): a press opens a short window with
three lines, what it is, by what it is worked out, and what it does not show. Not for what was typed in or read as it is."""
from flask import g, has_request_context
from markupsafe import Markup

core = None
ASSETS = Markup("""<style>
.xq{display:inline-flex;align-items:center;justify-content:center;position:relative;flex:none;width:1.5rem;height:1.5rem;min-height:0;padding:0;margin:0 2px;border:1.5px solid #5B7C99;border-radius:50%;background:#fff;color:#21557F;font-size:.875rem;font-weight:700;line-height:1;cursor:pointer;vertical-align:middle}
.xq::after{content:"";position:absolute;inset:-11px}.xq:hover{background:#E3EDF7}
.xh{display:flex;align-items:center;gap:6px}
#xq-d{border:0;border-radius:14px;padding:18px;width:min(26rem,calc(100vw - 32px));box-sizing:border-box;color:var(--ink);box-shadow:0 12px 40px #0005;text-align:start}#xq-d::backdrop{background:#0F2E4680}
#xq-d h2{margin:0 0 10px;font-size:1.125rem}#xq-d dt{font-weight:700;font-size:.875rem;color:#21557F}#xq-d dd{margin:0 0 10px;line-height:1.5}#xq-d dl{margin:0}#xq-d button{width:100%;min-height:44px}
</style><script>
document.addEventListener("click",function(e){var b=e.target.closest(".xq");if(!b)return;e.preventDefault();
var d=document.getElementById("xq-d");if(!d){d=document.createElement("dialog");d.id="xq-d";d.setAttribute("aria-labelledby","xq-t");
d.innerHTML='<h2 id="xq-t"></h2><dl><dt>מה זה</dt><dd></dd><dt>לפי מה</dt><dd></dd><dt>שים לב</dt><dd></dd></dl><button type="button">הבנתי</button>';
d.addEventListener("click",function(v){if(v.target===d||v.target.tagName==="BUTTON")d.close()});document.body.appendChild(d)}
d.querySelector("h2").textContent=b.dataset.t;var x=d.querySelectorAll("dd");x[0].textContent=b.dataset.a;x[1].textContent=b.dataset.b;x[2].textContent=b.dataset.c;d.showModal()});
</script>""")


def register(app, module):
    global core
    core = module
    app.jinja_env.globals["explain"] = explain


def _month(site_id):
    hist = core.approved_history(site_id)
    return "{1}/{0}".format(*hist["invoices"][-1][1].split("-")) if hist else ""


def texts(key, site_id):
    """(title, what it is, by what, what to keep in mind): each a sentence or two."""
    if key == "stage":
        plan = core.db().execute("SELECT 1 FROM schedule_acts WHERE site_id=? LIMIT 1", (site_id,)).fetchone()
        return ("שלבי הביצוע", "הקומה שבביצוע, הקומה הבאה, והסעיפים שכדאי לבדוק לפני שהעבודה מתחילה.",
                f"חשבון {_month(site_id)}{' ולוח הזמנים' if plan else ''}. האחוז הוא מה ששולם על השלד בקומה.",
                "עבודה שנעשתה אחרי החשבון לא נראית כאן, וסעיף שלא זוהה לו שלב לא נספר.")
    if key == "position":
        pos = core.schedule_position(site_id)
        if pos and pos.get("base"):
            return ("המצב מול לוח הזמנים", "בכמה חודשים השלד מפגר.",
                    f"הקומה הראשונה שעוד לא נוצקה, מול המועד שלה לפי {pos['base']}.",
                    "נקבע לפי הבניין שמפגר יותר. קומה נחשבת יצוקה רק אם זה עודכן במערכת או שולם במלואו.")
        return ("המצב מול לוח הזמנים", "בכמה חודשים הפרויקט מקדים או מפגר.",
                f"מה ששולם עד חשבון {pos['month'] if pos else _month(site_id)}, מול מה שהיה צריך להתבצע לפי הלוח.",
                "זה מצב הפרויקט כולו, ופרק בודד יכול לפגר. מקדמות ועבודות נוספות לא נספרות.")
    if key == "forecast":
        return ("צפוי להיתקע בישיבה הבאה", "הנושאים שכנראה יישארו פתוחים גם בישיבה הבאה.",
                "משימות שחוזרות מפרוטוקול לפרוטוקול, יעדים שעברו או נדחו, ומצב העבודה לפי החשבונות.",
                "זו הערכה ולא קביעה. מוצגים רק הנושאים הבולטים.")
    return ("התהליכים הבאים", "העבודות שצפויות להתחיל אחרי מה שבביצוע עכשיו.",
            "הקומה הבאה בשלד, ופרקים שעוד לא שולמו ובאים בלוח אחרי פרק שכבר שולם.",
            "הסדר הוא לפי לוח הזמנים. אם הסדר בשטח השתנה, זה לא נראה כאן.")


def explain(key, site_id):
    """The question mark itself. The window and its script come once in a page, with the first of them."""
    t, a, b, c = texts(key, site_id)
    first = not (has_request_context() and g.get("_explain"))
    if has_request_context():
        g._explain = True
    return (ASSETS if first else Markup("")) + Markup(
        '<button type="button" class="xq" aria-haspopup="dialog" aria-label="הסבר: {0}" data-t="{0}" data-a="{1}" data-b="{2}" data-c="{3}">?</button>').format(t, a, b, c)
