"""Оновлює data/alerts.json: тривоги м. Київ з офіційних джерел КМДА.

1. Відкритий набір КМДА «Статистика повітряних тривог на території Києва»: час початку й відбою + рівень
   загрози. Оновлюється щопонеділка. Беремо з двох порталів — data.gov.ua і Портал даних Києва
   (data.kyivcity.gov.ua), — звідки свіжіший: коли data.gov.ua не працює, дані йдуть з міського порталу.
2. Відкритий API історії тривог «Київ Цифрового» (airAlertHistory на Порталі даних Києва): час початку й
   відбою та причина (а з нею й рівень). Ним доповнюємо дні після останнього оновлення набору КМДА.
   Якщо API не відповідає — запасний варіант, сторінка журналу kyiv.digital (час без рівня).
3. Офіційний Telegram-канал КМВА (t.me/VA_Kyiv): повідомлення «Червоний/Жовтий рівень небезпеки» з часом.
   Їх зберігаємо в data/kmva.json (щоразу дочитуємо лише нові). За ними кожну тривогу ділимо на відрізки за
   рівнем, що діяв: червоний — від повідомлення про червоний рівень до повідомлення про жовтий або відбою,
   решта — жовтий; жовтий після червоного позначаємо окремо ("pr"). Набір КМДА записує на всю тривогу один
   рівень (здебільшого останній), тому без цього червоні хвилини губляться. Якщо червоний рівень відомий
   (набір КМДА, API), але канал його часу не повідомив, червоною вважаємо всю тривогу.
Запускається GitHub Actions двічі на годину. Нічого вручну робити не треба.
"""
import datetime as dt, json, os, re, sys, urllib.request

DATASET_ID = "48330a76-8539-4079-8d83-42fa9ba6537c"
JSON_URL = ("https://data.gov.ua/dataset/83eda433-b4d9-47ac-89a0-5868dd4d5ce6/resource/"
            "08559e6a-863f-4d9b-86c1-d23e8b8b4630/download/airalerts.json")
# Той самий набір (розпорядник — Департамент муніципальної безпеки) на Порталі даних Києва.
# Там його оновлюють, навіть коли data.gov.ua не працює (так було 19–26.11.2026).
KC_URL = ("https://data.kyivcity.gov.ua/dataset/bb0f27d3-00e2-414a-9d6e-a8b6633f8a2a/resource/"
          "5e4fb8a8-f0c8-4a12-885f-192d1f0dba75/download/airalerts.json")
SRC_TEXT = {
    "dg": "КМДА, набір даних «Статистика повітряних тривог на території Києва», data.gov.ua, CC BY 4.0",
    "kc": "КМДА (Департамент муніципальної безпеки), набір даних «Статистика повітряних тривог у місті Києві», Портал даних Києва (data.kyivcity.gov.ua)",
}
KD_URL = "https://kyiv.digital/storage/air-alert/stats.html"
# Відкритий API історії тривог «Київ Цифрового» (ресурс airAlertHistory Порталу даних Києва): час + причина.
HIST_URLS = ["https://kyiv.digital/open-api/air-alert/history",
             "https://data.kyivcity.gov.ua/dataset/statystyka-povitrianykh-tryvoh-u-misti-kyievi/resource/"
             "cbf3758e-031c-42b0-a477-e731cd79b261/data/download"]
RED_CAUSES = {"missile", "massive-drone", "ballistic"}
KD_TEXT = {
    "api": "КМДА, той самий набір даних, ресурс airAlertHistory — API історії повітряних тривог міського сервісу «Київ Цифровий» (Портал даних Києва)",
    "html": "Журнал повітряних тривог міського сервісу «Київ Цифровий» (kyiv.digital)",
}
KMVA_URL = "https://t.me/s/VA_Kyiv"
KMVA_CACHE = os.path.join(os.path.dirname(__file__), "..", "data", "kmva.json")
SINCE = "2026-09-01"
OUT = os.path.join(os.path.dirname(__file__), "..", "data", "alerts.json")
UA = {"User-Agent": "Mozilla/5.0 (tabel-tryvog data updater)"}
KYIV = dt.timezone(dt.timedelta(hours=2))  # уточнюється нижче через zoneinfo


def now_kyiv():
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo("Europe/Kyiv")).replace(tzinfo=None)
    except Exception:
        return dt.datetime.utcnow() + dt.timedelta(hours=2)


