import sqlite3, json, os

for uid in ("1", "13", "14", "10", "5"):
    p = f"/opt/runnercoach/users/{uid}/data/garmin.db"
    if not os.path.exists(p):
        continue
    c = sqlite3.connect(p)
    print("==", uid)
    print("months", c.execute(
        "select substr(date,1,7),count(*) from activities group by 1 order by 1"
    ).fetchall())
    print("details", c.execute("select count(*) from activity_detail").fetchone())
    print("routes", c.execute(
        "select count(*) from activity_detail where payload like '%\"route\":%'"
    ).fetchone())
    cfg = os.path.join(os.path.dirname(p), "..", "config.json")
    try:
        keys = list(json.load(open(cfg)).keys())
        print("cfg keys", keys)
    except Exception as exc:
        print("cfg", exc)
