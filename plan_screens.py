"""The screens of the plan register (plan_docs): the site's plans floor by floor, a plan's card with its editions, the check of
a file's fields, uploading, and the settings. Routes are added to the application by plan_docs.register."""
import json
import os
import re

from flask import Response, abort, flash, jsonify, redirect, render_template_string, request, send_from_directory, url_for

import drive_storage
import bar_news
import drive_keep
import plan_docs as P
import plan_intake as I
import plan_reader
import plan_rules as R
import plan_view as V

CSS = """<style>
.pl{max-width:80rem;margin:0 auto}.pl h2{font-size:1.25rem;margin:1.4rem 0 .5rem}
.pl-top{display:flex;flex-wrap:wrap;gap:.6rem;align-items:center;margin-bottom:1rem}.pl-top .sp{margin-inline-start:auto}
.pl-seg{display:flex;flex-wrap:wrap;border:1px solid var(--gray-line);border-radius:12px;overflow:hidden;background:#fff}
.pl-seg a{padding:.6rem 1rem;min-height:44px;box-sizing:border-box;color:var(--ink);text-decoration:none}.pl-seg a[aria-current]{background:var(--graphite);color:#fff}
.pl-tabs{width:fit-content;margin-bottom:1rem}.pl-tabs[hidden],.pl-tab[hidden]{display:none}.pill.just{background:#D92D20;color:#fff}.pl-p.just{background:#FFF1EF}
.pl-box.pl-ask{background:#FFF6E5;border:2px solid #D9730D}.pl-ask h2{color:#6E3900}
.pl-parts{margin-bottom:1rem}.pl-parts a{flex:1;text-align:center;font-weight:700;white-space:nowrap}
.pl-pick{display:flex;flex-wrap:wrap;gap:.5rem;margin-bottom:1rem}.pl-pick a{display:inline-flex;gap:.4rem;align-items:center;min-height:44px;box-sizing:border-box;padding:.3rem .9rem;border:1px solid var(--gray-line);border-radius:99px;background:#fff;color:var(--ink);text-decoration:none}.pl-pick a[aria-current]{background:#E1EDF8;border-color:var(--graphite);font-weight:700}
.pl-card{display:flex;gap:.8rem;align-items:center;margin-bottom:.7rem}.pl-card .g{flex:1;min-width:0;overflow-wrap:anywhere}.pl-card .why{display:flex;flex-wrap:wrap;gap:.35rem;margin-top:.45rem}.pl-card .btn{white-space:nowrap}
.pl-links{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,18rem),1fr));gap:.7rem}.pl-links a{text-decoration:none;color:var(--ink);margin:0}.pl-links small{display:block;color:#4A5260}.pl-links{margin-bottom:1rem}
.pl-do{display:flex;flex-wrap:wrap;gap:.7rem;margin-bottom:1rem}
.pl-do a{flex:1 1 13rem;border-radius:14px;padding:.75rem 1rem;text-decoration:none;color:var(--ink);background:#fff;border:1px solid var(--line);display:flex;align-items:baseline;gap:.6rem;min-height:44px;box-sizing:border-box}
.pl-do strong{font-size:1.625rem;line-height:1}.pl-do a[aria-current]{outline:3px solid var(--graphite)}
.pl .check{background:#FDECEA;color:#912018;border-color:#F6C9C4}.pl .wait{background:#FFF0DC;color:#8A4700;border-color:#F3D6AE}.pl .new{background:#DDF6F2;color:#0A564C;border-color:#B5E5DD}
.pl .ok{background:#EEF3F8;color:#33485A}
.pl-air{padding-inline:.8rem}.pl-soil{background:#E4D9CB;border-top:5px solid #7B6A55;border-radius:0 0 14px 14px;padding:0 .8rem .8rem}
.pl-fl{display:grid;grid-template-columns:12.5rem minmax(0,1fr);background:#fff;border:2px solid var(--graphite);border-top:0}
.pl-air .pl-fl:first-child{border-top:2px solid var(--graphite)}.pl-fl.roof{margin-inline:10%}.pl-air .pl-fl.roof+.pl-fl{border-top:2px solid var(--graphite)}
.pl-fl .nm{display:block;padding:.6rem .8rem;border-inline-end:1px solid var(--line)}
.pl-fl .nm b{display:block;font-size:1.0625rem}.pl-fl .nm span{display:block;color:#33485A;font-size:.9375rem}.pl-fl .nm small{color:#4A5260;font-size:.8125rem}
.pl-fl .nm bdi{font-weight:600;unicode-bidi:isolate}
.pl-set{display:flex;flex-wrap:wrap;gap:.6rem}
.pl-rows{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,23rem),1fr));align-content:start;background:#fff}.pl-set.pl-rows{gap:0;border:1px solid var(--gray-line);border-radius:12px;overflow:hidden}
.pl-p{--c:#46515E;--l:#ECEFF3;display:flex;min-width:0;min-height:3rem;border-bottom:1px solid #E1E9F0;color:var(--ink);line-height:1.35}
.pl-p .tr{flex:0 0 5.6rem;box-sizing:border-box;display:grid;place-items:center;text-align:center;padding:.2rem;background:var(--l);color:var(--c);font-weight:700;font-size:.8125rem;border-inline-start:.3rem solid var(--c)}
.pl-p.t0{--c:#0F2E46;--l:#E1EAF2}.pl-p.t1{--c:#6B4A2B;--l:#F1E9E0}.pl-p.t2{--c:#175E93;--l:#E1EFF9}.pl-p.t3{--c:#7A5200;--l:#FBEFCF}.pl-p.t4{--c:#0A6358;--l:#DDF3EF}
.pl-p .mid{flex:1;min-width:0}.pl-p .op{display:block;padding:.4rem .6rem;color:inherit;text-decoration:none}.pl-p .op:hover b{text-decoration:underline}.pl-p .more{flex:0 0 2.75rem;display:grid;place-items:center;border-inline-start:1px solid #E1E9F0;font-size:1.3rem;text-decoration:none;color:var(--brand-dark)}
.pl-p:hover{background:#F7FAFC}.pl-p b{display:block;font-weight:600;overflow-wrap:anywhere}.pl-p small{color:#4A5260;font-size:.875rem}.pl-p .pill{padding:.05rem .5rem;font-size:.8125rem}.pl-p .mark{padding:0 .6rem .3rem}.pl-p .qs{display:inline-block;padding:.2rem .6rem .5rem;text-decoration:none}.pl .mark summary{font-weight:400}.mark ul{font-size:.9rem}.key{display:grid;grid-template-columns:repeat(auto-fit,minmax(15rem,1fr));gap:.4rem 1.5rem}.key h3{margin:.4rem 0;font-size:1rem}.key dl{display:grid;grid-template-columns:3.2rem minmax(0,1fr);gap:.3rem .6rem;margin:0}.key dt{font-weight:700}.key dd{margin:0}
.pl-long,.pl-warn{overflow-wrap:anywhere}.pl-warn{background:#FDECEA;color:#8E1B14;border-radius:.6rem;padding:.7rem .9rem}.pl-box{background:#fff;border:1px solid var(--line);border-radius:14px;padding:1rem 1.2rem;margin-bottom:1rem}.pl-box h2:first-child,.pl-box h3:first-child{margin-top:0}
.pl-row{display:flex;flex-wrap:wrap;gap:.5rem .9rem;align-items:center;padding:.65rem 0;border-top:1px solid #EEF0F3}.pl-row:first-of-type{border-top:0}.pl-row .g{flex:1 1 16rem;min-width:0;overflow-wrap:anywhere}
.in-num{font-size:1.0625rem;margin:0 0 .5rem}.in-num em{font-style:normal}.in-num strong{font-size:2.25rem;line-height:1}.in-num{display:flex;flex-wrap:wrap;align-items:baseline;gap:.4rem}.in-num span{margin-inline-start:auto;font-weight:700;font-size:1.25rem}
.in-bar{display:block;height:.6rem;border-radius:99px;background:#E1E9F0;overflow:hidden}.in-bar.big{height:1.1rem;margin-bottom:1rem}.in-bar i{display:block;height:100%;background:#1B8A7D;border-radius:99px}
.in-mini{display:block;text-decoration:none;color:var(--ink)}.in-mini .in-bar{margin-top:.5rem}.in-warn{background:#FFF0DC;color:#6E3900;border-radius:10px;padding:.6rem .8rem}
.in-tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(9rem,1fr));gap:.7rem;margin-bottom:1rem}.in-tiles>*{border:1px solid var(--line);border-radius:14px;padding:.75rem 1rem;color:var(--ink);text-decoration:none}.in-tiles strong{display:block;font-size:1.625rem;line-height:1.2}
.in-row{display:grid;grid-template-columns:9rem minmax(0,1fr) auto;gap:.8rem;align-items:center;padding:.4rem 0}.in-row b{font-size:.875rem}
.pl-row form,.pl-acts form{margin:0;display:flex;flex-wrap:wrap;gap:.5rem}.pl-acts{display:flex;flex-wrap:wrap;gap:.6rem;margin-top:.8rem}
.pl-form{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,14rem),1fr));gap:.8rem 1rem}.pl-form label{display:flex;flex-direction:column;gap:.25rem;font-size:.875rem;color:#33485A}
.pl-form input,.pl-form select{width:100%;box-sizing:border-box;min-height:44px}.pl-form .miss input,.pl-form .miss select{border-color:#D9730D;background:#FFF8EE}
.pl-facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(10rem,1fr));gap:.7rem 1.2rem;margin:0}.pl-facts dt{color:#4A5260;font-size:.8125rem}.pl-facts dd{margin:0;font-weight:600;overflow-wrap:anywhere}
.pl ul{margin:.3rem 0;padding-inline-start:1.2rem}.pl li{margin-bottom:.3rem}.pl details summary{cursor:pointer;min-height:44px;display:flex;align-items:center;font-weight:600}
.pl-row .pl-say{flex:1 1 18rem}.pl-say input{flex:1 1 9rem;min-width:0;min-height:44px;box-sizing:border-box}.pl del{color:#912018}.pl ins{color:#0A564C;text-decoration:none;font-weight:600}
@media(max-width:700px){.pl-row .g{flex-basis:60%}.in-row{grid-template-columns:1fr auto;gap:.2rem .8rem}.in-row .in-bar{grid-column:1/-1;grid-row:2}.in-tiles{grid-template-columns:1fr 1fr}.pl-fl{grid-template-columns:minmax(0,1fr)}.pl-fl .nm{border:0;padding-bottom:0;display:flex;flex-wrap:wrap;gap:0 .8rem;align-items:baseline}.pl-fl .nm b{flex-basis:100%}.pl-fl.roof{margin-inline:0}.pl-air,.pl-soil{padding-inline:0}.pl-fl .nm{padding-bottom:.4rem;background:#F5F8FB}}
</style>"""

# "it is right": the mark goes away at once, with the page where it was. Without scripts the form is sent as any other
FINE_JS = """<script>document.addEventListener('submit',function(ev){var f=ev.target;if(!f.classList.contains('fine')||f.dataset.go)return;ev.preventDefault();var b=f.querySelector('button'),d=new FormData();d.append('action','fine');d.append('quiet','1');b.disabled=true;
fetch(f.getAttribute('action'),{method:'POST',body:d,credentials:'same-origin'}).then(function(r){if(!r.ok||r.redirected)throw 0;var m=f.closest('.mark');if(m)m.remove();else location.reload()}).catch(function(){b.disabled=false;f.dataset.go=1;b.click()})})</script>"""

MACROS = """
{% macro notes_of(rows) %}{% for i in rows %}<div class="pl-row"><span class="g">{{ i['text'] }}{% if i['for_order'] and i['status'] == 'note' %} <span class="pill wait">לברר לפני הזמנה</span>{% endif %}<br><small class="note">{{ 'מהדורה ' ~ i['edition'] if i['edition'] }}{% if i['decided_at'] %}{{ ' · ' if i['edition'] }}<b>אושר{{ ' על ידי ' ~ i['decided_by'] if i['decided_by'] }}, {{ i['decided_at'][:10]|ddmmyy }}</b>{% if i['decision'] %} · {{ i['decision'] }}{% endif %}{% elif i['status'] == 'fixed' %}{{ ' · ' if i['edition'] }}לא מופיע יותר{{ ' במהדורה ' ~ i['fixed_in'] if i['fixed_in'] }}{% else %}{{ ' · ' if i['edition'] }}מחכה לאישור מפקח{% endif %}</small></span>
{% if manage and i['status'] == 'note' %}<form class="pl-say" method="post" action="{{ url_for('plan_note_approve', edition_id=i['edition_id'], issue_id=i['id']) }}"><input type="hidden" name="back" value="{{ 'list' if show is defined else '' }}"><input name="decision" maxlength="300" aria-label="מה הוחלט" placeholder="מה הוחלט (לא חובה)"><button class="primary">אישור</button></form>{% endif %}</div>{% endfor %}{% endmacro %}
{% macro mark(p) %}{% set list = asks(p) %}{% if list %}<details class="mark"><summary><span class="pill check">{{ 'סוגיה אחת לבדיקה' if list|length == 1 else list|length ~ ' סוגיות לבדיקה' }}</span></summary><ul>{% for x in list %}<li>{{ x }}</li>{% endfor %}</ul><form class="fine" method="post" action="{{ url_for('plan_decide', edition_id=p.latest['id']) }}"><button name="action" value="fine">תקין, להוריד את הסימון</button></form></details>{% endif %}{% endmacro %}
{% macro pills(p, marks=True) %}{% if p.id in (new_docs or ()) %}<span class="pill just">חדש</span> {% endif %}{% if p.to_approve %}<span class="pill wait">{{ 'הערה לאישור מפקח' if p.to_approve|length == 1 else p.to_approve|length ~ ' הערות לאישור מפקח' }}</span> {% endif %}{% if not marks %}{% elif p.issues %}<span class="pill check">{{ 'סוגיה אחת לבדיקה' if p.issues|length == 1 else p.issues|length ~ ' סוגיות לבדיקה' }}</span> {% elif asks(p) %}<span class="pill check">יש מה לבדוק</span> {% endif %}{% if p.review and manage %}<span class="pill check">לבדיקה</span> {% endif %}{% if p.wait %}<span class="pill wait">{{ 'מהדורה ' ~ p.wait[-1]['edition'] ~ ' ' if p.wait[-1]['edition'] and p.current }}מחכה לאישור</span> {% endif %}{% if p.recheck %}<span class="pill check">לבדוק התאמה</span> {% endif %}{% if p.fresh %}<span class="pill new">התחלפה השבוע</span>{% endif %}{% endmacro %}
{% macro chip(p) %}<div id="p-{{ p.id }}" class="pl-p t{{ first_trades.index(p.discipline) if p.discipline in first_trades else 'x' }}{{ ' just' if p.id in (new_docs or ()) }}"><span class="tr">{{ p.discipline }}</span><div class="mid"><a class="op" href="{{ url_for('plan_open', edition_id=p.show['id']) }}" title="הורדת השרטוט"><b>{{ p.title }}</b><small>{% for x in p.about %}{{ ' · ' if not loop.first }}<bdi>{{ x }}</bdi>{% endfor %}</small> {{ pills(p, not manage) }}</a>{% if manage %}{{ mark(p) }}{% endif %}{% if (left or {}).get(p.id) %}<a class="qs" href="{{ url_for('plan_doc_view', doc_id=p.id) }}"><span class="pill check">{{ 'שאלה אחת לבירור' if left[p.id] == 1 else left[p.id] ~ ' שאלות לבירור' }}</span></a>{% endif %}</div><a class="more" href="{{ url_for('plan_doc_view', doc_id=p.id) }}" aria-label="פרטים וגרסאות של {{ p.title }}" title="פרטים וגרסאות">⋯</a></div>{% endmacro %}
{% macro key_of(x, open=False) %}<section class="pl-box"><details{{ ' open' if open }}><summary>מקרא למספרי התוכניות, {{ x.discipline }}</summary><div class="key">{% for g in x.groups %}<div><h3>{{ g.title }}</h3><dl>{% for r in g.rows %}<dt><bdi dir="ltr">{{ r.code }}</bdi></dt><dd>{{ r.words }}</dd>{% endfor %}</dl></div>{% endfor %}</div><p class="note">מתוך <a href="{{ url_for('plan_doc_view', doc_id=x.doc_id) }}">אינדקס התוכניות של היועץ</a></p></details></section>{% endmacro %}
{% macro floor(r) %}<div class="pl-fl{{ ' roof' if r.key == 'roof' }}" id="fl-{{ r.key or loop_no }}"><span class="nm"><b>{% if r.name %}{{ r.name }}{% else %}מפלס <bdi dir="ltr">{{ r.level }}</bdi>{% endif %}</b>{% if r.level %}{% if r.name %}<span>מפלס <bdi dir="ltr">{{ r.level }}</bdi></span>{% endif %}{% if r.abs %}<span title="{{ r.abs_from }}"><bdi dir="ltr">{{ r.abs }}</bdi> מעל פני הים</span>{% else %}<small>גובה מעל פני הים לא כתוב בתוכנית</small>{% endif %}{% endif %}</span>
<div class="pl-rows">{% for p in r.plans %}{{ chip(p) }}{% endfor %}</div></div>{% endmacro %}
"""