def get(url, timeout=60):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def parse_official(data):
    """Записи набору КМДА → список [start, end, level] у місцевому часі."""
    if isinstance(data, dict):
        data = next(v for v in data.values() if isinstance(v, list))
    out = []
    for x in data:
        s = (x.get("dateTimeStart") or "")[:16]
        if not s or s < SINCE:
            continue
        e = (x.get("dateTimeEnd") or "")[:16] or None
        if e in ("null", "None"):
            e = None
        lv = x.get("level") or ""
        lv = "r" if "Черв" in lv else ("y" if "Жовт" in lv else "")
        out.append([s, e, lv])
    return out


def from_data_gov_ua():
    urls = [JSON_URL]
    try:
        meta = json.loads(get("https://data.gov.ua/api/3/action/package_show?id=" + DATASET_ID))
        for res in meta["result"]["resources"]:
            if res.get("format", "").upper() == "JSON" and res.get("url"):
                urls.insert(0, res["url"])
    except Exception as e:
        print("package_show недоступний:", e)
    last_err = None
    for u in urls:
        try:
            return parse_official(json.loads(get(u).decode("utf-8-sig")))
        except Exception as e:
            last_err = e
    raise RuntimeError("data.gov.ua: %s" % last_err)


def official():
    """Набір КМДА з двох порталів; береться свіжіший. Повертає (записи, 'dg' | 'kc', помилки)."""
    got, errs = {}, []
    for key, fn in (("dg", from_data_gov_ua), ("kc", lambda: parse_official(json.loads(get(KC_URL).decode("utf-8-sig"))))):
        try:
            rows = fn()
            if rows:
                got[key] = rows
        except Exception as e:
            errs.append(("data.gov.ua" if key == "dg" else "Портал даних Києва") + ": " + str(e)[:150])
    if not got:
        raise RuntimeError("набір КМДА недоступний на обох порталах (" + "; ".join(errs) + ")")
    last = lambda rows: max((a[1] or a[0]) for a in rows)
    key = max(got, key=lambda k: (last(got[k]), k == "dg"))      # свіжіший; за рівності — data.gov.ua
    print("Набір КМДА: беру з", "data.gov.ua" if key == "dg" else "Порталу даних Києва", "— останній запис", last(got[key]),
          "| інший портал:", {k: last(v) for k, v in got.items() if k != key} or errs)
    return got[key], key, errs


def kd_history():
    """API історії «Київ Цифрового». Повертає список (start, end, рівень).
    Рівень — лише коли причина одна (drone → жовтий; missile, massive-drone, ballistic → червоний):
    так він збігся з набором КМДА у 493 з 494 тривог за вересень–листопад 2026. Якщо причин кілька,
    рівень лишається порожнім: рівень і час його зміни дає канал КМВА (segment)."""
    import xml.etree.ElementTree as ET
    last_err = None
    for u in HIST_URLS:
        try:
            root = ET.fromstring(get(u))
            break
        except Exception as e:
            last_err = e
    else:
        raise RuntimeError("API історії недоступний: %s" % last_err)
    ev = []
    for it in root.iter("item"):
        t, st = it.findtext("created_at"), it.findtext("state")
        if not t or st not in ("0", "1"):
            continue              # вкладені <item> усередині <causes> — це причини, не події
        c = it.find("causes")
        causes = [x.text for x in c] if c is not None else []
        ev.append((t.replace(" ", "T")[:16], int(st), causes))
    ev.sort(key=lambda x: x[0])
    out, cur = [], None
    for t, st, causes in ev:
        if st == 1:
            if cur is not None:   # два старти поспіль — закриваємо попередню тривогу
                cur[1] = t
                out.append(cur)
            lv = ""
            if len(causes) == 1:
                lv = "r" if causes[0] in RED_CAUSES else ("y" if causes[0] == "drone" else "")
            cur = [t, None, lv]
        elif cur is not None:
            cur[1] = t
            out.append(cur)
            cur = None
    if cur is not None:
        out.append(cur)
    if not out:
        raise RuntimeError("API історії повернув порожній список")
    return [a for a in out if a[0] >= SINCE]