PLANS_TPL = CSS + MACROS + """<div class="pl">
{% macro keys_and_index() %}{% for x in index_notes %}<a class="pl-box in-mini" href="{{ url_for('plan_doc_view', doc_id=x.doc_id) }}"><b>אינדקס {{ x.discipline }}: {{ x.have }} מתוך {{ x.n }} תוכניות נמצאות כאן</b>{% if x.missing or x.old %}<br>{% if x.missing %}{{ 'אחת חסרה' if x.missing == 1 else x.missing ~ ' חסרות' }}{% endif %}{% if x.old %}{{ ', ' if x.missing }}{{ 'אחת לא מעודכנת' if x.old == 1 else x.old ~ ' לא מעודכנות' }}{% endif %}{% endif %}</a>{% endfor %}
{% for x in keys %}{{ key_of(x, trade == x.discipline) }}{% endfor %}
{% endmacro %}
{% if parts %}<nav class="pl-seg pl-parts" aria-label="חלקי הדף">{% for k, name in parts %}<a href="{{ url_for('plans_view', site_id=s['id'], part=k) }}"{% if k == part %} aria-current="page"{% endif %}>{{ name }}{% if k == 'do' and todo %} <span class="navcnt">{{ todo }}</span>{% endif %}</a>{% endfor %}</nav>{% endif %}
{% if reading and not (intake and intake.left > 5) %}<p class="pl-box" role="status" id="pl-read">{{ 'קובץ אחד בקריאה' if reading == 1 else reading ~ ' קבצים בקריאה' }}. הדף יתעדכן לבד.{% if intake and intake.paused %}<br><small>{{ 'הקריאה נעצרה כי נגמרה היתרה בחשבון Anthropic' if intake.paused_why == 'credit' else 'הקריאה נעצרה כי המפתח של שירות הקריאה לא מתקבל' if intake.paused_why == 'key' else 'הקריאה בהפסקה' }}. ננסה שוב אחרי {{ intake.paused.strftime('%H:%M') }}</small>{% endif %}{% for x in (intake.slow if intake else []) %}<br><small><bdi>{{ x.name }}</bdi>: {{ x.why }}</small>{% endfor %}</p>
<script>(function(){function t(){fetch({{ url_for('plans_reading', site_id=s['id'])|tojson }},{credentials:'same-origin'}).then(function(r){return r.json()}).then(function(d){if(d.n<{{ reading }}||d.slow>{{ intake.slow|length if intake else 0 }}&&{{ 'true' if manage else 'false' }})location.reload();else setTimeout(t,6000)}).catch(function(){setTimeout(t,20000)})}setTimeout(t,5000)})();</script>{% endif %}
{% macro waits(rows, on) %}<form method="post" action="{{ url_for('plans_approve', site_id=s['id']) }}">
{% for e in rows %}<div class="pl-row">{% if manage %}<input type="checkbox" name="edition" value="{{ e.id }}"{{ ' checked' if on }} aria-label="{{ e.title }}">{% endif %}<span class="g"><a href="{{ e.url }}"><b>{{ e.title }}</b></a>{% if e.id in new_ids %} <span class="pill just">חדש</span>{% endif %}<br><small class="note">{{ e.sub }}</small>{% if manage and e.doubts %}<br><small><b>{{ e.doubts|join(' · ') }}</b></small>{% endif %}{% for x in e.asks %}<br><small><span class="pill check">סוגיה לבדיקה</span> {{ x }}</small>{% endfor %}</span><a href="{{ e.file }}">הורדת התוכנית</a>{% if manage and not on %}<a class="btn" href="{{ url_for('plan_review', edition_id=e.id) }}">תיקון פרטים</a>{% endif %}</div>{% endfor %}
{% if manage %}<div class="pl-acts"><button class="{{ 'primary' if on }}">אישור המסומנות</button></div>{% endif %}</form>{% endmacro %}
{% if part == 'do' %}
<div class="pl-top">{% if views|length > 1 %}<nav class="pl-seg" aria-label="בניין">{% for x in ([every] if part == 'do' else []) + views %}<a href="{{ url_for('plans_view', site_id=s['id'], b=x['id'], show=show or None, part=part if parts else None) }}"{% if x['id'] == b['id'] %} aria-current="page"{% endif %}>{{ x['name'] }}</a>{% endfor %}</nav>{% endif %}</div>
<nav class="pl-pick" aria-label="מה לטפל">{% for k, name in (('', 'הכול'), ('ask', 'שאלות לבירור'), ('note', 'הערות לאישור מפקח'), ('wait', 'מחכות לאישור'), ('check', 'קבצים לבדיקת פרטים'), ('gone', 'הקובץ ירד מהתיקייה')) if not k or counts[k] or k == show or k == 'ask' and asked_ever %}<a href="{{ url_for('plans_view', site_id=s['id'], b=b['id'] or None, show=k or None, part='do') }}"{% if show == k %} aria-current="true"{% endif %}>{{ name }} <b>{{ counts[k] if k else cards|length }}</b></a>{% endfor %}</nav>
{% if not show %}{% for c in cards %}<div class="pl-box pl-card"><span class="g"><a href="{{ c.url }}"><b>{{ c.title }}</b></a><br><small class="note">{{ c.sub }}</small><span class="why">{% for css, words in c.why %}<span class="pill {{ css }}">{{ words }}</span>{% endfor %}</span></span><a class="btn" href="{{ c.url }}">{{ 'לטיפול' if manage else 'פתיחה' }}</a></div>{% else %}<p class="pl-box">אין כרגע מה לטפל בתוכניות{{ ' של ' ~ b['name'] if b['id'] and views|length > 1 }}.</p>{% endfor %}
{% if counts.new or index_notes %}<h2>לידיעה</h2>{% if counts.new %}<a class="pl-box in-mini" href="{{ url_for('plans_view', site_id=s['id'], b=b['id'] or None, show='new', part='do') }}"><b>{{ 'תוכנית אחת התחלפה' if counts.new == 1 else counts.new ~ ' תוכניות התחלפו' }} השבוע</b></a>{% endif %}{% for x in index_notes %}<a class="pl-box in-mini" href="{{ url_for('plan_doc_view', doc_id=x.doc_id) }}"><b>אינדקס {{ x.discipline }}: {{ x.have }} מתוך {{ x.n }} תוכניות נמצאות כאן</b>{% if x.missing or x.old %}<br>{% if x.missing %}{{ 'אחת חסרה' if x.missing == 1 else x.missing ~ ' חסרות' }}{% endif %}{% if x.old %}{{ ', ' if x.missing }}{{ 'אחת לא מעודכנת' if x.old == 1 else x.old ~ ' לא מעודכנות' }}{% endif %}{% endif %}</a>{% endfor %}{% endif %}{% endif %}
{% if show == 'wait' %}{% if not manage %}{% if clear or unsure %}<section class="pl-box"><h2>מחכות לאישור מפקח</h2>{{ waits(clear + unsure, False) }}</section>{% endif %}{% else %}
{% if clear %}<section class="pl-box"><h2>הכול ברור: {{ clear|length }}</h2><p class="note">הפרטים נקראו. אפשר לאשר את כולן יחד, או להוריד סימון ממה שלא. סוגיה לבדיקה לא עוצרת את האישור: היא מופיעה על התוכנית לכל מי שפותח אותה.</p>{{ waits(clear, True) }}</section>{% endif %}
{% if unsure %}<section class="pl-box"><h2>כדאי לבדוק לפני אישור: {{ unsure|length }}</h2><p class="note">ליד כל תוכנית כתוב מה לבדוק. אפשר לאשר אותה גם כך.</p>{{ waits(unsure, False) }}</section>{% endif %}{% endif %}{% endif %}
{% if show == 'gone' %}<section class="pl-box"><h2>הקובץ ירד מהתיקייה</h2><p class="note">תוכניות בתוקף שהקובץ שלהן כבר לא בתיקייה בדרייב, ואין מהדורה חדשה במקומו. העותק שנקלט נשמר כאן.</p>
{% for p in gone %}<div class="pl-row"><span class="g"><a href="{{ url_for('plan_open', edition_id=p.show['id']) }}"><b>{{ p.title }}</b></a><br><small class="note">{{ [p.sub, place(p.building_id)]|select|join(' · ') }}</small><br><small><b>{{ gone_words[p.current['gone']] }}</b></small></span><a href="{{ url_for('plan_doc_view', doc_id=p.id) }}">פרטים וגרסאות</a><form method="post" action="{{ url_for('plan_decide', edition_id=p.current['id']) }}"><button name="action" value="kept">עדיין בתוקף</button></form><form method="post" action="{{ url_for('plan_doc_action', doc_id=p.id) }}"><button class="secondary" name="action" value="cancel">כבר לא בתוקף</button></form></div>{% else %}<p>אין תוכניות כאלה.</p>{% endfor %}</section>{% endif %}
{% if show == 'check' %}<section class="pl-box"><h2>קבצים לבדיקת פרטים</h2><p class="note">קבצים שנקראו, וצריך להשלים או לאשר בהם פרט לפני שהם נכנסים לתוכניות.</p>
{% for e in review %}<div class="pl-row"><span class="g"><b>{{ e.title }}</b>{% if e.id in new_ids %} <span class="pill just">חדש</span>{% endif %}<br><small class="note">{{ e.sub }}</small>{% if e.why %}<br><small>{{ e.why }}</small>{% endif %}</span><a href="{{ e.file }}">הורדת התוכנית</a>{% if manage %}<a class="btn" href="{{ url_for('plan_review', edition_id=e.id) }}">בדיקת הפרטים</a>{% endif %}</div>{% endfor %}</section>{% endif %}
{% if show == 'ask' %}{{ checks or '' }}{% if not checks or rest %}<section class="pl-box"><h2>{{ 'עוד דברים לברר' if checks else 'תוכניות עם שאלות לבירור' }}</h2><p class="note">המסמכים האלה כבר כאן. בתוך כל אחד נמצא דבר שצריך לברר מול מי שהוציא אותו.</p>
{% for p in rest %}<div class="pl-row"><span class="g"><a href="{{ url_for('plan_open', edition_id=p.show['id']) }}"><b>{{ p.title }}</b></a><br><small class="note">{{ [p.kind, place(p.building_id), p.sub]|select|join(' · ') }}</small>{% for i in p.issues %}<br><small>{{ i['text'] }}</small>{% endfor %}{% if p.recheck %}<br><small>לבדוק התאמה: {{ p.recheck }}</small>{% endif %}</span><a href="{{ url_for('plan_doc_view', doc_id=p.id) }}">פרטים וגרסאות</a></div>{% endfor %}</section>{% endif %}{% endif %}
{% if show == 'note' %}<section class="pl-box"><h2>הערות לאישור מפקח</h2><p class="note">דברים שנמצאו בתוך התוכניות. התוכניות עצמן כבר כאן ולא מחכות לזה. האישור נרשם על התוכנית עם שם ותאריך, והערה לא נמחקת.</p>
{% for p in plans if p.to_approve %}<h3><a href="{{ url_for('plan_open', edition_id=p.show['id']) }}">{{ p.title }}</a></h3><small class="note">{{ [p.sub, place(p.building_id)]|select|join(' · ') }}</small>{{ notes_of(p.to_approve) }}{% else %}<p>אין הערות שמחכות לאישור.</p>{% endfor %}</section>{% endif %}
{% if show == 'new' %}<section class="pl-box"><h2>התחלפו השבוע</h2>{% for p in plans if p.fresh %}<div class="pl-row"><span class="g"><a href="{{ url_for('plan_open', edition_id=p.show['id']) }}"><b>{{ p.title }}</b></a><br><small class="note">{{ [p.sub, place(p.building_id)]|select|join(' · ') }}</small></span><a href="{{ url_for('plan_doc_view', doc_id=p.id) }}">פרטים וגרסאות</a></div>{% endfor %}</section>{% endif %}
{% elif part == 'admin' %}
{% if intake and intake.left %}<a class="pl-box in-mini" href="{{ url_for('plan_intake_view', site_id=s['id']) }}"><b>{{ intake.done }} מתוך {{ intake.total }} קבצים עברו קליטה</b>{% if intake.left_words %} <span>נשארו {{ intake.left_words }}</span>{% endif %}<span class="in-bar"><i style="width:{{ intake.pct }}%"></i></span></a>{% endif %}
{% if manage and scan.kind != 'none' %}<form class="note" style="margin:0 0 1rem" method="post" action="{{ url_for('plan_scan', site_id=s['id']) }}">הדרייב נסרק לאחרונה: {{ scan.at or 'עוד לא נסרק' }}{% if scan.kind == 'running' %} · מתבצעת סריקה עכשיו{% elif scan.words %} · {{ scan.words }}{% endif %} &nbsp; <button class="secondary">סריקה עכשיו</button></form>{% endif %}
{% if manage and not_kept %}<p class="in-warn">{{ 'קובץ אחד שהועלה באתר עוד לא נמצא' if not_kept == 1 else not_kept ~ ' קבצים שהועלו באתר עוד לא נמצאים' }} בדרייב.{% if keep_said %} {{ keep_said }}.{% endif %} <a href="{{ url_for('plan_settings', site_id=s['id']) }}#drive">חיבור לדרייב</a></p>{% endif %}
<nav class="pl-links">{% if intake %}<a class="pl-box" href="{{ url_for('plan_intake_view', site_id=s['id']) }}"><b>קצב הקליטה</b><small>מה נקלט, מה עוד בקריאה ומה לא נקרא</small></a>{% endif %}<a class="pl-box" href="{{ url_for('plan_settings', site_id=s['id']) }}"><b>הגדרות תוכניות</b><small>בניינים, קומות, מתכננים והתיקייה בדרייב</small></a></nav>
{% if discs is none or discs %}<section class="pl-box" id="upload" ><h2>העלאת קבצים</h2>
<form method="post" enctype="multipart/form-data" id="pl-up" data-next="{{ url_for('plan_intake_view', site_id=s['id']) if manage else url_for('plans_view', site_id=s['id']) }}" action="{{ url_for('plan_upload', site_id=s['id']) }}">
<div class="pl-form"><label>קבצים (PDF, DWG, DXF, Excel, Word, עד 50MB לקובץ)<input type="file" name="file" multiple required accept=".pdf,.dwg,.dxf,.xlsx,.xls,.docx,.doc"></label>
<label>תחום<select name="discipline">{% if discs is none %}<option value="">לפי מה שכתוב בקובץ</option>{% endif %}{% for x in (all_discs if discs is none else discs) %}<option>{{ x }}</option>{% endfor %}</select></label></div>
<div class="pl-acts"><button class="primary">העלאה</button></div><div id="pl-upst" role="status" hidden><p></p><span class="in-bar big"><i style="width:0"></i></span></div></form>
<script>(function(){var f=document.getElementById('pl-up');f.addEventListener('submit',function(ev){var files=[].slice.call(f.elements.file.files);if(files.length<2)return;ev.preventDefault();
var box=document.getElementById('pl-upst'),p=box.firstElementChild,bar=box.querySelector('i'),bad=[],k=0,ok=0;box.hidden=false;f.querySelector('button').disabled=true;window.onbeforeunload=function(){return ''};
function end(){window.onbeforeunload=null;bar.style.width='100%';if(!bad.length){location.href=f.dataset.next;return}p.textContent='עלו '+ok+' מתוך '+files.length+'. לא עלו: '+bad.join(' · ');var a=document.createElement('a');a.href=f.dataset.next;a.textContent='המשך';box.appendChild(a)}
function one(){if(k>=files.length)return end();p.textContent='עולה קובץ '+(k+1)+' מתוך '+files.length+'. לא לסגור את הדף.';bar.style.width=(100*k/files.length)+'%';
var d=new FormData(),x=files[k];[].forEach.call(f.elements,function(e){if(e.name&&e.type!='file')d.append(e.name,e.value)});d.append('part','1');if(k==files.length-1)d.append('sent',ok+1);d.append('file',x);
fetch(f.action,{method:'POST',body:d,credentials:'same-origin'}).then(function(r){if(!r.ok||r.redirected)throw 0;return r.json()}).then(function(j){if(j.ok)ok++;else bad.push(j.words[0]||x.name)}).catch(function(){bad.push(x.name)}).then(function(){k++;one()})}one()})})();</script>
<p class="note">הפרטים נקראים מתוך הקובץ. מהדורה חדשה נכנסת לתוקף רק אחרי אישור מפקח, והקודמת נשמרת.{% if keep_to == 'on' %} הקובץ נשמר גם בתיקייה שלו בדרייב.{% endif %}</p>{% if keep_to == 'off' %}<p class="in-warn"><b>קובץ שמועלה כאן לא נשמר בדרייב.</b> כדי שיהיה בשני המקומות, יש להעלות אותו <a href="https://drive.google.com/drive/folders/{{ folder }}" target="_blank" rel="noopener">לתיקייה בדרייב</a>, ומשם הוא נקלט לבד.</p>{% endif %}</section>{% endif %}
{% if cancelled %}<details><summary>תוכניות שבוטלו ({{ cancelled|length }})</summary><div class="pl-set pl-rows">{% for p in cancelled %}{{ chip(p) }}{% endfor %}</div></details>{% endif %}
{% else %}
<div class="pl-top">{% if views|length > 1 %}<nav class="pl-seg" aria-label="בניין">{% for x in ([every] if part == 'do' else []) + views %}<a href="{{ url_for('plans_view', site_id=s['id'], b=x['id'], show=show or None, part=part if parts else None) }}"{% if x['id'] == b['id'] %} aria-current="page"{% endif %}>{{ x['name'] }}</a>{% endfor %}</nav>{% endif %}<span class="sp"><a class="btn" href="{{ url_for('plan_list', site_id=s['id'], b=b['id'] or None if views|length > 1 else None, d=trade or None) }}">רשימת תוכניות</a></span></div>
{% if trades|length > 1 %}<nav class="pl-seg" style="margin-bottom:1rem;width:fit-content" aria-label="תחום">{% for t, n in [('', trades.values()|sum)] + trades.items()|list %}<a href="{{ url_for('plans_view', site_id=s['id'], b=b['id'], d=t or None, part=part if parts else None) }}"{% if t == trade %} aria-current="page"{% endif %}>{{ t or 'הכל' }} <small>{{ n }}</small></a>{% endfor %}</nav>{% endif %}
{% if trades %}<p class="note">{{ total }} תוכניות, רשימות וקבצים {{ 'בכל האתר' if not b['id'] else 'ב' ~ b['name'] if views|length > 1 else 'באתר' }}{% if shared and b['id'] %}. {{ 'אחד מהם לא שייך לבניין אחד, ולכן נספר' if shared == 1 else shared ~ ' מהם לא שייכים לבניין אחד, ולכן נספרים' }} בכל הבניינים{% endif %}.</p>{% endif %}
{% if not parts %}{% if counts.wait or counts.new or counts.ask %}<div class="pl-do">{% for k, name in (('ask', 'תוכניות עם שאלות לבירור'), ('wait', 'מחכות לאישור'), ('new', 'התחלפו השבוע')) if counts[k] %}<a class="{{ k }}" href="{{ url_for('plans_view', site_id=s['id'], b=b['id'], d=trade or None, show=None if show == k else k) }}"{% if show == k %} aria-current="true"{% endif %}><strong>{{ counts[k] }}</strong>{{ name }}</a>{% endfor %}</div>{% endif %}
{% if show == 'wait' %}{% if not manage %}{% if clear or unsure %}<section class="pl-box"><h2>מחכות לאישור מפקח</h2>{{ waits(clear + unsure, False) }}</section>{% endif %}{% else %}
{% if clear %}<section class="pl-box"><h2>הכול ברור: {{ clear|length }}</h2><p class="note">הפרטים נקראו. אפשר לאשר את כולן יחד, או להוריד סימון ממה שלא. סוגיה לבדיקה לא עוצרת את האישור: היא מופיעה על התוכנית לכל מי שפותח אותה.</p>{{ waits(clear, True) }}</section>{% endif %}
{% if unsure %}<section class="pl-box"><h2>כדאי לבדוק לפני אישור: {{ unsure|length }}</h2><p class="note">ליד כל תוכנית כתוב מה לבדוק. אפשר לאשר אותה גם כך.</p>{{ waits(unsure, False) }}</section>{% endif %}{% endif %}{% endif %}
{% if show == 'gone' %}<section class="pl-box"><h2>הקובץ ירד מהתיקייה</h2><p class="note">תוכניות בתוקף שהקובץ שלהן כבר לא בתיקייה בדרייב, ואין מהדורה חדשה במקומו. העותק שנקלט נשמר כאן.</p>
{% for p in gone %}<div class="pl-row"><span class="g"><a href="{{ url_for('plan_open', edition_id=p.show['id']) }}"><b>{{ p.title }}</b></a><br><small class="note">{{ [p.sub, place(p.building_id)]|select|join(' · ') }}</small><br><small><b>{{ gone_words[p.current['gone']] }}</b></small></span><a href="{{ url_for('plan_doc_view', doc_id=p.id) }}">פרטים וגרסאות</a><form method="post" action="{{ url_for('plan_decide', edition_id=p.current['id']) }}"><button name="action" value="kept">עדיין בתוקף</button></form><form method="post" action="{{ url_for('plan_doc_action', doc_id=p.id) }}"><button class="secondary" name="action" value="cancel">כבר לא בתוקף</button></form></div>{% else %}<p>אין תוכניות כאלה.</p>{% endfor %}</section>{% endif %}
{% if show == 'check' %}<section class="pl-box"><h2>קבצים לבדיקת פרטים</h2><p class="note">קבצים שנקראו, וצריך להשלים או לאשר בהם פרט לפני שהם נכנסים לתוכניות.</p>
{% for e in review %}<div class="pl-row"><span class="g"><b>{{ e.title }}</b>{% if e.id in new_ids %} <span class="pill just">חדש</span>{% endif %}<br><small class="note">{{ e.sub }}</small>{% if e.why %}<br><small>{{ e.why }}</small>{% endif %}</span><a href="{{ e.file }}">הורדת התוכנית</a>{% if manage %}<a class="btn" href="{{ url_for('plan_review', edition_id=e.id) }}">בדיקת הפרטים</a>{% endif %}</div>{% endfor %}</section>{% endif %}
{% if show == 'ask' %}{{ checks or '' }}{% if not checks or rest %}<section class="pl-box"><h2>{{ 'עוד דברים לברר' if checks else 'תוכניות עם שאלות לבירור' }}</h2><p class="note">המסמכים האלה כבר כאן. בתוך כל אחד נמצא דבר שצריך לברר מול מי שהוציא אותו.</p>
{% for p in rest %}<div class="pl-row"><span class="g"><a href="{{ url_for('plan_open', edition_id=p.show['id']) }}"><b>{{ p.title }}</b></a><br><small class="note">{{ [p.kind, place(p.building_id), p.sub]|select|join(' · ') }}</small>{% for i in p.issues %}<br><small>{{ i['text'] }}</small>{% endfor %}{% if p.recheck %}<br><small>לבדוק התאמה: {{ p.recheck }}</small>{% endif %}</span><a href="{{ url_for('plan_doc_view', doc_id=p.id) }}">פרטים וגרסאות</a></div>{% endfor %}</section>{% endif %}{% endif %}
{% if show == 'note' %}<section class="pl-box"><h2>הערות לאישור מפקח</h2><p class="note">דברים שנמצאו בתוך התוכניות. התוכניות עצמן כבר כאן ולא מחכות לזה. האישור נרשם על התוכנית עם שם ותאריך, והערה לא נמחקת.</p>
{% for p in plans if p.to_approve %}<h3><a href="{{ url_for('plan_open', edition_id=p.show['id']) }}">{{ p.title }}</a></h3><small class="note">{{ [p.sub, place(p.building_id)]|select|join(' · ') }}</small>{{ notes_of(p.to_approve) }}{% else %}<p>אין הערות שמחכות לאישור.</p>{% endfor %}</section>{% endif %}
{% if show == 'new' %}<section class="pl-box"><h2>התחלפו השבוע</h2>{% for p in plans if p.fresh %}<div class="pl-row"><span class="g"><a href="{{ url_for('plan_open', edition_id=p.show['id']) }}"><b>{{ p.title }}</b></a><br><small class="note">{{ [p.sub, place(p.building_id)]|select|join(' · ') }}</small></span><a href="{{ url_for('plan_doc_view', doc_id=p.id) }}">פרטים וגרסאות</a></div>{% endfor %}</section>{% endif %}
{% endif %}{% if trade %}{{ keys_and_index() }}{% endif %}
{% if v and v.n %}
{% if v.up %}<div class="pl-air">{% for r in v.up %}{% set loop_no = loop.index %}{{ floor(r) }}{% endfor %}</div>{% endif %}
{% if v.low %}<div class="pl-soil">{% for r in v.low %}{% set loop_no = loop.index + 100 %}{{ floor(r) }}{% endfor %}</div>{% endif %}
{% for name, list in v.groups %}<h2>{{ name }}{{ ' · ' ~ b['name'] if views|length > 1 }}</h2><div class="pl-set pl-rows">{% for p in list %}{{ chip(p) }}{% endfor %}</div>{% endfor %}
{% for m in v.missing %}<p class="note">רשימת {{ m.trade }} חסרה ל: {{ m.floors|join(', ') }}</p>{% endfor %}
{% elif b['id'] and not reading and not review %}<p class="pl-box">עדיין אין תוכניות{{ ' לבניין הזה' if views|length > 1 }}.</p>{% endif %}
{% if not trade %}{{ keys_and_index() }}{% endif %}
{% if not manage %}{% if discs is none or discs %}<section class="pl-box" id="upload" ><h2>העלאת קבצים</h2>
<form method="post" enctype="multipart/form-data" id="pl-up" data-next="{{ url_for('plan_intake_view', site_id=s['id']) if manage else url_for('plans_view', site_id=s['id']) }}" action="{{ url_for('plan_upload', site_id=s['id']) }}">
<div class="pl-form"><label>קבצים (PDF, DWG, DXF, Excel, Word, עד 50MB לקובץ)<input type="file" name="file" multiple required accept=".pdf,.dwg,.dxf,.xlsx,.xls,.docx,.doc"></label>
<label>תחום<select name="discipline">{% if discs is none %}<option value="">לפי מה שכתוב בקובץ</option>{% endif %}{% for x in (all_discs if discs is none else discs) %}<option>{{ x }}</option>{% endfor %}</select></label></div>
<div class="pl-acts"><button class="primary">העלאה</button></div><div id="pl-upst" role="status" hidden><p></p><span class="in-bar big"><i style="width:0"></i></span></div></form>
<script>(function(){var f=document.getElementById('pl-up');f.addEventListener('submit',function(ev){var files=[].slice.call(f.elements.file.files);if(files.length<2)return;ev.preventDefault();
var box=document.getElementById('pl-upst'),p=box.firstElementChild,bar=box.querySelector('i'),bad=[],k=0,ok=0;box.hidden=false;f.querySelector('button').disabled=true;window.onbeforeunload=function(){return ''};
function end(){window.onbeforeunload=null;bar.style.width='100%';if(!bad.length){location.href=f.dataset.next;return}p.textContent='עלו '+ok+' מתוך '+files.length+'. לא עלו: '+bad.join(' · ');var a=document.createElement('a');a.href=f.dataset.next;a.textContent='המשך';box.appendChild(a)}
function one(){if(k>=files.length)return end();p.textContent='עולה קובץ '+(k+1)+' מתוך '+files.length+'. לא לסגור את הדף.';bar.style.width=(100*k/files.length)+'%';
var d=new FormData(),x=files[k];[].forEach.call(f.elements,function(e){if(e.name&&e.type!='file')d.append(e.name,e.value)});d.append('part','1');if(k==files.length-1)d.append('sent',ok+1);d.append('file',x);
fetch(f.action,{method:'POST',body:d,credentials:'same-origin'}).then(function(r){if(!r.ok||r.redirected)throw 0;return r.json()}).then(function(j){if(j.ok)ok++;else bad.push(j.words[0]||x.name)}).catch(function(){bad.push(x.name)}).then(function(){k++;one()})}one()})})();</script>
<p class="note">הפרטים נקראים מתוך הקובץ. מהדורה חדשה נכנסת לתוקף רק אחרי אישור מפקח, והקודמת נשמרת.{% if keep_to == 'on' %} הקובץ נשמר גם בתיקייה שלו בדרייב.{% endif %}</p>{% if keep_to == 'off' %}<p class="in-warn"><b>קובץ שמועלה כאן לא נשמר בדרייב.</b> כדי שיהיה בשני המקומות, יש להעלות אותו <a href="https://drive.google.com/drive/folders/{{ folder }}" target="_blank" rel="noopener">לתיקייה בדרייב</a>, ומשם הוא נקלט לבד.</p>{% endif %}</section>{% endif %}
{% endif %}{% if mine %}<section class="pl-box"><h2>קבצים שהעליתי</h2>{% for e in mine %}<div class="pl-row"><span class="g"><b>{{ e.title }}</b><br><small class="note">{{ e.sub }}{% if e.note %} · {{ e.note }}{% endif %}</small></span><span class="pill {{ e.css }}">{{ e.state }}</span></div>{% endfor %}</section>{% endif %}
{% endif %}
</div>""" + FINE_JS