def kyiv_digital():
    """Журнал «Київ Цифровий». Повертає список (start, end, '')."""
    html = get(KD_URL).decode("utf-8", "replace")
    text = re.sub(r"<[^>]+>", " ", html)
    pat = re.compile(r"(\d{2}):(\d{2})\s+(\d{2})\.(\d{2})\.(\d{2})\s*\S*\s*(Повітряна тривога|Відбій)")
    ev = []
    for m in pat.finditer(text):
        hh, mi, d, mo, y, kind = m.groups()
        t = dt.datetime(2000 + int(y), int(mo), int(d), int(hh), int(mi))
        ev.append((t, 0 if kind.startswith("Відбій") else 1))
    ev.sort()
    out, start = [], None
    for t, k in ev:
        if k == 1:
            if start is not None:  # дві тривоги поспіль без відбою — закриваємо попередню
                out.append([start.strftime("%Y-%m-%dT%H:%M"), t.strftime("%Y-%m-%dT%H:%M"), ""])
            start = t
        elif start is not None:
            out.append([start.strftime("%Y-%m-%dT%H:%M"), t.strftime("%Y-%m-%dT%H:%M"), ""])
            start = None
    if start is not None:
        out.append([start.strftime("%Y-%m-%dT%H:%M"), None, ""])
    return [a for a in out if a[0] >= SINCE]


def kmva_kind(txt):
    """Тип повідомлення каналу КМВА: 'r' / 'y' — оголошено рівень, 'end' — відбій, None — інше."""
    t = txt.lower()
    if "відбій" in t and "тривог" in t:
        return "end"
    if "рівень небезпеки" in t:
        if "червоний рівень" in t:
            return "r"
        if "жовтий рівень" in t:
            return "y"
    return None


def kmva_page(before=None):
    """Одна сторінка каналу: [(номер, 'YYYY-MM-DDTHH:MM:SS' за Києвом, тип або None), ...]."""
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("Europe/Kyiv")
    html_ = get(KMVA_URL + ("?before=%d" % before if before else ""), timeout=30).decode("utf-8", "replace")
    out = []
    for blk in html_.split('class="tgme_widget_message_wrap')[1:]:
        m = re.search(r'data-post="[^/"]+/(\d+)"', blk)
        t = re.search(r'<time datetime="([^"]+)"', blk)
        if not (m and t):
            continue
        x = re.search(r'tgme_widget_message_text[^>]*>(.*?)</div>', blk, re.S)
        txt = re.sub(r"<[^>]+>", " ", x.group(1)) if x else ""
        loc = dt.datetime.fromisoformat(t.group(1)).astimezone(tz).strftime("%Y-%m-%dT%H:%M:%S")
        out.append((int(m.group(1)), loc, kmva_kind(txt)))
    return out


def kmva_load():
    if os.path.exists(KMVA_CACHE):
        return json.load(open(KMVA_CACHE, encoding="utf-8"))
    return {"source": "https://t.me/s/VA_Kyiv", "events": []}


def kmva_update(cache, max_pages=150):
    """Дочитує канал від найновіших повідомлень до вже збережених. Повертає кількість нових подій."""
    known = {e[0] for e in cache["events"]}
    last = max(known) if known else 0
    before, new = None, {}
    for _ in range(max_pages):
        page = kmva_page(before)
        if not page:
            break
        for i, t, k in page:
            if k and i not in known:
                new[i] = (t, k)
        ids = [i for i, _, _ in page]
        if min(ids) <= last or min(t for _, t, _ in page) < SINCE:
            break
        before = min(ids)
    if new:
        cache["events"] = sorted(cache["events"] + [[i, t, k] for i, (t, k) in new.items()])
    return len(new)