# one part of the page at a time: the one that the address names, or that holds what it names. With no script all are shown.
TABS_JS = """<script>(function(){var nav=document.getElementById('tabs'),links=[].slice.call(nav.children),parts=[].slice.call(document.querySelectorAll('.pl-tab'));nav.hidden=false;
function show(){var at=location.hash.length>1&&document.getElementById(location.hash.slice(1)),own=at&&at.closest('.pl-tab'),id=own?own.dataset.with||own.id:'checks';
parts.forEach(function(p){p.hidden=(p.dataset.with||p.id)!=id});links.forEach(function(a){if(a.hash=='#'+id)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current')});if(at&&at!=own)at.scrollIntoView()}
nav.addEventListener('click',function(ev){var a=ev.target.closest('a');if(!a)return;ev.preventDefault();history.replaceState(null,'',a.hash);show()});addEventListener('hashchange',show);show()})()</script>"""

DOC_TPL = CSS + MACROS + """<div class="pl"><p>{% if manage %}<a href="{{ url_for('plans_view', site_id=s['id'], part='do') }}">→ חזרה לטיפול</a> &nbsp; {% endif %}<a href="{{ url_for('plans_view', site_id=s['id'], b=p['building_id']) }}">→ לכל התוכניות</a></p>
{% if issues or remarks %}<section class="pl-box pl-ask" role="note"><h2>יש לבדוק לפני שימוש</h2><ul>{% for i in issues %}<li>{{ i['text'] }}{% if i['for_order'] %} <span class="pill check">לברר לפני הזמנה</span>{% endif %}{% if may_task %} · <a href="{{ url_for('task_view', task_id=i['task_id']) }}">למשימה</a>{% endif %}</li>{% endfor %}{% for x in remarks %}<li>{{ x }}</li>{% endfor %}</ul>{% if manage and x and asks(x) %}<form class="fine" method="post" action="{{ url_for('plan_decide', edition_id=x.latest['id']) }}"><button name="action" value="fine">תקין, להוריד את הסימון</button></form>{% endif %}</section>{% endif %}
{% if fine %}<section class="pl-box"><p><b>אושר כתקין{{ ' על ידי ' ~ fine.by if fine.by }}:</b> {{ fine.texts|join('; ') }}</p>{% if manage %}<form method="post" action="{{ url_for('plan_decide', edition_id=x.latest['id']) }}"><button class="secondary" name="action" value="not_fine">החזרת הסימון</button></form>{% endif %}</section>{% endif %}
{% for k in keys %}{{ key_of(k, True) }}{% endfor %}
{% if check %}<nav class="pl-seg pl-tabs" id="tabs" hidden aria-label="חלקי הדף"><a href="#checks">שאלות <small>{{ check.left + rest|selectattr('status', 'equalto', 'note')|list|length }}</small></a><a href="#versions">פרטים וגרסאות</a>{% if diff %}<a href="#changes">מה השתנה</a>{% endif %}</nav>
<div class="pl-tab" id="checks">{{ check.html }}{% if rest %}<section class="pl-box" id="notes"><h2>הערות בתוכנית</h2>{{ notes_of(rest) }}</section>{% endif %}</div>{% endif %}
<div{% if check %} class="pl-tab"{% endif %} id="versions"><section class="pl-box"><div>{% if p['cancelled_at'] %}<span class="pill check">בוטלה</span>{% endif %}{{ pills(x) if x }}</div>
<h2>{{ p['title'] }}</h2><dl class="pl-facts">{% for k, val in facts if val %}<div><dt>{{ k }}</dt><dd><bdi>{{ val }}</bdi></dd></div>{% endfor %}</dl>
{% if cur %}<div class="pl-acts"><a class="btn" href="{{ url_for('plan_open', edition_id=cur['id']) }}">הורדת המהדורה שבתוקף</a>{% if cur['ext'] == '.pdf' and cur['sha256'] %}<a href="{{ url_for('plan_sheet', edition_id=cur['id']) }}">הצגה במסך</a>{% endif %}{% for f in files.get(cur['id'], []) %}<a href="{{ url_for('plan_edition_file', edition_id=cur['id'], f=f['id']) }}">{{ f['ext'][1:]|upper }}</a>{% endfor %}</div>
{% else %}<p class="note">אין עדיין מהדורה בתוקף.</p>{% endif %}
{% if p['recheck'] %}<p><b>לבדוק התאמה:</b> {{ p['recheck'] }}</p>{% if manage %}<form method="post" action="{{ url_for('plan_doc_action', doc_id=p['id']) }}"><button name="action" value="checked">נבדק, מתאים</button></form>{% endif %}{% endif %}</section>
{% if x and x.notes and not check %}<section class="pl-box" id="notes"><h2>הערות בתוכנית</h2>{{ notes_of(x.notes) }}</section>{% endif %}
<section class="pl-box"><h2>מהדורות</h2>
{% if last and cur and last != cur['id'] %}<p><a class="btn" href="{{ url_for('plan_beside', edition_id=last, other_id=cur['id']) }}">הגרסה האחרונה והגרסה שבתוקף, יחד</a></p>{% endif %}
{% for e in editions %}<div class="pl-row"><span class="pill {{ css[e['state']] }}">{{ labels[e['state']] }}</span>{% if e['id'] == last %}<span class="pill new">הגרסה האחרונה</span>{% endif %}<span class="g"><b>{{ 'מהדורה ' ~ e['edition'] if e['edition'] else 'ללא מספר מהדורה' }}</b>{% if e['edition_date'] %} · {{ e['edition_date']|ddmmyy }}{% endif %} · {{ e['stage'] or '' }}<br><small class="note">{% if e['id'] in updates %}הגרסה עלתה {{ (e['uploaded_at'] or '')[:10]|ddmmyy }}{% if e['uploaded_by'] %}, {{ e['uploaded_by'] }}{% endif %}{% endif %}{% if e['decided_by'] == first %}{{ ' · ' if e['id'] in updates }}נכנסה לתוקף לבד, כגרסה הראשונה{% elif e['decided_by'] == by_itself %}{{ ' · ' if e['id'] in updates }}נשמרה בהיסטוריה לבד, כי היא ישנה מזו שבתוקף{% elif e['decided_by'] %}{{ ' · ' if e['id'] in updates }}{{ 'נדחתה' if e['state'] == 'rejected' else 'אושרה' }} על ידי {{ e['decided_by'] }}{% endif %}{% if e['decide_note'] %} · {{ e['decide_note'] }}{% endif %}</small></span>
<a{% if e['state'] in ('pending', 'review') %} class="btn"{% endif %} href="{{ url_for('plan_open', edition_id=e['id']) }}">{{ 'הורדת התוכנית' if e['state'] in ('pending', 'review') else 'הורדה' }}</a>{% if e['ext'] == '.pdf' and e['sha256'] %}<a href="{{ url_for('plan_sheet', edition_id=e['id']) }}">הצגה במסך</a>{% endif %}
{% if manage %}{% if drive_link(e) %}<a href="{{ drive_link(e) }}" target="_blank" rel="noopener">הקובץ בדרייב</a>{% endif %}{% if e['state'] == 'review' %}<a class="btn" href="{{ url_for('plan_review', edition_id=e['id']) }}">בדיקת הפרטים</a>{% endif %}
<form method="post" action="{{ url_for('plan_decide', edition_id=e['id']) }}">{% if e['state'] == 'pending' %}<button class="primary" name="action" value="approve">אישור</button><a class="btn" href="{{ url_for('plan_review', edition_id=e['id']) }}">תיקון פרטים</a><button class="secondary" name="action" value="reject">דחייה</button>{% elif e['state'] in ('current', 'rejected') %}<button class="secondary" name="action" value="undo">{{ 'ביטול האישור' if e['state'] == 'current' else 'ביטול הדחייה' }}</button>{% elif e['state'] == 'replaced' and e['decided_by'] == by_itself %}<button class="secondary" name="action" value="not_old">זו לא מהדורה ישנה</button>{% endif %}</form>{% endif %}</div>{% endfor %}</section>
</div>{% if diff %}<section class="pl-box{{ ' pl-tab' if check }}" id="changes"><h2>מה השתנה ממהדורה {{ diff.old or 'קודמת' }} למהדורה {{ diff.new or 'חדשה' }}</h2>{% set d = diff.d %}
{% if d.changes %}<h3>לפי טבלת השינויים</h3><ul>{% for c in d.changes %}<li>{{ c.date|ddmmyy }} {{ c.text }}</li>{% endfor %}</ul>{% endif %}
{% if d.fields or d.changed or d.added or d.removed or d.clauses %}<ul>{% for f in d.fields %}<li>{{ f.name }}: <del>{{ f.old or 'ריק' }}</del> <ins>{{ f.new or 'ריק' }}</ins></li>{% endfor %}
{% for i in d.added %}<li>פריט חדש <b>{{ i.code }}</b>: {{ i.description }}{% if i.qty %}, כמות {{ i.qty }}{% endif %}{% if i.size_table or i.size_sheet %}, מידה <bdi>{{ i.size_table or i.size_sheet }}</bdi>{% endif %}</li>{% endfor %}
{% for i in d.removed %}<li>פריט שירד <b>{{ i.code }}</b>: {{ i.description }}</li>{% endfor %}
{% for i in d.changed %}<li>פריט <b>{{ i.code }}</b>: {% for f in i.diff %}{{ f.name }} <del><bdi>{{ f.old or 'ריק' }}</bdi></del> <ins><bdi>{{ f.new or 'ריק' }}</bdi></ins>{{ ', ' if not loop.last }}{% endfor %}</li>{% endfor %}
{% for c in d.clauses %}<li>סעיף {{ c.no }} {{ c.title }} {{ c.what }}{% if c.old %}: <del>{{ c.old }}</del>{% endif %}{% if c.new %} <ins>{{ c.new }}</ins>{% endif %}</li>{% endfor %}</ul>{% endif %}
{% if not d.any %}<p>לא נמצאו הבדלים בפרטים שנקראו. הציור עצמו לא מושווה.</p>{% endif %}</section>{% endif %}
<div{% if check %} class="pl-tab" data-with="versions"{% endif %}>{% if index %}<section class="pl-box"><h2>האינדקס מול מה שנמצא כאן</h2>
{% for key, name in (('old', 'יש מהדורה חדשה יותר באינדקס'), ('missing', 'חסרות'), ('newer', 'הקובץ חדש יותר מהאינדקס'), ('ok', 'נמצאות ומעודכנות')) %}{% set rows = index.rows|selectattr('state', 'equalto', key)|list %}{% if rows %}<details{{ ' open' if key in ('missing', 'old') }}><summary>{{ name }} ({{ rows|length }})</summary>
{% for r in rows %}<div class="pl-row"><span class="g"><b>{{ r.title or r.no }}</b><br><small class="note"><bdi>{{ r.no }}</bdi>{% if r.edition %} · באינדקס מהדורה {{ r.edition }}{% endif %}{% if r.date %} · {{ r.date|ddmmyy }}{% endif %}{% if r.file and key != 'ok' %} · כאן {{ 'מהדורה ' ~ r.file.edition if r.file.edition else 'בלי מספר מהדורה' }}{% if r.file.edition_date %} · {{ r.file.edition_date|ddmmyy }}{% endif %}{% endif %}</small></span>{% if r.file %}<a href="{{ url_for('plan_open', edition_id=r.file.id) }}">הורדה</a>{% endif %}</div>{% endfor %}</details>{% endif %}{% endfor %}
{% if index.extra %}<details><summary>נמצאות כאן ולא רשומות באינדקס ({{ index.extra|length }})</summary>{% for h in index.extra %}<div class="pl-row"><span class="g"><b>{{ h.title }}</b><br><small class="note"><bdi>{{ h.sheet_no or h.name }}</bdi></small></span><a href="{{ url_for('plan_open', edition_id=h.id) }}">פתיחה</a></div>{% endfor %}</details>{% endif %}</section>{% endif %}
{% if f['items'] %}<section class="pl-box"><details><summary>פריטים ברשימה ({{ f['items']|length }})</summary><table class="cards"><tr><th>פריט</th><th>תיאור</th><th>כמות</th><th>מידה</th><th>מיקום</th></tr>{% for i in f['items'] %}<tr><td data-label="פריט"><bdi>{{ i.code }}</bdi></td><td data-label="תיאור">{{ i.description }}</td><td data-label="כמות">{{ i.qty }}</td><td data-label="מידה"><bdi>{{ i.size_table or i.size_sheet }}</bdi></td><td data-label="מיקום">{{ i.location }}</td></tr>{% endfor %}</table></details></section>{% endif %}
{% if manage %}<form method="post" action="{{ url_for('plan_doc_action', doc_id=p['id']) }}"><button class="secondary" name="action" value="{{ 'restore' if p['cancelled_at'] else 'cancel' }}">{{ 'החזרת התוכנית' if p['cancelled_at'] else 'סימון התוכנית כמבוטלת' }}</button></form>{% endif %}
</div></div>{% if check %}""" + TABS_JS + """{% endif %}"""

REVIEW_TPL = CSS + """<div class="pl"><p><a href="{{ url_for('plans_view', site_id=s['id'], show='check') }}">→ חזרה</a></p>
<section class="pl-box"><h2>{{ e['original_name'] or e['title'] }}</h2>
{% if reasons %}<ul>{% for r in reasons %}<li>{{ r[1] }}</li>{% endfor %}</ul>{% endif %}
<p><a class="btn primary" href="{{ url_for('plan_open', edition_id=e['id']) }}">הורדת התוכנית</a> {% if e['ext'] == '.pdf' and e['sha256'] %}<a class="btn" href="{{ url_for('plan_sheet', edition_id=e['id']) }}">הצגה במסך</a>{% endif %}</p>
{% for c in rivals %}<div class="pl-row"><span class="g"><small class="note">{{ 'כבר נמצאת כאן' if e['doc_id'] else 'אולי זו אותה תוכנית' }}</small><br><b>{{ c['title'] }}</b><br><small class="note">{{ [fields(c)['sheet_no'], 'מהדורה ' ~ c['edition'] if c['edition'] else '', c['edition_date']|ddmmyy if c['edition_date'] else '', labels[c['state']]]|select|join(' · ') }}</small></span><a href="{{ url_for('plan_open', edition_id=c['id']) }}">הורדה</a><a class="btn" href="{{ url_for('plan_beside', edition_id=e['id'], other_id=c['id']) }}">שתי התוכניות יחד</a></div>{% endfor %}
<form method="post"><div class="pl-form">
{% macro box(name, label, val, need=False) %}<label class="{{ 'miss' if need and not val }}">{{ label }}<input name="{{ name }}" value="{{ val or '' }}"{% if need %} required{% endif %}></label>{% endmacro %}
{% macro pick(name, label, opts, val, need=False) %}<label class="{{ 'miss' if need and not val }}">{{ label }}<select name="{{ name }}"{% if need %} required{% endif %}><option value="">{{ 'לבחור' if need else 'לא כתוב' }}</option>{% for o in opts %}<option{% if o == val %} selected{% endif %}>{{ o }}</option>{% endfor %}</select></label>{% endmacro %}
{{ pick('kind', 'סוג', kinds, f['kind'], True) }}{{ box('title', 'שם התוכנית' if f['title'] else 'שם התוכנית (הצעה לפי שם הקובץ)', f['title'] or name_of_file, True) }}{{ pick('discipline', 'תחום', discs, f['discipline'], True) }}
{% if blds|length > 1 %}<label>בניין<select name="building_id"><option value="">כל האתר</option>{% for b in blds %}<option value="{{ b['id'] }}"{% if b['id'] == f.get('building_id') %} selected{% endif %}>{{ b['name'] }}</option>{% endfor %}</select></label>{% endif %}
{{ box('sheet_no', 'מספר גיליון', f['sheet_no']) }}{{ box('edition', 'מהדורה', f['edition']) }}{{ box('edition_date', 'תאריך המהדורה (dd.mm.yy)', f['edition_date']|ddmmyy) }}{{ pick('stage', 'שלב', stages, f['stage'], True) }}{{ pick('track', 'מסלול', tracks, f['track']) }}
{{ box('level', 'מפלס, כפי שכתוב בתוכנית', level) }}{{ box('floors', 'קומות, כפי שכתוב בתוכנית', f['floors']|join(', ')) }}{{ box('office', 'מי הוציא את הקובץ', f['office']) }}
<label>זו מהדורה של<select name="doc" required>{% if doubt %}<option value="">לבחור</option>{% endif %}<option value="new"{% if not doubt and not e['doc_id'] %} selected{% endif %}>תוכנית חדשה</option>{% for d in docs %}<option value="{{ d['id'] }}"{% if d['id'] == e['doc_id'] %} selected{% endif %}>{{ d['title'] }}{% if d['sheet_no'] %} ({{ d['sheet_no'] }}){% endif %}{% if d['discipline'] %}, {{ d['discipline'] }}{% endif %}</option>{% endfor %}</select></label></div>
{% if f['zero_abs'] is not none %}<p>בתוכנית כתוב: <bdi dir="ltr">±0.00 = {{ '%.2f' % f['zero_abs'] }}</bdi> מעל פני הים. <label><input type="checkbox" name="zero_wrong" value="1"> זה לא מה שכתוב, לא להציג גובה</label></p>
{% elif f['kind'] != 'רשימה' %}<p class="note">גובה ±0.00 מעל פני הים לא נמצא בתוכנית, ולכן לא יוצג.</p>{% endif %}
<div class="pl-acts"><button class="primary" name="then" value="approve">הפרטים נכונים, אישור המהדורה</button><button name="then" value="save">שמירת הפרטים בלבד</button></div></form>
<div class="pl-acts"><form method="post" action="{{ url_for('plan_decide', edition_id=e['id']) }}"><button class="secondary" name="action" value="reread">קריאה חוזרת של הקובץ</button><button class="secondary" name="action" value="reject">דחייה</button></form></div>
{% if f['changes'] %}<h3>טבלת השינויים שבתוכנית</h3><ul>{% for c in f['changes'] %}<li>{{ c.no }} · {{ c.date|ddmmyy }} · {{ c.text }}</li>{% endfor %}</ul>{% endif %}</section></div>"""

SETTINGS_TPL = CSS + """<div class="pl"><p><a href="{{ url_for('plans_view', site_id=s['id'], part='admin') }}">→ חזרה לניהול</a></p>
<section class="pl-box"><h2>בניינים</h2><form method="post"><input type="hidden" name="action" value="buildings">
{% for b in blds %}<div class="pl-row"><label class="g">שם<br><input name="name-{{ b['id'] }}" value="{{ b['name'] }}" required></label><label class="g">שמות נוספים בתיקיות ובקבצים, עם פסיק ביניהם<br><input name="aka-{{ b['id'] }}" value="{{ aka(b) }}"></label><span class="note">{% for z in zeros[b['id']] %}<bdi dir="ltr">±0.00 = {{ z.abs }}</bdi>, כתוב {{ 'בתוכנית אחת' if z.n == 1 else 'ב-' ~ z.n ~ ' תוכניות' }}{{ '; ' if not loop.last }}{% else %}גובה ±0.00 לא נמצא בתוכניות שבתוקף{% endfor %}</span></div>{% endfor %}
<div class="pl-row"><label class="g">בניין נוסף<br><input name="new" placeholder="שם הבניין"></label></div><button>שמירה</button></form></section>
<section class="pl-box" id="marks"><h2>איך מזהים שתוכנית היא של האתר</h2><p class="note">תוכנית לביצוע שלא כתוב בה אחד מאלה, או שם של בניין באתר, עוברת ל"לברר". אישור של קובץ כזה מוסיף לכאן את מה שכתוב בו.</p>
<form method="post"><input type="hidden" name="action" value="marks"><div class="pl-form"><label>שמות וכתובות של הפרויקט, כל אחד בשורה<textarea name="names" rows="4">{{ marks.names|join('
') }}</textarea></label><label>מספרי עבודה של המתכננים, כל אחד בשורה<textarea name="jobs" rows="4" dir="ltr">{{ marks.jobs|join('
') }}</textarea></label></div><div class="pl-acts"><button>שמירה</button></div></form></section>
<section class="pl-box" id="floors"><h2>שמות הקומות</h2><p class="note">המפלסים והגבהים נלקחים רק מהתוכניות. שם הקומה נלקח מהתוכנית, במלל או לפי המפלס. כאן אפשר לתקן רק את השם.</p>
{% for b, rows in floors %}{% if rows %}<h3>{{ b['name'] }}</h3><form method="post"><input type="hidden" name="action" value="floors"><input type="hidden" name="building" value="{{ b['id'] }}">
{% for r in rows %}<div class="pl-row"><span style="min-width:5rem"><bdi dir="ltr">{{ r.level }}</bdi></span><select name="key:{{ r.rel }}" aria-label="קומה במפלס {{ r.level }}"><option value="">לפי התוכניות</option>{% for k in keys %}<option value="{{ k }}"{% if r.set and r.key == k %} selected{% endif %}>{{ label(k) }}</option>{% endfor %}</select><input name="label:{{ r.rel }}" value="{{ r.label }}" placeholder="שם אחר, למשל גג עליון" aria-label="שם אחר"><span class="note">מוצג: {% if r.name %}{{ r.name }}{% else %}מפלס <bdi dir="ltr">{{ r.level }}</bdi>{% endif %}</span></div>{% endfor %}<button>שמירה</button></form>{% endif %}{% endfor %}</section>
<section class="pl-box"><h2>המתכננים של האתר</h2><p class="note">מתכנן או יועץ יכול להעלות תוכניות רק בתחום שלו, והאישור נשאר אצל המפקח. מה שיש לברר בתוכניות של התחום נרשם באחריותו. בלי בחירה כאן, האחראי נקבע לפי התפקיד והארגון באנשי הקשר.</p>
{% for r in people %}<div class="pl-row"><span class="g"><b>{{ r.name }}</b> · {{ r.discipline }}</span><form method="post"><input type="hidden" name="action" value="person_remove"><input type="hidden" name="contact" value="{{ r.id }}"><input type="hidden" name="discipline" value="{{ r.discipline }}"><button class="secondary">הסרה</button></form></div>{% endfor %}
<form method="post"><input type="hidden" name="action" value="person_add"><div class="pl-form"><label>איש קשר באתר<select name="contact" required><option value="">לבחור</option>{% for c in contacts %}<option value="{{ c.id }}">{{ c.name }}{% if c.org %}, {{ c.org }}{% endif %}</option>{% endfor %}</select></label><label>תחום<select name="discipline" required><option value="">לבחור</option>{% for d in discs %}<option>{{ d }}</option>{% endfor %}</select></label></div><div class="pl-acts"><button>הוספה</button></div></form></section>
<section class="pl-box"><h2>מה לבדוק כשתוכנית מתחלפת</h2>
{% for a, k, d in links %}<div class="pl-row"><span class="g">כשמתחלפת תוכנית של {{ a }}, לבדוק התאמה: {{ k }}{{ ' של ' ~ d if d else ' מכל תחום' }}</span><form method="post"><input type="hidden" name="action" value="link_remove"><input type="hidden" name="i" value="{{ loop.index0 }}"><button class="secondary">הסרה</button></form></div>{% endfor %}
<form method="post"><input type="hidden" name="action" value="link_add"><div class="pl-form"><label>כשמתחלפת תוכנית של<select name="src" required><option value="">לבחור</option>{% for d in discs %}<option>{{ d }}</option>{% endfor %}</select></label><label>לבדוק<select name="kind">{% for k in kinds %}<option>{{ k }}</option>{% endfor %}</select></label><label>בתחום<select name="dst"><option value="">כל התחומים</option>{% for d in discs %}<option>{{ d }}</option>{% endfor %}</select></label></div><div class="pl-acts"><button>הוספה</button></div></form></section>
<section class="pl-box"><h2>משרדים שהפורמט שלהם אושר</h2>{% for o in offices %}<div class="pl-row"><span class="g"><b>{{ o['office'] }}</b> · {{ o['discipline'] }}<br><small class="note">אושר על ידי {{ o['confirmed_by'] }}</small></span><form method="post"><input type="hidden" name="action" value="office_remove"><input type="hidden" name="office" value="{{ o['office_key'] }}"><button class="secondary">לבדוק מחדש</button></form></div>{% else %}<p class="note">עדיין אין.</p>{% endfor %}</section>
<section class="pl-box" id="drive"><h2>תיקייה בדרייב</h2>{% if drive_ok %}{% if account[1] %}<p class="pl-warn"><b>המפתח של גוגל לא תקין, ולכן התיקייה לא תיסרק.</b> {{ account[1] }}. יש למחוק ב-Render את הערך של <bdi>GOOGLE_SERVICE_ACCOUNT_JSON</bdi>, להדביק מחדש את כל תוכן הקובץ ולשמור עם פריסה.</p>{% else %}<p class="note">יש לשתף את התיקייה בהרשאת צפייה עם <bdi>{{ account[0] }}</bdi>.</p>{% endif %}<p class="note">התיקייה נסרקת בערך פעם בשעה, ושום קובץ בה לא משתנה ולא נמחק.</p>
<form method="post"><input type="hidden" name="action" value="drive"><div class="pl-form"><label>קישור לתיקיית האתר<input name="folder" value="{{ drive['folder_id'] if drive else '' }}" dir="ltr"></label></div><div class="pl-acts"><button>שמירה</button></div></form>
{% if drive and drive['folder_id'] %}<p class="pl-long">סריקה אחרונה: {{ scan.at or 'עוד לא הייתה' }}{% if scan.kind == 'running' %} · מתבצעת עכשיו{% elif scan.kind == 'cut' %} · נקטעה לפני שהסתיימה{% elif scan.words %} · {{ scan.words }}{% endif %}{% if api_page %} · <a href="{{ api_page }}" target="_blank" rel="noopener">להפעלה בגוגל</a>{% endif %}</p><form method="post" action="{{ url_for('plan_scan', site_id=s['id']) }}"><button>סרוק עכשיו</button></form>{% endif %}{% for m in missing %}<br><small class="note">כבר לא בתיקייה: {{ m }}</small>{% endfor %}
<h3>שמירה בדרייב של קבצים שמועלים באתר</h3>
{% if keep.on %}<p><b>מחובר{% if keep.who %}: <bdi>{{ keep.who }}</bdi>{% endif %}.</b> תוכנית שמועלית באתר נשמרת גם בתיקייה שלה בדרייב, אחרי שזוהתה.</p>{% if keep.said %}<p class="pl-warn">{{ keep.said }}{% if keep.api_page %}. <a href="{{ keep.api_page }}" target="_blank" rel="noopener">להפעלה בגוגל</a>{% endif %}</p>{% endif %}
{% else %}<p class="note">לא מחובר. תוכנית שמועלית באתר נשמרת רק באתר.</p>{% if keep.trouble %}<p class="pl-warn">{{ keep.trouble }}</p>{% endif %}{% endif %}
{% if keep.ready and is_admin %}<p class="note">גוגל יבקש הרשאה לכל הדרייב של החשבון, כי בלעדיה אי אפשר לשמור בתיקיות הקיימות. האפליקציה רק מוסיפה קבצים לתיקיית האתר.</p><div class="pl-acts"><form method="post" action="{{ url_for('drive_connect', site_id=s['id']) }}"><button{% if keep.on %} class="secondary"{% endif %}>{{ 'חיבור מחדש' if keep.on else 'חיבור לדרייב' }}</button></form>{% if keep.on %}<form method="post" action="{{ url_for('drive_disconnect', site_id=s['id']) }}"><button class="secondary">ניתוק</button></form>{% endif %}</div>
{% elif not keep.ready and not keep.trouble and is_admin %}<p class="note">כדי לחבר יש להוסיף ב-Render את הערך <bdi>GOOGLE_OAUTH_CLIENT_JSON</bdi>. כתובת החזרה שנרשמת בגוגל: <bdi dir="ltr">{{ url_for('drive_connected', _external=True) }}</bdi></p>{% endif %}
{% else %}<p class="note">החיבור לדרייב עוד לא הופעל. עד אז מעלים קבצים מדף התוכניות.</p>{% endif %}
{% if not reader_ok %}<p class="note">קריאת תוכניות אוטומטית לא מופעלת בשרת. יש למלא את פרטי הקבצים ידנית.</p>{% endif %}</section></div>"""