def segment(alerts, events, now_s):
    """Ділить тривоги на відрізки за рівнем, що діяв (час зміни — з каналу КМВА).
    alerts — [start, end, lv, src]; events — [(t, 'r'|'y'|'end'), ...] за часом.
    Тривога без зміни рівня лишається як є: [start, end, lv, src]. Поділена — відрізки
    [start, end, lv, src, flag, orig, a0]: flag 'pr' — жовтий після червоного, orig — один рівень на всю
    тривогу за попереднім правилом (для уточнення вже надісланих довідок), a0 — початок тривоги.
    Якщо канал між червоним і жовтим рівнем оголосив відбій (а в наборі КМДА тривога одна), жовтий
    вважається новою тривогою, а не «жовтим після червоного»."""
    lev = [(t[:16], k) for t, k in events if k in ("r", "y", "end")]
    out = []
    for a in alerts:
        s, e, lv, src = a[0], a[1], a[2], a[3]
        lo = (dt.datetime.strptime(s, "%Y-%m-%dT%H:%M") - dt.timedelta(minutes=3)).strftime("%Y-%m-%dT%H:%M")
        hi = e or now_s
        seq, ends = [], []
        for t, k in lev:
            if lo <= t < hi:
                t = max(t, s)
                if k == "end":
                    if t > s:
                        ends.append(t)
                elif not seq or seq[-1][1] != k:
                    seq.append((t, k))
        if not seq:
            out.append([s, e, lv, src])
            continue
        kinds = [k for _, k in seq]
        orig = lv or kinds[-1]                      # попереднє правило: рівень набору КМДА або останній оголошений
        if lv == "r" and "r" not in kinds:          # червоний відомий, але час його оголошення — ні
            segs = [[s, e, "r"]]
        else:
            pts = [(s, kinds[0])] + seq[1:]
            segs = []
            for i, (t, k) in enumerate(pts):
                en = pts[i + 1][0] if i + 1 < len(pts) else e
                if en is not None and en <= t:
                    continue
                if segs and segs[-1][2] == k:
                    segs[-1][1] = en
                else:
                    segs.append([t, en, k])
        if len(segs) == 1 and segs[0][2] == orig:
            out.append([s, e, orig, src])
            continue
        prev = None
        for t, en, k in segs:
            pr = k == "y" and prev is not None and prev[2] == "r" and not any(prev[0] < x <= t for x in ends)
            out.append([t, en, k, src, "pr" if pr else "", orig, s])
            prev = (t, en, k)
    return out


def unsegment(alerts):
    """Зворотне до segment: відновлює тривоги [start, end, lv, src] з відрізків."""
    out, groups = [], {}
    for a in alerts:
        if len(a) >= 7:
            g = groups.get(a[6])
            if g is None:
                g = groups[a[6]] = [a[6], a[1], a[5], a[3]]
                out.append(g)
            else:
                g[1] = a[1]
        else:
            out.append(list(a[:4]))
    return out


def kmva_intervals(events):
    """Повний резерв часу тривог з каналу КМВА: від повідомлення про рівень до «Відбій» (рівень — останній оголошений)."""
    out, cur = [], None
    for t, lv in events:
        if lv == "end":
            if cur:
                cur[1] = t
                out.append(cur)
                cur = None
            continue
        if cur is None:
            cur = [t, None, lv]
        else:
            cur[2] = lv
    if cur:
        out.append(cur)
    return out


HEALTH = os.path.join(os.path.dirname(__file__), "..", "data", "health.json")