INTAKE_TPL = CSS + """<div class="pl" id="intake" data-left="{{ 0 if stopped else (i.left if i else 0) or (1 if scanning else 0) }}">
<div class="pl-top"><a href="{{ url_for('plans_view', site_id=s['id'], part='admin') }}">→ חזרה לניהול</a><a class="sp" href="{{ url_for('plan_settings', site_id=s['id']) }}">הגדרות תוכניות</a></div>
{% if stopped %}<section class="pl-box"><p class="pl-warn"><b>הקליטה נעצרה.</b> קבצים שמחכים נשארים בתור.</p>{% if manage %}<form method="post" action="{{ url_for('plan_stop', site_id=s['id']) }}"><button name="on" value="0">המשך הקליטה</button></form>{% endif %}</section>
{% elif manage and (scanning or (i and i.left)) %}<form method="post" action="{{ url_for('plan_stop', site_id=s['id']) }}"><button class="secondary" name="on" value="1">עצירת הקליטה</button></form>{% endif %}
{% set again %}<form method="post" action="{{ url_for('plan_scan', site_id=s['id']) }}"><button>סרוק עכשיו</button></form>{% endset %}
{% if scan.kind == 'failed' or scan.kind == 'cut' %}<section class="pl-box"><p class="pl-warn"><b>{{ scan.words if scan.kind == 'failed' else 'הסריקה של הדרייב נקטעה לפני שהסתיימה' }}.</b> {{ scan.at }}{% if api_page %}<br><a href="{{ api_page }}" target="_blank" rel="noopener">להפעלה בגוגל: כניסה לדף ולחיצה על Enable</a>, ואז לחכות כמה דקות ולסרוק שוב{% endif %}</p>{% if manage and drive %}{{ again }}{% endif %}</section>{% endif %}
{% if not i %}<section class="pl-box"><h2>{{ 'הסריקה התחילה' if scanning else 'עוד לא נקלטו קבצים' }}</h2><p class="note">{% if scanning %}מחפשים קבצים בדרייב. הדף יתעדכן לבד.{% elif scan.kind == 'none' %}לא הוגדרה לאתר תיקייה בדרייב. אפשר להדביק קישור ב<a href="{{ url_for('plan_settings', site_id=s['id']) }}#drive">הגדרות תוכניות</a>, או להעלות קבצים מדף התוכניות.{% elif scan.kind == 'waiting' %}הקישור לתיקייה נשמר, והיא עוד לא נסרקה.{% elif scan.kind == 'done' %}תוצאת הסריקה האחרונה ({{ scan.at }}): {{ scan.words }}.{% else %}אחרי סריקה מוצלחת יופיע כאן קצב הקליטה.{% endif %}</p>{% if manage and drive and scan.kind in ('waiting', 'done') and not scanning %}{{ again }}{% endif %}</section>{% else %}
<section class="pl-box" aria-live="polite">
<p class="in-num"><strong>{{ i.done }}</strong> <em>מתוך {{ i.total }} קבצים עברו קליטה</em> <span>{{ i.pct }}%</span></p>
<div class="in-bar big" role="progressbar" aria-label="התקדמות הקליטה" aria-valuemin="0" aria-valuemax="100" aria-valuenow="{{ i.pct }}"><i style="width:{{ i.pct }}%"></i></div>
{% if not i.left %}<p><b>הקליטה הסתיימה</b> ב-{{ i.moved.strftime('%H:%M, %d.%m.%y') }}</p>
{% elif i.paused %}<p class="in-warn">{% if i.paused_why == 'credit' %}<b>הקריאה נעצרה כי נגמרה היתרה בחשבון Anthropic, או שהגיע לתקרת ההוצאה.</b> יש להוסיף יתרה ב-<a href="https://platform.claude.com/settings/billing" target="_blank" rel="noopener">דף החיוב</a>. הקבצים נשארים בתור, ואין צורך להעלות אותם שוב. נבדוק שוב לבד אחרי {{ i.paused.strftime('%H:%M') }}.
{% elif i.paused_why == 'key' %}<b>הקריאה נעצרה כי שירות הקריאה לא מקבל את המפתח או את ההגדרות של האפליקציה.</b> יש לבדוק ב-Render את הערך של <bdi>ANTHROPIC_API_KEY</bdi>. הקבצים נשארים בתור. נבדוק שוב לבד אחרי {{ i.paused.strftime('%H:%M') }}.
{% else %}<b>הקריאה בהפסקה.</b> שירות הקריאה לא ענה או שהשרת עמוס. ננסה שוב לבד אחרי {{ i.paused.strftime('%H:%M') }}.{% endif %}</p>
{% if manage %}<form method="post" action="{{ url_for('plan_stop', site_id=s['id']) }}"><button name="on" value="0">לנסות עכשיו</button></form>{% endif %}
{% elif i.stuck %}<p class="in-warn"><b>הקליטה לא מתקדמת</b> מאז {{ i.moved.strftime('%H:%M, %d.%m.%y') }}. נשארו {{ i.left }} קבצים.</p>
{% else %}<dl class="pl-facts"><div><dt>קצב</dt><dd>{{ i.speed ~ ' קבצים בשעה' if i.speed else 'נמדד אחרי הקבצים הראשונים' }}</dd></div>
<div><dt>זמן שנשאר</dt><dd>{{ i.left_words or 'עוד לא ידוע' }}</dd></div>{% if i.until %}<div><dt>סיום משוער</dt><dd>{{ i.until.strftime('%H:%M') }}{% if i.until.date() != i.at.date() %}, {{ i.until.strftime('%d.%m.%y') }}{% endif %}</dd></div>{% endif %}</dl>{% endif %}
<p class="note">התחיל ב-{{ i.started.strftime('%H:%M, %d.%m.%y') }}{% if i.left %} · {% if i.found %}{{ i.found }} מחכים להורדה מהדרייב, {% endif %}{{ i.reading }} מחכים לקריאה · עודכן ב-{{ i.at.strftime('%H:%M:%S') }}{% endif %}</p>
{% for x in i.slow %}<p class="in-warn"><bdi>{{ x.name }}</bdi>: {{ x.why }}</p>{% endfor %}
{% if manage and i.left and i.stuck and drive and i.found %}<form method="post" action="{{ url_for('plan_scan', site_id=s['id']) }}"><button>להמשיך את הקליטה</button></form>{% endif %}
{% if not reader_ok %}<p class="in-warn">קריאת תוכניות אוטומטית לא מופעלת בשרת. הקבצים נשמרים, ואת הפרטים יש למלא ידנית.</p>{% endif %}
{% if i.drive_only %}<p class="in-warn">המקום בשרת נגמר. {{ i.drive_only }} קבצים נפתחים ישירות מהדרייב, ואין להם עותק נוסף.</p>{% endif %}</section>
<p class="note">המספרים כאן הם של קבצים מהקליטה האחרונה, בכל האתר. כמה קבצים יכולים להיות מהדורות של תוכנית אחת, ולכן מספר התוכניות קטן ממספר הקבצים.</p>
<div class="in-tiles">
{% for n, name, css, show in ((i.states.review, 'לבדיקת פרטים', 'check', 'check'), (i.states.pending, 'מחכות לאישור', 'wait', 'wait'), (i.states.current, 'אושרו', 'new', None), (i.states.replaced, 'בהיסטוריה', 'ok', None), (i.same, 'כבר היו כאן', 'ok', None), (i.states.rejected, 'נדחו', 'ok', None), (i.failed, 'לא נקלטו', 'check', None)) if n or name not in ('נדחו', 'לא נקלטו', 'בהיסטוריה') %}
{% if show and n %}<a class="{{ css }}" href="{{ url_for('plans_view', site_id=s['id'], show=show) }}"><strong>{{ n }}</strong>{{ name }}</a>{% else %}<div class="{{ css if n else 'ok' }}"><strong>{{ n }}</strong>{{ name }}</div>{% endif %}{% endfor %}</div>
{% if i.offices and manage %}<section class="pl-box"><h2>אישור אחד משחרר את השאר</h2><p class="note">מאשרים פעם אחת שהפרטים של המשרד נקראו נכון, ושאר הקבצים שלו ממשיכים לבד.</p>
{% for o in i.offices %}<div class="pl-row"><span class="g"><b>{{ o.office }}</b><br><small class="note">{{ 'קובץ אחד מחכה' if o.n == 1 else o.n ~ ' קבצים מחכים' }}</small></span><a class="btn" href="{{ url_for('plan_review', edition_id=o.edition_id) }}">בדיקת קובץ אחד</a></div>{% endfor %}</section>{% endif %}
{% if i.bad %}<section class="pl-box"><h2>לא נקלטו או לא נקראו ({{ i.bad|length }})</h2>
{% if manage %}<form method="post" action="{{ url_for('plan_retry', site_id=s['id']) }}"><button>ניסיון נוסף לכולם</button></form>{% endif %}
{% for x in i.bad[:30] %}<div class="pl-row"><span class="g"><b><bdi>{{ x.name }}</bdi></b><br><small class="note">{{ x.why }}{% if x.path %} · {{ x.path }}{% endif %}</small></span>{% if x.edition_id and manage %}<a href="{{ url_for('plan_review', edition_id=x.edition_id) }}">מילוי ידני</a>{% endif %}</div>{% endfor %}
{% if i.bad|length > 30 %}<p class="note">ועוד {{ i.bad|length - 30 }}</p>{% endif %}</section>{% endif %}
{% if held %}<section class="pl-box"><h2>מה יש בכל בניין</h2>{% for x in held %}<h3>{{ x.name }}</h3>{% for r in x.rows %}<div class="pl-row"><span class="g">{{ r.name }}</span>{% if r.n %}<b>{{ 'קובץ אחד' if r.n == 1 else r.n ~ ' קבצים' }}</b>{% for k, word, c in (('current', 'בתוקף', 'new'), ('wait', 'מחכות לאישור', 'wait'), ('check', 'לברר', 'check'), ('reading', 'בקריאה', 'ok')) if r[k] %}<span class="pill {{ c }}">{{ r[k] }} {{ word }}</span>{% endfor %}{% else %}<span class="note">אין קבצים</span>{% endif %}</div>{% endfor %}{% endfor %}</section>{% endif %}
<section class="pl-box"><h2>התקדמות לפי תחום</h2>{% for t in i.trades %}<div class="in-row"><span>{{ t.name }}</span><span class="in-bar"><i style="width:{{ (100 * t.done / t.n)|int }}%"></i></span><b>{{ t.done }} מתוך {{ t.n }}</b></div>{% endfor %}</section>
{% if i.last %}<section class="pl-box"><h2>נקראו לאחרונה</h2>{% for x in i.last %}<div class="pl-row"><span class="g"><b>{{ x.title }}</b><br><small class="note">{{ x.at.strftime('%H:%M') }}{% if x.discipline %} · {{ x.discipline }}{% endif %}</small></span><span class="pill {{ css[x.state] }}">{{ label[x.state] }}</span></div>{% endfor %}</section>{% endif %}
{% for k in i.skipped %}<details class="pl-box" id="sk{{ loop.index }}"><summary>{{ k.why }}: {{ 'קובץ אחד' if k.names|length == 1 else k.names|length ~ ' קבצים' }}</summary><ul>{% for x in k.names[:100] %}<li><bdi>{{ x }}</bdi></li>{% endfor %}</ul></details>{% endfor %}
{% endif %}</div>
<script>(function(){function t(){var b=document.getElementById('intake');if(b.dataset.left=='0')return;if(document.hidden)return setTimeout(t,5000);
fetch(location.href,{credentials:'same-origin'}).then(function(r){if(!r.ok||r.redirected)throw 0;return r.text()}).then(function(h){var n=new DOMParser().parseFromString(h,'text/html').getElementById('intake');if(!n)throw 0;
b.querySelectorAll('details[open]').forEach(function(d){var x=n.querySelector('#'+d.id);if(x)x.open=true});b.replaceWith(n);setTimeout(t,8000)}).catch(function(){setTimeout(t,30000)})}setTimeout(t,8000)})();</script>"""

STATE_CSS = {"reading": "ok", "review": "check", "pending": "wait", "current": "new", "replaced": "ok", "rejected": "check"}


def _edition(edition_id):
    return P.db().execute("SELECT * FROM plan_editions WHERE id=?", (edition_id,)).fetchone() or abort(404)


def _guard(site_id):
    me = P.core.current_contact()
    if not P.can_manage(me, site_id):
        abort(403)
    return me


def _back_to(e):
    return url_for("plan_doc_view", doc_id=e["doc_id"]) if e["doc_id"] else url_for("plans_view", site_id=e["site_id"], show="check")


def _take_in(site_id, me):
    """The files of an upload form, with what the person wrote beside them. Tells what happened to each."""
    allowed = P.upload_disciplines(me, site_id)
    if allowed is not None and not allowed:
        abort(403)
    disc = (request.form.get("discipline") or "").strip()
    if allowed is not None and disc not in allowed:
        abort(403)
    if disc and disc not in P.core.PLAN_DISCIPLINES:
        abort(400)
    files = [f for f in request.files.getlist("file") if f and f.filename]
    hints = {"discipline": disc} if disc else {}
    if allowed is not None:
        hints["only"] = 1
    title = (request.form.get("title") or "").strip()
    if title and len(files) == 1:
        stage = (request.form.get("stage") or "").strip()
        hints.update(title=title, edition=(request.form.get("version") or "").strip(), stage=stage if stage in R.STAGES else "")
    took, words = 0, []
    for f in files:
        name = re.split(r"[\\/]", f.filename)[-1]
        what, info = P.ingest(site_id, f.read(P.MAX_FILE + 1), name, by=P._who(me), by_id=me["id"], hints=hints)
        I.taken(I.add(site_id, name, "upload", discipline=disc), what, info)
        took += what in ("new", "joined")
        if what == "same":
            place = P.where_is(info, P.can_manage(me, site_id))
            words.append(f"{name}: אותו קובץ בדיוק כבר נמצא כאן" + (f": {place}" if place else "") + ". לא נפתחה מהדורה חדשה")
        elif what == "refused":
            words.append(f"{name}: {info}")
    if took:
        P.core.audit(site_id, "העלאת תוכניות", f"{took} קבצים")
        if allowed is not None and "part" not in request.form:
            P.tell_supervisor(site_id, f"{'הועלתה תוכנית אחת' if took == 1 else f'הועלו {took} תוכניות'} בתחום {disc}, על ידי {P._who(me)}.")
        words.insert(0, "הקובץ התקבל ונקרא עכשיו" if took == 1 else f"{took} קבצים התקבלו ונקראים עכשיו")
    P.db().commit()
    P.kick_reader()
    if "part" in request.form:  # one file of many, sent by the upload form's own script
        n = (request.form.get("sent", type=int) or 0) - (0 if took else 1)
        if allowed is not None and n > 0:  # the last one: the supervisor hears once about all of them
            P.tell_supervisor(site_id, f"{'הועלתה תוכנית אחת' if n == 1 else f'הועלו {n} תוכניות'} בתחום {disc}, על ידי {P._who(me)}.")
            P.db().commit()
        return jsonify(ok=bool(took), words=words if not took else [])
    for w in words or ["לא נבחרו קבצים"]:
        flash(w)


def _remarks(e):
    """What is worth knowing before approving, though it did not hold the file back."""
    f = P.edition_fields(e)
    return ("" if f["office"] or e["read_how"] != "claude" else "לא כתוב מי הוציא", f["note"])


SHEET_PAGE = """<!doctype html><html lang="he" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><title>{{ title }}</title>
<style>html,body{margin:0;height:100%;overflow:hidden;background:#DCE6EE;font:1rem/1.4 system-ui,sans-serif;color:#0F2B40;overscroll-behavior:none}
header{position:fixed;inset:0 0 auto 0;z-index:3;background:#0F2B40;color:#fff;padding:.55rem .8rem;display:flex;gap:.8rem;align-items:center}header b{flex:1;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}header a{color:#fff;white-space:nowrap}
#v{position:absolute;inset:0;isolation:isolate;z-index:0;touch-action:none;overflow:hidden;direction:ltr;cursor:grab}#v img{position:absolute;max-width:none;user-select:none;-webkit-user-drag:none;pointer-events:none}
#ask{position:fixed;inset:3.25rem 0 auto 0;z-index:3;background:#FFF0DC;color:#6E3900;border-bottom:2px solid #D9730D;max-height:45vh;overflow:auto}#ask summary,#ask p{margin:0;padding:.6rem .8rem}#ask summary{cursor:pointer;min-height:1.6rem}#ask ul{margin:0;padding:0 1.8rem .7rem .8rem}#ask li{margin-bottom:.3rem}
#ask form{padding:0 .8rem .6rem}#ask button{min-height:2.75rem;padding:.3rem 1rem;border:1px solid #6E3900;border-radius:999px;background:#fff;color:#6E3900;font:inherit;font-weight:600}
#say{position:fixed;inset:auto 0 1rem 0;margin:auto;width:fit-content;max-width:90%;z-index:3;background:#0F2B40;color:#fff;border-radius:1rem;padding:.4rem .9rem}#say:empty{display:none}#say.big{inset:40% 0 auto 0;text-align:center;padding:1rem 1.4rem}#say a{color:#fff;font-weight:700;display:inline-block;padding:.6rem}
#zoom{position:fixed;left:.8rem;bottom:4rem;z-index:3;display:grid;gap:.5rem}#zoom button,#pages button{min-width:2.9rem;height:2.9rem;border-radius:50%;border:0;background:#0F2B40;color:#fff;font-size:1.4rem}#pages{position:fixed;right:.8rem;bottom:4rem;z-index:3;display:flex;gap:.5rem;align-items:center}#pages[hidden]{display:none}</style></head><body>
<header{% if bare %} style="display:none"{% endif %}><a href="{{ back }}" target="_top">→ חזרה</a><b>{{ title }}</b><a href="{{ url_for('plan_open', edition_id=e['id']) }}">הורדת הקובץ</a></header>
{% if concerns %}{% set many = concerns|length > 1 or concerns[0]|length > 110 %}<{{ 'details' if many else 'div' }} id="ask"{% if bare %} style="top:0"{% endif %}><{{ 'summary' if many else 'p' }}><b>לבדוק לפני שימוש:</b> {{ concerns[0]|truncate(110) }}{% if concerns|length > 1 %} · <u>ועוד {{ concerns|length - 1 }}</u>{% endif %}</{{ 'summary' if many else 'p' }}>{% if many %}<ul>{% for x in concerns %}<li>{{ x }}</li>{% endfor %}</ul>{% endif %}{% if may_fine %}<form class="fine" method="post" action="{{ url_for('plan_decide', edition_id=e['id']) }}"><button name="action" value="fine">תקין, להוריד את הסימון</button></form>{% endif %}</{{ 'details' if many else 'div' }}>{% endif %}
<div id="v" role="img" aria-label="{{ title }}"></div><div id="zoom"><button aria-label="הגדלה" data-z="1.6">+</button><button aria-label="הקטנה" data-z="0.625">−</button><button aria-label="כל הגיליון" data-z="0">⤢</button></div>
<div id="pages" hidden><button aria-label="העמוד הקודם" data-p="-1">›</button><span></span><button aria-label="העמוד הבא" data-p="1">‹</button></div><div id="say" role="status">מכינים את התוכנית לצפייה…</div>
<script>(function(){
var base={{ url_for('plan_sheet', edition_id=e['id'])|tojson }},orig={{ url_for('plan_edition_file', edition_id=e['id'])|tojson }},T=1024,v=document.getElementById('v'),say=document.getElementById('say'),pg=document.getElementById('pages');
var S=null,page=0,x=0,y=0,s=0,shown={},got={},fingers={},top0={{ 0 if bare else 52 }},wait=0,asks=0;(function(){var a=document.getElementById('ask');if(a){if(top0)a.style.top=(top0=document.querySelector('header').offsetHeight)+'px';top0=Math.round(a.getBoundingClientRect().bottom)}})();
/* for a page that holds this one: which part of the sheet is inside a frame of the screen, and bringing a part into it */
window.sheetWhere=function(f){if(!S||!s)return null;var w=best().w*s,h=best().h*s;return{p:page,l:(f[0]-x)/w,t:(f[1]-y)/h,r:(f[2]-x)/w,b:(f[3]-y)/h}};
window.sheetShow=function(at,f){if(at.p!=page){page=at.p;S=null;s=0;for(var k in shown)shown[k].remove();shown={};got={};ask();return false}if(!S||!s)return false;var b=at.box;s=Math.min(2,(f[2]-f[0])/((b[2]-b[0])*best().w),(f[3]-f[1])/((b[3]-b[1])*best().h));x=(f[0]+f[2])/2-(b[0]+b[2])/2*best().w*s;y=(f[1]+f[3])/2-(b[1]+b[3])/2*best().h*s;draw();return true};
function best(){return S.levels[S.levels.length-1]}
function fit(){return Math.min(innerWidth/best().w,(innerHeight-top0)/best().h)}
function home(){s=fit();x=(innerWidth-best().w*s)/2;y=top0+(innerHeight-top0-best().h*s)/2;draw()}
function hold(){var w=best().w*s,h=best().h*s,m=60;x=Math.min(innerWidth-m,Math.max(m-w,x));y=Math.min(innerHeight-m,Math.max(top0+m-h,y))}
function draw(){if(!S||!S.levels.length||!S.levels[0].ready)return;hold();
 var want=0,i,l,k,need=s*Math.min(devicePixelRatio||1,2);for(i=0;i<S.levels.length;i++){if(S.levels[i].ready)want=i;if(S.levels[i].w/best().w>=need*.9)break}
 var end=S.levels.length-1,part=S.have&&(want<end)&&need>.3?end:-1;(S.have||[]).forEach(function(h){got[h]=1});
 var keep={};[0,want,part].forEach(function(n){if(n<0)return;l=S.levels[n];var z=best().w*s/l.w,c0=Math.max(0,Math.floor(-x/z/T)),c1=Math.min(Math.ceil(l.w/T)-1,Math.floor((innerWidth-x)/z/T)),r0=Math.max(0,Math.floor(-y/z/T)),r1=Math.min(Math.ceil(l.h/T)-1,Math.floor((innerHeight-y)/z/T));
  if(n==0){c0=r0=0;c1=Math.ceil(l.w/T)-1;r1=Math.ceil(l.h/T)-1}
  for(var c=c0;c<=c1;c++)for(var r=r0;r<=r1;r++){if(n==end&&S.have&&!got[c+'-'+r])continue;k=l.i+'/'+c+'/'+r;keep[k]=1;var im=shown[k];if(!im){im=shown[k]=new Image();im.alt='';im.style.zIndex=n;im.src=base+'/'+k+'?p='+page;v.appendChild(im)}
   im.style.left=x+c*T*z+'px';im.style.top=y+r*T*z+'px';im.style.width=Math.min(T,l.w-c*T)*z+.5+'px';im.style.height=Math.min(T,l.h-r*T)*z+.5+'px'}});
 for(k in shown)if(!keep[k]){shown[k].remove();delete shown[k]}}
function zoom(f,cx,cy){if(!S||!s)return;var n=Math.max(fit()*.8,Math.min(2,s*f));x=cx-(cx-x)*n/s;y=cy-(cy-y)*n/s;s=n;draw()}
function ask(){clearTimeout(wait);var mine=page;fetch(base+'/state?p='+page+(S&&s?'&x='+((innerWidth/2-x)/s/best().w).toFixed(3)+'&y='+(((innerHeight+top0)/2-y)/s/best().h).toFixed(3):'')).then(function(r){if(!r.ok)throw 0;return r.json()}).then(function(j){if(mine!=page)return;
 if(j.failed){document.getElementById('zoom').style.display='none';say.className='big';say.innerHTML='הגיליון לא נפתח כאן.<br><a target="_top" href="'+orig+'">פתיחת הקובץ המקורי</a>';return}
 var first=!S&&j.levels.length&&j.levels[0].ready;if(j.levels.length&&(S||first)){S=j;first?home():draw()}
 if(j.pages>1){pg.hidden=false;pg.querySelector('span').textContent=(page+1)+' / '+j.pages;pg.dataset.n=j.pages}
 var done=j.levels.length&&j.levels.every(function(l){return l.ready});say.textContent=done?'':S?'מחדדים. מתחילים במקום שמסתכלים עליו…':++asks>25?'השרת עסוק. עוד רגע…':'מכינים את התוכנית לצפייה…';if(!done)wait=setTimeout(ask,1500)}).catch(function(){wait=setTimeout(ask,4000)})}
function two(){var a=Object.values(fingers);return{x:(a[0].x+a[1].x)/2,y:(a[0].y+a[1].y)/2,d:Math.hypot(a[0].x-a[1].x,a[0].y-a[1].y)||1}}
v.onpointerdown=function(e){v.setPointerCapture(e.pointerId);fingers[e.pointerId]={x:e.clientX,y:e.clientY}};
v.onpointermove=function(e){var f=fingers[e.pointerId];if(!f||!S)return;var n=Object.keys(fingers).length;if(n==1){x+=e.clientX-f.x;y+=e.clientY-f.y;f.x=e.clientX;f.y=e.clientY;draw()}else if(n==2){var a=two();f.x=e.clientX;f.y=e.clientY;var b=two();x+=b.x-a.x;y+=b.y-a.y;zoom(b.d/a.d,b.x,b.y)}};
v.onpointerup=v.onpointercancel=function(e){delete fingers[e.pointerId]};
v.ondblclick=function(e){zoom(2.5,e.clientX,e.clientY)};v.addEventListener('wheel',function(e){e.preventDefault();zoom(e.deltaY<0?1.2:1/1.2,e.clientX,e.clientY)},{passive:false});
document.getElementById('zoom').onclick=function(e){var z=e.target.dataset.z;if(!z||!S)return;+z?zoom(+z,innerWidth/2,(innerHeight+top0)/2):home()};
pg.onclick=function(e){var n=page+(+e.target.dataset.p||0);if(n==page||n<0||n>=+pg.dataset.n)return;page=n;S=null;s=0;for(var k in shown)shown[k].remove();shown={};got={};ask()};
addEventListener('resize',function(){if(S)home()});ask()})()</script>""" + FINE_JS + """</body></html>"""


def _cards(plans, review, asked, left, gone, place):
    """One card for each plan that waits for something, with all that it waits for; the most questions first. Files whose
    details are missing are not plans yet, and each has a card of its own."""
    many = lambda n, one, more: one if n == 1 else f"{n} {more}"
    out = []
    for p in plans:
        n, notes = left.get(p["id"], 0) if p["id"] in asked else 0, len(p["to_approve"])
        old = [i for i in p["issues"] if not n]
        why = [("wait", many(n, "שאלה אחת לבירור", "שאלות לבירור"))] if n else [("wait", many(len(old), "דבר אחד לברר", "דברים לברר"))] if old else []
        why += [("just", "לבדוק התאמה")] if p["recheck"] else []
        why += [("new", many(notes, "הערה אחת לאישור", "הערות לאישור"))] if notes else []
        why += [("wait", "מהדורה מחכה לאישור")] if p["wait"] else []
        why += [("check", "הקובץ ירד מהתיקייה")] if p["id"] in gone else []
        if why:
            out.append({"title": p["title"], "sub": " · ".join(x for x in (place(p["building_id"]), p["sub"]) if x), "why": why, "n": n + notes, "url": url_for("plan_doc_view", doc_id=p["id"])})
    out.sort(key=lambda c: -c["n"])
    return out + [{"title": e["title"], "sub": e["sub"], "why": [("check", "חסרים פרטים")], "url": url_for("plan_review", edition_id=e["id"])} for e in review]