def main():
    off, kd, notes, warn = [], [], [], []
    src_ok = {"kmda": True, "kd": True, "kmva": True}
    portal = "dg"
    try:
        off, portal, _errs = official()
    except Exception as e:
        src_ok["kmda"] = False
        notes.append("КМДА: " + str(e))
    kd_src = "api"
    try:
        kd = kd_history()
    except Exception as e:
        notes.append("API історії «Київ Цифровий»: " + str(e)[:150])
        kd_src = "html"
        try:
            kd = kyiv_digital()
        except Exception as e2:
            src_ok["kd"] = False
            notes.append("kyiv.digital: " + str(e2))
    old = {}
    if os.path.exists(OUT):
        old = json.load(open(OUT, encoding="utf-8"))
    if not off:  # набір КМДА тимчасово недоступний — беремо офіційну частину з попереднього файлу
        off = [a[:3] for a in unsegment(old.get("alerts", [])) if a[3] == "kmda"]
    official_until = max((a[1] or a[0]) for a in off) if off else SINCE
    now = now_kyiv().replace(tzinfo=None)

    # Канал КМВА: рівень і час його зміни для всіх тривог; повний резерв часу, якщо «Київ Цифровий» мовчить
    cache = kmva_load()
    n0 = len(cache["events"])
    try:
        print("КМВА: нових подій", kmva_update(cache))
    except Exception as e:
        src_ok["kmva"] = False
        notes.append("КМВА t.me: " + str(e)[:150])
    all_events = [(t, k) for _, t, k in cache["events"]]
    since = (dt.datetime.strptime(official_until[:10], "%Y-%m-%d") - dt.timedelta(days=1)).strftime("%Y-%m-%d")
    events = [(t[:16], k) for t, k in all_events if t >= since]

    merged = [a + ["kmda"] for a in off]
    fresh = [a for a in kd if a[0] > official_until]  # «Київ Цифровий» — лише після останнього запису КМДА
    for a in fresh:
        merged.append(a + ["kd"])

    # Якщо «Київ Цифровий» відстає від КМВА більш ніж на 3 години — добираємо тривоги з КМВА
    kd_last = max([a[1] or a[0] for a in kd] or [SINCE])
    kmva_last = max([t for t, _ in events] or [SINCE])
    cutoff = max(official_until, kd_last)
    kd_dt = dt.datetime.fromisoformat(kd_last[:16]) if len(kd_last) >= 16 else dt.datetime.fromisoformat(kd_last[:10])  # SINCE — лише дата
    if events and (not src_ok["kd"] or kmva_last > (kd_dt + dt.timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M")):
        extra = [a for a in kmva_intervals(events) if a[0] > cutoff]
        if extra:
            src_ok["kd"] = False
            warn.append("Журнал «Київ Цифровий» не оновлюється (останній запис %s) — тривоги після нього взято з каналу КМВА." % kd_last.replace("T", " "))
            for a in extra:
                merged.append(a + ["kmva"])
    merged.sort(key=lambda a: a[0])
    merged = segment(merged, all_events, now.strftime("%Y-%m-%dT%H:%M"))
    if len(cache["events"]) != n0:
        with open(KMVA_CACHE, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, separators=(",", ":"))

    # Перевірка стану джерел
    if not src_ok["kmda"]:
        warn.append("Набір даних КМДА на data.gov.ua недоступний — використано збережену копію.")
    days_off = (now - dt.datetime.strptime(official_until[:10], "%Y-%m-%d")).days
    if days_off > 10:
        warn.append("КМДА не оновлювала набір даних %d днів (останній запис %s)." % (days_off, official_until[:10]))
    if not src_ok["kmva"]:
        warn.append("Канал КМВА недоступний — рівні свіжих тривог не визначено.")
    last_alert = max([a[1] or a[0] for a in merged] or [SINCE])
    if (now - dt.datetime.strptime(last_alert[:16], "%Y-%m-%dT%H:%M")).days >= 3:
        warn.append("За останні 3 доби жодної тривоги в даних (остання %s) — перевірте джерела." % last_alert.replace("T", " "))
    if any(not a[2] for a in merged if a[3] != "kmda" and a[0] > (now - dt.timedelta(days=2)).strftime("%Y-%m-%d")) and src_ok["kmva"]:
        notes.append("Є свіжі тривоги без рівня (КМВА не публікувала рівень).")

    health = {"day": now.strftime("%Y-%m-%d"), "ok": not warn, "warnings": warn,
              "sources_ok": src_ok, "official_until": official_until, "last_alert": last_alert}
    old_health = json.load(open(HEALTH, encoding="utf-8")) if os.path.exists(HEALTH) else {}
    if old_health != health:
        with open(HEALTH, "w", encoding="utf-8") as f:
            json.dump(health, f, ensure_ascii=False, indent=1)
    print("Стан:", "усе гаразд" if not warn else warn)

    result = {
        "updated": now.strftime("%Y-%m-%dT%H:%M"),
        "official_until": official_until,
        "sources": {
            "kmda": SRC_TEXT[portal],
            "kd": KD_TEXT[kd_src],
            "kmva": "Офіційний Telegram-канал Київської міської військової адміністрації (t.me/VA_Kyiv) — рівень загрози і час його зміни",
        },
        "notes": notes,
        "alerts": merged,
    }
    # Навіть без нових тривог оновлюємо файл щонайменше раз на 6 годин:
    # за полем updated сайт і розсилка бачать, що дані за минулі дні вже повні.
    stale = True
    if old.get("updated"):
        prev = dt.datetime.strptime(old["updated"], "%Y-%m-%dT%H:%M")
        stale = now - prev >= dt.timedelta(hours=6)
    if old.get("alerts") == merged and old.get("official_until") == official_until and not stale:
        print("Без змін")
        return 0
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, separators=(",", ":"))
    print("Оновлено:", len(merged), "тривог; офіційні дані до", official_until, notes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