def plans_view(site_id):
    s, me = P._site(site_id), P.core.current_contact()
    if request.method == "POST":
        return _take_in(site_id, me) or redirect(url_for("plans_view", site_id=site_id, part="plans"))
    P.kick_reader()
    manage = P.can_manage(me, site_id)
    blds = P.buildings(site_id)
    news = bar_news.fresh("plans_view", site_id, me)
    new_ids = {x["id"] for x in news}
    show = request.args.get("show") if request.args.get("show") in ("check", "ask", "wait", "note", "new", "gone") else ""
    # what is to be treated, the plans themselves and the managing are three parts of the page (the user's pick, 2026-12-26);
    # whoever only reads the plans has the plans alone
    parts = [("do", "לטיפול"), ("plans", "תוכניות"), ("admin", "ניהול")] if manage else [("do", "שאלות"), ("plans", "תוכניות")] if P.check_docs.sees(site_id) else []
    part, todo = request.args.get("part"), P.to_treat(site_id) if parts else 0
    if part not in dict(parts):
        part = "plans" if not parts or not show and (request.args.get("b") or request.args.get("d") or not todo) else "do"
    if part != "do" and parts:
        show = ""
    every = {"id": 0, "name": "כל הבניינים"}  # a list of what is to be done is of the whole site until one building is asked for
    b = next((x for x in blds if x["id"] == request.args.get("b", type=int)), every if (show or part == "do") and len(blds) > 1 else None)
    if b is None:  # nobody chose a building: the one that all the new plans are of, so that what was just added is on the page
        fresh_in = {x["building_id"] for x in news}
        b = next((x for x in blds if fresh_in == {x["id"]}), blds[0])
    names = {x["id"]: x["name"] for x in blds}
    place = lambda bid, known=True: "" if len(blds) < 2 else names.get(bid) or ("כל הבניינים" if known else "לא ידוע לאיזה בניין")
    everything = P.site_plans(site_id)
    plans = [p for p in everything if not p["cancelled"] and (manage or p["current"] or p["wait"])]
    # each building has its own set of plans; what belongs to all of them, or to one not known yet, shows under each
    trade, no_trade, trades = request.args.get("d", ""), "ללא תחום", {}
    check = [(e, json.loads(e["fields"] or "{}"), *P.file_building(e)) for e in P.db().execute("SELECT * FROM plan_editions WHERE site_id=? AND state='review' ORDER BY id", (site_id,))] if manage else []
    mine_ = lambda bid: not b["id"] or bid in (None, b["id"])
    shared = 0
    for bid, t in [(p["building_id"], p["discipline"]) for p in plans if (p["current"] or p["wait"]) and p["kind"] != R.INDEX] + [(bid, f.get("discipline") or no_trade) for _e, f, bid, _k in check]:
        if mine_(bid):
            trades[t] = trades.get(t, 0) + 1
            shared += bid is None and len(blds) > 1
    for p in plans:
        if p["kind"] == R.INDEX and mine_(p["building_id"]):
            trades.setdefault(p["discipline"], 0)  # a planner's index is no plan, and its trade is still there to choose
    trades = dict(sorted(trades.items(), key=lambda x: R.trade_order(x[0])))
    trade = trade if trade in trades else ""
    here = lambda bid, t: mine_(bid) and trade in ("", t)
    plans = [p for p in plans if here(p["building_id"], p["discipline"])]
    waiting = [{"id": e["id"], "title": e["title"], "doubts": P.doubts(e), "asks": [i["text"] for i in p["issues"] if i["edition_id"] == e["id"]], "url": url_for("plan_doc_view", doc_id=p["id"]),
                "file": url_for("plan_open", edition_id=e["id"]),
                "sub": " · ".join(x for x in (p["discipline"], P.edition_fields(e)["sheet_no"], place(p["building_id"]), f"מהדורה {e['edition']}" if e["edition"] else "", R._heb(e["edition_date"] or ""), e["stage"],
                                              f"במקום מהדורה {p['current']['edition']}" + (f" מ-{R._heb(p['current']['edition_date'])}" if p["current"]["edition"] == e["edition"] and p["current"]["edition_date"] else "") if p["current"] and p["current"]["edition"] else "") if x)}
               for p in plans for e in p["wait"]]
    review = [{"id": e["id"], "file": url_for("plan_open", edition_id=e["id"]), "title": e["title"] or e["original_name"], "why": " · ".join(r[1] for r in json.loads(e["reasons"] or "[]")),
               "sub": " · ".join(x for x in (f.get("kind"), f.get("discipline") or no_trade, place(bid, known)) if x)}
              for e, f, bid, known in sorted(check, key=lambda x: R.trade_order(x[1].get("discipline"))) if here(bid, f.get("discipline") or no_trade)]
    counts = {"check": len(review), "ask": sum(1 for p in plans if p["issues"] or p["recheck"]), "wait": len(waiting), "new": sum(p["fresh"] for p in plans), "note": sum(1 for p in plans if p["to_approve"])}
    gone = P.gone_plans(plans) if manage else []
    ids = {p["id"] for p in plans}
    docs = [c for c in P.check_docs.ready(site_id) if c["doc_id"] in ids] if P.check_docs.sees(site_id) else []
    left = P.check_docs.left_in_plans(docs)
    asked = P.check_docs.unanswered(site_id) if P.check_docs.sees(site_id) else set()
    counts["ask"] = sum(1 for p in plans if p["issues"] or p["recheck"] or p["id"] in asked)
    counts["gone"] = len(gone)
    cards = _cards(plans, review, asked, left, {p["id"] for p in gone}, place) if part == "do" else []
    discs = P.upload_disciplines(me, site_id)
    mine = [] if manage or not discs else [
        {"title": e["title"], "state": P.STATE_LABEL[e["state"]], "css": STATE_CSS[e["state"]], "note": e["decide_note"] or "",
         "sub": " · ".join(x for x in (f"מהדורה {e['edition']}" if e["edition"] else "", R._heb((e["uploaded_at"] or "")[:10])) if x)}
        for e in P.db().execute("SELECT * FROM plan_editions WHERE site_id=? AND uploaded_by_id=? ORDER BY id DESC LIMIT 20", (site_id, me["id"]))]
    reading = P.db().execute("SELECT COUNT(*) FROM plan_editions WHERE site_id=? AND state='reading'", (site_id,)).fetchone()[0]
    folder = P.db().execute("SELECT folder_id FROM plan_drive WHERE site_id=?", (site_id,)).fetchone()
    folder = folder["folder_id"] if folder else ""
    return P.core.page("תוכניות וגרסאות - " + s["name"], PLANS_TPL, parts=parts, part=part, cards=cards, todo=todo, asked_ever=bool(docs), folder=folder, keep_to=("on" if drive_keep.connected() else "off" if manage else "") if folder else "",
                       not_kept=len(drive_keep.waiting(site_id)) if manage else 0, keep_said=drive_keep.state()["said"], s=s, first_trades=R.FIRST_TRADES, scan=P.scan_state(P.db().execute("SELECT * FROM plan_drive WHERE site_id=?", (site_id,)).fetchone()) if manage and drive_storage.can_read() else {"kind": "none"}, views=blds, b=b, every=every, place=place, shared=shared, total=sum(trades.values()), trades=trades, trade=trade, v=P.building_view(site_id, b, plans, len(blds) > 1) if b["id"] else None, plans=plans,
                       keys=P.legends(site_id, trade) if part == "plans" and not show else [], index_notes=[P.index_note(c, b["id"]) for c in P.index_checks(site_id) if trade in ("", c["discipline"])] if not show else [], asks=_asks, manage=manage, new_ids=new_ids, new_docs={x["doc_id"] for x in news if x["doc_id"]}, intake=I.progress(site_id) if manage else None, counts=counts, show=show, clear=[x for x in waiting if not x["doubts"]], unsure=[x for x in waiting if x["doubts"]], gone=gone, left=left, checks=P.check_docs.listing(s, docs, b["id"], trade) if show == "ask" and P.check_docs.sees(site_id) else "", rest=[p for p in plans if (p["issues"] or p["recheck"]) and (p["recheck"] or p["id"] not in left)], gone_words=P.GONE, review=review, reading=reading, discs=discs,
                       all_discs=P.core.PLAN_DISCIPLINES, mine=mine, cancelled=[p for p in everything if p["cancelled"]] if manage else [])


def plans_reading(site_id):
    P.kick_reader()  # a file that waits for another try is taken up when its time comes, also while this page only stays open
    n = P.db().execute("SELECT COUNT(*) FROM plan_editions WHERE site_id=? AND state='reading'", (site_id,)).fetchone()[0]
    return jsonify(n=n, slow=len((I.progress(site_id) or {"slow": []})["slow"]) if n else 0)


def plan_upload(site_id):
    P._site(site_id)
    return _take_in(site_id, P.core.current_contact()) or redirect(url_for("plans_view", site_id=site_id, part="plans"))


def plan_file(plan_id):
    """An address of the previous screen: the file of the edition that row became."""
    e = P.db().execute("SELECT id FROM plan_editions WHERE legacy_plan_id=?", (plan_id,)).fetchone() or abort(404)
    return plan_edition_file(e["id"])


def _open_edition(edition_id):
    """The edition, for whoever may see its file; else 404."""
    e, me = _edition(edition_id), P.core.current_contact()
    if e["state"] in ("reading", "review", "rejected") and not (P.can_manage(me, e["site_id"]) or me["is_guest"] or e["uploaded_by_id"] == me["id"]):
        abort(404)
    return e


def plan_open(edition_id):
    """A press on a plan downloads its file, on a phone and on a computer (the user's rule of 2026-12-27). The app's own viewer is
    one more press away, on the plan's page."""
    _open_edition(edition_id)
    return redirect(url_for("plan_edition_file", edition_id=edition_id, dl=1))


BESIDE_TPL = CSS + """<div class="pl" style="max-width:none"><p><a href="{{ back }}">→ חזרה</a></p><div class="pl-two">{% for e in two %}<section class="pl-box"><h2>{{ e['title'] }}</h2>
<p class="note">{{ [fields(e)['sheet_no'], 'מהדורה ' ~ e['edition'] if e['edition'] else 'ללא מספר מהדורה', e['edition_date']|ddmmyy if e['edition_date'] else 'בלי תאריך', labels[e['state']]]|select|join(' · ') }}{% if e['original_name'] %}<br>קובץ: <bdi>{{ e['original_name'] }}</bdi>{% endif %}</p>
{% if e['ext'] == '.pdf' and e['sha256'] %}<iframe src="{{ url_for('plan_sheet', edition_id=e['id'], bare=1) }}" title="{{ e['title'] }}"></iframe>{% endif %}
<div class="pl-acts"><a class="btn" href="{{ url_for('plan_sheet', edition_id=e['id']) }}" target="_blank" rel="noopener">פתיחה במסך מלא</a></div></section>{% endfor %}</div></div>
<style>.pl-two{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:1rem}.pl-two iframe{width:100%;height:70vh;border:1px solid var(--line);border-radius:10px}@media(max-width:700px){.pl-two{grid-template-columns:minmax(0,1fr)}.pl-two iframe{height:55vh}}</style>"""


def plan_beside(edition_id, other_id):
    """Two plans on one screen, each to be moved and enlarged on its own."""
    two = [_open_edition(edition_id), _open_edition(other_id)]
    if two[0]["site_id"] != two[1]["site_id"]:
        abort(404)
    waits = two[0]["state"] in ("review", "pending") and P.can_manage(P.core.current_contact(), two[0]["site_id"])
    return P.core.page("שתי התוכניות יחד", BESIDE_TPL, s=P._site(two[0]["site_id"]), two=two, fields=P.edition_fields, labels=P.STATE_LABEL,
                       back=url_for("plan_review", edition_id=edition_id) if waits else _back_to(two[0]))


def plan_sheet(edition_id):
    e = _open_edition(edition_id)
    if e["ext"] != ".pdf" or not e["sha256"]:
        return redirect(url_for("plan_edition_file", edition_id=edition_id))
    return render_template_string(SHEET_PAGE, e=e, bare=request.args.get("bare"), title=R.clean(e["title"] or e["original_name"]), back=_back_to(e), may_fine=bool(P.concerns(e)) and P.can_manage(P.core.current_contact(), e["site_id"]), concerns=[] if request.args.get("bare") == "2" else [x for x in [P.newer_words(e)] if x] + P.concerns(e))


def _page_no():
    n = request.args.get("p", 0, type=int)
    return n if 0 <= n < 500 else abort(404)


def plan_sheet_state(edition_id):
    """What is drawn already of a page, and starts drawing what is not."""
    e, page = _open_edition(edition_id), _page_no()
    if e["ext"] != ".pdf" or not e["sha256"]:
        abort(404)
    s = V.state(e["sha256"], page)
    if not V.finished(s):
        x, y = request.args.get("x", type=float), request.args.get("y", type=float)
        if s and x is not None and y is not None and 0 <= x <= 1 and 0 <= y <= 1:
            V.look(e["sha256"], page, x, y)
        app, row = P.core.app, {k: e[k] for k in e.keys()}

        def data_of():
            with app.app_context():
                return P.edition_bytes(row)
        V.draw(e["sha256"], page, data_of, app.logger)
        s = V.state(e["sha256"], page)
    return jsonify(s or {"pages": 0, "levels": []})


def plan_tile(edition_id, level, col, row):
    e = _open_edition(edition_id)
    if not e["sha256"]:
        abort(404)
    resp = send_from_directory(V.folder_of(e["sha256"], _page_no()), f"{level}-{col}-{row}.webp", mimetype="image/webp")
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp


def plan_edition_file(edition_id):
    """The file itself, through the application, so whoever may not open the site's plans does not get it."""
    e = _open_edition(edition_id)
    row, extra = e, request.args.get("f", type=int)
    if extra:
        row = P.db().execute("SELECT * FROM plan_files WHERE id=? AND edition_id=?", (extra, edition_id)).fetchone() or abort(404)
    name, pdf = R.clean(row["original_name"]) or "plan", row["ext"] == ".pdf"
    keep = not pdf or bool(request.args.get("dl"))  # to be saved, not shown in the browser
    if keep and not extra and P.newer_words(e):
        name = "לא הגרסה האחרונה - " + name  # nothing else goes along with a file that was downloaded
    path = (row["file_path"] or "").replace("\\", "/")
    if path and os.path.exists(os.path.join(P.core.UPLOAD_DIR, *path.split("/"))):
        resp = send_from_directory(P.core.UPLOAD_DIR, path, as_attachment=keep, download_name=name)
    else:
        replaced = False
        try:
            data = P.edition_bytes(row)
            data = data if data is None else bytes(data)
            replaced = data is None and bool(row["sha256"]) and drive_storage.can_read()
        except Exception:
            P.core.app.logger.exception("plan file %s could not be fetched", edition_id)
            data = None
        if data is None:
            if replaced and e["drive_url"]:
                flash("הקובץ הוחלף בדרייב, ואין בשרת עותק של המהדורה הזאת")
                return redirect(_back_to(e))
            if e["drive_url"] and not extra:
                return redirect(e["drive_url"])  # uploaded to Drive by the previous screen, and Drive cannot be read from here
            abort(404)
        from urllib.parse import quote
        resp = Response(data, mimetype="application/pdf" if pdf else "application/octet-stream")
        resp.headers["Content-Disposition"] = f"{'attachment' if keep else 'inline'}; filename*=UTF-8''{quote(name)}"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


def plan_doc_view(doc_id):
    p = P.db().execute("SELECT * FROM plan_docs WHERE id=?", (doc_id,)).fetchone() or abort(404)
    s, me = P._site(p["site_id"]), P.core.current_contact()
    manage = P.can_manage(me, p["site_id"])
    x = next((q for q in P.site_plans(p["site_id"]) if q["id"] == doc_id), None)
    eds = [e for e in P.db().execute("SELECT * FROM plan_editions WHERE doc_id=? ORDER BY COALESCE(edition_date, uploaded_at) DESC, id DESC", (doc_id,)).fetchall()
           if manage or e["state"] in ("current", "replaced", "pending") or e["uploaded_by_id"] == me["id"]]
    rank = {"pending": 0, "review": 0, "reading": 0, "current": 1, "replaced": 2, "rejected": 3}
    eds.sort(key=lambda e: rank[e["state"]])
    if not eds:
        abort(404)
    cur = x["current"] if x else None
    f = P.edition_fields(cur or eds[0])
    files = {}
    for r in P.db().execute("SELECT f.* FROM plan_files f JOIN plan_editions e ON e.id=f.edition_id WHERE e.doc_id=?", (doc_id,)):
        files.setdefault(r["edition_id"], []).append(r)
    order = [e for e in reversed(eds) if e["state"] in ("replaced", "current")]
    new = next((e for e in eds if e["state"] in ("pending", "review")), None) or cur
    old = cur if new is not cur else next((e for e in reversed(order) if cur and e["replaced_by"] == cur["id"]), None)
    diff = None
    if new and old and new["id"] != old["id"] and new["read_how"] == "claude" and old["read_how"] == "claude":
        diff = {"old": old["edition"], "new": new["edition"], "d": R.compare(P.edition_fields(new), P.edition_fields(old))}
    b = next((y for y in P.buildings(p["site_id"]) if y["id"] == p["building_id"]), None)
    row = P._row_of(P.building_floors(p["site_id"], b), p["level"]) if b else None
    height = R.height_of(f, p["level"])
    check = P.check_docs.of_plan(p)  # what it shows is not said again among the notes
    facts = [("סוג", p["kind"]), ("תחום", p["discipline"]), ("בניין", b["name"] if b and len(P.buildings(p["site_id"])) > 1 else ""),
             ("קומה", row["name"] if row else ", ".join(P.floor_label(k) for k in json.loads(p["floors"] or "[]"))), ("מפלס", R.level_text(p["level"])),
             ("מעל פני הים, לפי התוכנית", f"{height:.2f}" if height is not None else ""), ("מספר גיליון", p["sheet_no"]),
             ("מהדורה בתוקף", cur["edition"] if cur else ""), ("שלב", (cur or eds[0])["stage"]), ("מסלול", p["track"]), ("הוציא", f["office"]), ("פרויקט", f["project"]), ("מספר עבודה", f["job_no"]),
             ("מספר דוח", ", ".join(f["report_nos"]))]
    return P.core.page(p["title"], DOC_TPL, s=s, p=p, x=x, check=check, rest=[n for n in x["notes"] if n["key"] not in check["keys"]] if x and check else [], editions=eds, updates={e["id"] for e in eds if P.is_update(e, eds)}, cur=cur, f=f, files=files, diff=diff, facts=facts, manage=manage,
                       index=next((c for c in P.index_checks(p["site_id"]) if c["doc_id"] == doc_id), None) if p["kind"] == R.INDEX else None,
                       keys=[k for k in P.legends(p["site_id"]) if k["doc_id"] == doc_id] if p["kind"] == R.INDEX else [], fine=_fine(x["latest"]) if x else None, asks=_asks, by_itself=P.BY_ITSELF, first=P.FIRST, last=x["latest"]["id"] if x else None, drive_link=P.drive_link, remarks=[t for t in [P.newer_words(cur)] if t] + P.concerns(cur, []) if cur else P.concerns(eds[0], []), issues=x["issues"] if x else [], labels=P.STATE_LABEL, css=STATE_CSS, may_task=P.core.may_open(me, p["site_id"], "site_view"))


def _fine(e):
    """What a person found right on an edition: {texts, by}, or None."""
    hints = json.loads(e["hints"] or "{}")
    return {"texts": hints["fine"], "by": hints.get("fine_by") or ""} if hints.get("fine") else None


def _asks(p):
    """What there is to check in the last edition of a plan, for its mark."""
    return P.concerns(p["latest"], p["issues"])


def plan_doc_action(doc_id):
    p = P.db().execute("SELECT * FROM plan_docs WHERE id=?", (doc_id,)).fetchone() or abort(404)
    _guard(p["site_id"])
    action = request.form.get("action")
    if action == "checked":
        P.db().execute("UPDATE plan_docs SET recheck=NULL WHERE id=?", (doc_id,))
        P.core.audit(p["site_id"], "נבדקה התאמה", p["title"])
    elif action in ("cancel", "restore"):
        P.db().execute("UPDATE plan_docs SET cancelled_at=? WHERE id=?", (P._now() if action == "cancel" else None, doc_id))
        P.core.audit(p["site_id"], "ביטול תוכנית" if action == "cancel" else "החזרת תוכנית", p["title"])
    else:
        abort(400)
    P.db().commit()
    return redirect(url_for("plan_doc_view", doc_id=doc_id))


def plan_review(edition_id):
    e = _edition(edition_id)
    s = P._site(e["site_id"])
    if e["state"] not in ("review", "pending"):
        return redirect(_back_to(e))
    f = P.edition_fields(e)
    blds = P.buildings(e["site_id"])
    if request.method == "POST":
        _guard(e["site_id"])
        form = {k: R.clean(request.form.get(k)) for k in ("kind", "title", "discipline", "sheet_no", "edition", "stage", "track", "office")}
        if form["kind"] not in R.KINDS or not form["title"] or form["discipline"] not in P.core.PLAN_DISCIPLINES or form["stage"] not in R.STAGES:
            flash("חסר סוג, שם, תחום או שלב")
            return redirect(url_for("plan_review", edition_id=edition_id))
        level, old = R.number(request.form.get("level")), P._level_of(f)
        if form["title"] != f["title"]:
            f["title_written"] = ""  # the person's name for it is the one that counts
        f.update(form)
        f["edition_date"] = R.iso_date(request.form.get("edition_date"))
        f["floors"] = [x.strip() for x in (request.form.get("floors") or "").split(",") if x.strip()]
        if level != old:
            f["levels"] = [{"name": "", "rel": level, "abs": None}] if level is not None else []
        if request.form.get("zero_wrong"):
            f["zero_abs"] = None
            f["levels"] = [{**x, "abs": None} for x in f["levels"]]
        bid = blds[0]["id"] if len(blds) == 1 else request.form.get("building_id", type=int)
        if bid is not None and bid not in {b["id"] for b in blds}:
            abort(400)
        choice = request.form.get("doc") or ""
        doc_id = None
        if choice != "new":
            if not choice.isdigit() or not P.db().execute("SELECT 1 FROM plan_docs WHERE id=? AND site_id=?", (int(choice), e["site_id"])).fetchone():
                flash("יש לבחור אם זו תוכנית חדשה או מהדורה של תוכנית קיימת")
                return redirect(url_for("plan_review", edition_id=edition_id))
            doc_id = int(choice)
        P.confirm_fields(e, f, bid, doc_id)
        e = _edition(edition_id)
        if request.form.get("then") == "approve":
            flash("המהדורה בתוקף" if P.approve(e) == "current" else "המהדורה ישנה מזו שבתוקף, ונשמרה בהיסטוריה")
        else:
            P.left_to_a_person(edition_id)
            flash("הפרטים נשמרו. המהדורה מחכה לאישור")
        P.db().commit()
        P.first_in_force()  # plans that waited only for this check
        return redirect(_back_to(e))
    reasons = json.loads(e["reasons"] or "[]")
    docs = P.db().execute("SELECT * FROM plan_docs WHERE site_id=? AND cancelled_at IS NULL ORDER BY discipline=? DESC, title", (e["site_id"], f["discipline"])).fetchall()
    return P.core.page("בדיקת פרטי קובץ", REVIEW_TPL, name_of_file=R.name_of_file(e["original_name"]), rivals=P.rivals_of(e), fields=P.edition_fields, labels=P.STATE_LABEL, s=s, e=e, f=f, reasons=reasons, blds=blds, docs=docs, doubt=any(r[0] == "doubt" for r in reasons),
                       kinds=R.KINDS, discs=P.core.PLAN_DISCIPLINES, stages=R.STAGES, tracks=R.TRACKS, level=R.level_text(P._level_of(f)))


def plan_decide(edition_id):
    e = _edition(edition_id)
    _guard(e["site_id"])
    action, note = request.form.get("action"), R.clean(request.form.get("note"))[:300]
    if action == "approve" and e["state"] == "pending":
        flash("המהדורה בתוקף" if P.approve(e) == "current" else "המהדורה ישנה מזו שבתוקף, ונשמרה בהיסטוריה")
    elif action == "reject" and e["state"] in ("pending", "review"):
        P.db().execute("UPDATE plan_editions SET state='rejected', decided_at=?, decided_by=?, decide_note=? WHERE id=?",
                       (P._now(), P._who(P.core.current_contact()), note, edition_id))
        P.core.audit(e["site_id"], "דחיית מהדורה", f"{e['title']} מהדורה {e['edition'] or ''}")
        flash("המהדורה נדחתה. אפשר לבטל את הדחייה")
    elif action == "kept" and e["state"] == "current":
        P.db().execute("UPDATE plan_editions SET gone='kept' WHERE id=?", (edition_id,))
        P.core.audit(e["site_id"], "תוכנית נשארה בתוקף", f"{e['title']} מהדורה {e['edition'] or ''}, הקובץ לא בתיקייה")
        P.db().commit()
        flash("התוכנית נשארת בתוקף")
        return redirect(url_for("plans_view", site_id=e["site_id"], show="gone"))
    elif action == "not_old" and e["state"] == "replaced" and e["decided_by"] == P.BY_ITSELF:
        P.not_old(e)
        P.db().commit()
        return redirect(url_for("plan_review", edition_id=edition_id))
    elif action in ("fine", "not_fine"):
        (P.mark_fine if action == "fine" else P.unmark_fine)(e)
        P.db().commit()
        if request.form.get("quiet"):
            return jsonify(ok=True)
    elif action == "undo" and e["state"] in ("current", "rejected"):
        P.undo(e)
        flash("ההחלטה בוטלה. המהדורה מחכה לאישור")
    elif action == "reread" and e["state"] in ("review", "pending"):
        plan_reader.forget(e["sha256"])  # a person saw that it was read wrongly
        P.db().execute("UPDATE plan_editions SET state='reading', read_started=NULL, read_starts=0, doc_id=NULL WHERE id=?", (edition_id,))
        P.db().commit()
        P.kick_reader()
        return redirect(url_for("plans_view", site_id=e["site_id"], show="check"))
    else:
        flash("המהדורה כבר לא במצב הזה. הדף רוענן")
    P.db().commit()
    return redirect(_back_to(e))


def plan_note_approve(edition_id, issue_id):
    i = P.db().execute("SELECT * FROM plan_issues WHERE id=? AND edition_id=?", (issue_id, edition_id)).fetchone() or abort(404)
    _guard(i["site_id"])
    P.approve_note(i, R.clean(request.form.get("decision"))[:300])
    P.db().commit()
    flash("ההערה אושרה ונרשמה על התוכנית")
    back = request.form.get("back") or ""
    at = re.fullmatch(r"(\d+)-(\d+)", back)  # approved beside the question itself
    if at:
        return redirect(url_for("plan_doc_view", doc_id=i["doc_id"], check=at[1]) + f"#i{at[2]}")
    if back:
        return redirect(url_for("plans_view", site_id=i["site_id"], show="note"))
    return redirect(url_for("plan_doc_view", doc_id=i["doc_id"]) + "#notes")


def plans_approve(site_id):
    _guard(site_id)
    n, ids = 0, [int(x) for x in request.form.getlist("edition") if x.isdigit()]
    ids = [r[0] for r in P.db().execute(f"SELECT id FROM plan_editions WHERE site_id=? AND id IN ({','.join('?' * len(ids))}) ORDER BY edition_date DESC, id DESC", (site_id, *ids))]
    for i in ids:  # the latest first: an earlier edition of the same plan then goes to the history and is announced to nobody
        e = P.db().execute("SELECT * FROM plan_editions WHERE id=? AND state='pending'", (i,)).fetchone()
        if e:
            P.approve(e)
            n += 1
    P.db().commit()
    flash("לא נבחרו מהדורות" if not n else "מהדורה אחת אושרה" if n == 1 else f"{n} מהדורות אושרו")
    left = P.db().execute("SELECT 1 FROM plan_editions WHERE site_id=? AND state='pending'", (site_id,)).fetchone()
    return redirect(url_for("plans_view", site_id=site_id, show="wait" if left else None))


def plan_scan(site_id):
    _guard(site_id)
    if drive_storage.can_read():
        P.set_stopped(False)  # a person asked for it now
        P.start_scan([site_id])
        return redirect(url_for("plan_intake_view", site_id=site_id))
    return redirect(url_for("plan_settings", site_id=site_id))


def plan_intake_view(site_id):
    """How the last batch of files is getting in: how much is done, how fast, and what waits for a person."""
    s = P._site(site_id)
    P.kick_reader()
    row = P.db().execute("SELECT * FROM plan_drive WHERE site_id=?", (site_id,)).fetchone()
    scan = P.scan_state(row)
    return P.core.page("קליטת תוכניות - " + s["name"], INTAKE_TPL, s=s, scan=scan, stopped=P.stopped(), api_page=drive_storage.api_page() if drive_storage.API_OFF in scan["words"] else "", i=I.progress(site_id), held=P.by_building(site_id), label=P.STATE_LABEL, css=STATE_CSS, scanning=P.scanning(),
                       manage=P.can_manage(P.core.current_contact(), site_id), reader_ok=plan_reader.available(),
                       drive=row if row and row["folder_id"] and drive_storage.can_read() else None)


def plan_stop(site_id):
    """Stops the intake, or goes on with it. One server reads for all the sites, so it holds for all of them."""
    _guard(site_id)
    on = request.form.get("on") == "1"
    P.set_stopped(on)
    P.core.audit(site_id, "קליטת תוכניות", "עצירה" if on else "המשך")
    P.db().commit()
    if not on:
        P.start_scan([site_id] if drive_storage.can_read() else [])
        P.kick_reader()
    return redirect(url_for("plan_intake_view", site_id=site_id))


def plan_retry(site_id):
    _guard(site_id)
    n, drive = I.retry(site_id)
    if drive and drive_storage.can_read():
        P.start_scan([site_id])
    P.kick_reader()
    flash("הקבצים נשלחו לניסיון נוסף" if n or drive else "אין קבצים לניסיון נוסף")
    return redirect(url_for("plan_intake_view", site_id=site_id))


def plan_settings(site_id):
    s, d = P._site(site_id), P.db()
    blds = P.buildings(site_id)
    if request.method == "POST":
        _guard(site_id)
        scan = _save_settings(site_id, blds)
        d.commit()
        if scan and drive_storage.can_read():
            P.start_scan([site_id])
            return redirect(url_for("plan_intake_view", site_id=site_id))
        return redirect(url_for("plan_settings", site_id=site_id))
    floors = []
    for b in blds:
        hand = {r["rel"] for r in d.execute("SELECT rel FROM plan_levels WHERE building_id=?", (b["id"],))}
        rows = [{**r, "set": any(abs(h - v) < 0.02 for h in hand for v in r["all"])} for r in P.building_floors(site_id, b)]
        floors.append((b, rows))
    contacts = [{"id": c["id"], "name": P._who(c), "org": c["org"]} for c in d.execute(
        "SELECT DISTINCT c.* FROM contacts c JOIN memberships m ON m.contact_id=c.id WHERE m.site_id=? AND COALESCE(c.is_guest,0)=0 ORDER BY c.first_name, c.last_name", (site_id,))]
    people = [{"id": r["id"], "name": P._who(r), "discipline": r["discipline"]} for r in d.execute(
        "SELECT p.discipline, c.* FROM plan_people p JOIN contacts c ON c.id=p.contact_id WHERE p.site_id=? ORDER BY p.discipline", (site_id,))]
    drive = d.execute("SELECT * FROM plan_drive WHERE site_id=?", (site_id,)).fetchone()
    scan = P.scan_state(drive)
    return P.core.page("הגדרות תוכניות", SETTINGS_TPL, s=s, blds=blds, aka=P.aka_of, marks=P.site_marks(site_id), floors=floors, zeros={b["id"]: P.zeros_of(site_id, b) for b in blds}, people=people,
                       contacts=contacts, discs=P.core.PLAN_DISCIPLINES, kinds=R.KINDS, links=P.links_of(site_id), label=P.floor_label,
                       keys=["roof"] + [f"f{i}" for i in range(40, 0, -1)] + ["g"] + [f"b{i}" for i in range(1, 8)] + ["raft"],
                       offices=d.execute("SELECT * FROM plan_offices WHERE site_id=? ORDER BY office", (site_id,)).fetchall(),
                       drive=drive, drive_ok=drive_storage.can_read(), keep=drive_keep.state(), is_admin=bool(P.core.current_contact()["is_admin"]),
                       account=drive_storage.account_status(), scan=scan, api_page=drive_storage.api_page() if drive_storage.API_OFF in scan["words"] else "", reader_ok=plan_reader.available(),
                       missing=[r[0] for r in d.execute("SELECT DISTINCT path FROM plan_drive_seen WHERE site_id=? AND missing=1 LIMIT 20", (site_id,))])


def _save_settings(site_id, blds):
    d, form = P.db(), request.form
    action, disc = form.get("action"), form.get("discipline") or ""
    if action == "buildings":
        for b in blds:
            name = R.clean(form.get(f"name-{b['id']}"))
            if name:
                d.execute("UPDATE plan_buildings SET name=?, aka=? WHERE id=?", (name, R.clean(form.get(f"aka-{b['id']}")), b["id"]))
        if R.clean(form.get("new")):
            d.execute("INSERT INTO plan_buildings(site_id, name) VALUES (?,?)", (site_id, R.clean(form.get("new"))))
    elif action == "marks":
        lines = lambda k: list(dict.fromkeys(x for x in (R.clean(x)[:200] for x in (form.get(k) or "").splitlines()) if x))
        P.save_marks(site_id, {"names": lines("names"), "jobs": lines("jobs")})
        P.reconsider(site_id)
    elif action == "floors":
        b = next((x for x in blds if str(x["id"]) == form.get("building")), None) or abort(400)
        for r in P.building_floors(site_id, b):
            key, label = form.get(f"key:{r['rel']}") or "", R.clean(form.get(f"label:{r['rel']}"))
            if key and not re.fullmatch(r"roof|raft|g|[fb]\d{1,2}", key):
                abort(400)
            d.execute("DELETE FROM plan_levels WHERE building_id=? AND rel BETWEEN ? AND ?", (b["id"], min(r["all"]) - 0.01, max(r["all"]) + 0.01))
            if key or label:
                d.execute("INSERT INTO plan_levels(site_id, building_id, rel, floor_key, label) VALUES (?,?,?,?,?)", (site_id, b["id"], r["rel"], key or r["key"], label))
    elif action in ("person_add", "person_remove"):
        cid = form.get("contact", type=int)
        if disc not in P.core.PLAN_DISCIPLINES or not d.execute("SELECT 1 FROM memberships WHERE site_id=? AND contact_id=?", (site_id, cid)).fetchone():
            abort(400)
        d.execute("INSERT OR IGNORE INTO plan_people(site_id, contact_id, discipline) VALUES (?,?,?)" if action == "person_add" else
                  "DELETE FROM plan_people WHERE site_id=? AND contact_id=? AND discipline=?", (site_id, cid, disc))
        P.reassign_issue_tasks(site_id)
    elif action in ("link_add", "link_remove"):
        links = [list(x) for x in P.links_of(site_id)]
        if action == "link_add":
            new = [form.get("src") or "", form.get("kind") or "", form.get("dst") or ""]
            if new[0] not in P.core.PLAN_DISCIPLINES or new[1] not in R.KINDS or (new[2] and new[2] not in P.core.PLAN_DISCIPLINES):
                abort(400)
            links += [] if new in links else [new]
        else:
            i = form.get("i", type=int)
            links = [x for k, x in enumerate(links) if k != i]
        d.execute("INSERT OR REPLACE INTO app_settings(key, value) VALUES (?,?)", (f"plan_links:{site_id}", json.dumps(links, ensure_ascii=False)))
    elif action == "office_remove":
        d.execute("DELETE FROM plan_offices WHERE site_id=? AND office_key=?", (site_id, form.get("office") or ""))
    elif action == "drive":
        raw = (form.get("folder") or "").strip()
        folder = P.folder_id_of(raw)
        if raw and not folder:
            flash("זה לא קישור לתיקייה בדרייב")
            return
        d.execute("INSERT INTO plan_drive(site_id, folder_id) VALUES (?,?) ON CONFLICT(site_id) DO UPDATE SET folder_id=excluded.folder_id, last_scan=NULL, last_result=NULL", (site_id, folder))
    else:
        abort(400)
    P.core.audit(site_id, "הגדרות תוכניות", action)
    flash("נשמר")
    return action == "drive" and bool(folder)


def add_routes(app):
    for rule, view, methods in (
            ("/sites/<int:site_id>/plans", plans_view, ["GET", "POST"]), ("/sites/<int:site_id>/plans/upload", plan_upload, ["POST"]),
            ("/sites/<int:site_id>/plans/reading", plans_reading, ["GET"]), ("/sites/<int:site_id>/plans/approve", plans_approve, ["POST"]),
            ("/sites/<int:site_id>/plans/settings", plan_settings, ["GET", "POST"]), ("/sites/<int:site_id>/plans/scan", plan_scan, ["POST"]),
            ("/sites/<int:site_id>/plans/intake", plan_intake_view, ["GET"]), ("/sites/<int:site_id>/plans/intake/retry", plan_retry, ["POST"]),
            ("/sites/<int:site_id>/plans/intake/stop", plan_stop, ["POST"]),
            ("/plans/<int:plan_id>/file", plan_file, ["GET"]), ("/plan-docs/<int:doc_id>", plan_doc_view, ["GET"]),
            ("/plan-docs/<int:doc_id>/action", plan_doc_action, ["POST"]), ("/plan-editions/<int:edition_id>/beside/<int:other_id>", plan_beside, ["GET"]), ("/plan-editions/<int:edition_id>/file", plan_edition_file, ["GET"]),
            ("/plan-editions/<int:edition_id>/open", plan_open, ["GET"]), ("/plan-editions/<int:edition_id>/sheet", plan_sheet, ["GET"]),
            ("/plan-editions/<int:edition_id>/sheet/state", plan_sheet_state, ["GET"]),
            ("/plan-editions/<int:edition_id>/sheet/<int:level>/<int:col>/<int:row>", plan_tile, ["GET"]),
            ("/plan-editions/<int:edition_id>/review", plan_review, ["GET", "POST"]), ("/plan-editions/<int:edition_id>/decide", plan_decide, ["POST"]),
            ("/plan-editions/<int:edition_id>/notes/<int:issue_id>", plan_note_approve, ["POST"])):
        app.add_url_rule(rule, view.__name__, view, methods=methods)
