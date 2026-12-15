"""Учебный коррелятор. Обрабатывает только метаданные событий стенда."""
from contextlib import contextmanager, closing
from datetime import datetime, timezone
from pathlib import Path
import re
import sqlite3

BASE = Path(__file__).resolve().parent
DEFAULT_DB = BASE / "data" / "monitor.db"
R1, R2 = "R1", "R2"
NAMES = {R1: "Серия отказов входа", R2: "Перезапуск после изменения конфигурации"}
LABEL = {"login.fail":"Отказ входа", "login.ok":"Успешный вход",
         "config.change":"Изменение конфигурации", "service.restart":"Перезапуск службы"}
TYPES = {"steamlab":{"login.fail","login.ok","config.change"}, "system":{"service.restart"}}
ACTIONS = {"new":("review","Принять в работу"), "review":("closed","Закрыть")}
CLOSE = {"confirmed":"Подтверждено", "benign":"Штатная активность"}
FIELDS = {"id","source","host","kind","time"}
IDENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,47}")
STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)")
WINDOW = 120
PAIR = 60
THRESHOLD = 5

class Invalid(ValueError):
    pass

class Conflict(Exception):
    pass

def iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")

def normalize(raw):
    if not isinstance(raw,dict) or not FIELDS.issubset(raw):
        raise Invalid("Не хватает обязательных полей")
    if any(not isinstance(v,str) for v in raw.values()):
        raise Invalid("Значения полей должны быть строками")
    source, kind = raw["source"], raw["kind"]
    if source not in TYPES or kind not in TYPES[source]:
        raise Invalid("Недопустимая пара источника и типа")
    login = kind.startswith("login.")
    if set(raw) != FIELDS | ({"user"} if login else set()):
        raise Invalid("Проверьте набор полей и наличие user для входа")
    if not all(IDENT.fullmatch(raw[k]) for k in ("id","host") + (("user",) if login else ())):
        raise Invalid("Некорректный идентификатор")
    if not STAMP.fullmatch(raw["time"]):
        raise Invalid("Нужно время до секунды с Z или смещением")
    try:
        dt=datetime.fromisoformat(raw["time"].replace("Z","+00:00"))
        if not 2000 <= dt.year <= 2099:
            raise ValueError
        ts=int(dt.timestamp())
    except (ValueError, OverflowError, OSError):
        raise Invalid("Некорректная дата") from None
    return (raw["id"],source,raw["host"].lower(),kind,raw.get("user","").lower(),ts)

SQL = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS events(
 id TEXT PRIMARY KEY, source TEXT NOT NULL, host TEXT NOT NULL, kind TEXT NOT NULL,
 actor TEXT NOT NULL, ts INTEGER NOT NULL, received TEXT NOT NULL, late INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS stream ON events(host,actor,late,ts);
CREATE INDEX IF NOT EXISTS rule_lookup ON events(host,actor,kind,late,ts);
CREATE TABLE IF NOT EXISTS incidents(
 id INTEGER PRIMARY KEY, rule TEXT NOT NULL, host TEXT NOT NULL, actor TEXT NOT NULL,
 ts INTEGER NOT NULL, state TEXT NOT NULL, verdict TEXT NOT NULL DEFAULT '',
 created TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS active ON incidents(rule,host,actor) WHERE state != 'closed';
CREATE TABLE IF NOT EXISTS evidence(
 incident INTEGER REFERENCES incidents(id), event TEXT REFERENCES events(id),
 PRIMARY KEY(incident,event));
CREATE TABLE IF NOT EXISTS actions(
 num INTEGER PRIMARY KEY, incident INTEGER REFERENCES incidents(id), state TEXT NOT NULL,
 verdict TEXT NOT NULL, changed TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outbox(
 incident INTEGER PRIMARY KEY REFERENCES incidents(id), body TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'pending');
"""

class Store:
    def __init__(self,path=DEFAULT_DB,threshold=THRESHOLD,pair=PAIR):
        self.path=Path(path)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        if threshold<1 or pair<0: raise ValueError("Недопустимое правило")
        self.threshold,self.pair=threshold,pair
        with closing(self.connect()) as db:
            db.executescript(SQL)

    def connect(self):
        db=sqlite3.connect(self.path,timeout=5)
        db.row_factory=sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @contextmanager
    def transaction(self):
        with closing(self.connect()) as db:
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db

    def rows(self,sql,params=()):
        with closing(self.connect()) as db:
            return [dict(r) for r in db.execute(sql,params)]

    def _match(self,db,event):
        eid,_,host,kind,user,t=event
        if kind=="login.fail":
            ids=[r[0] for r in db.execute(
                """SELECT id FROM events WHERE host=? AND actor=? AND kind='login.fail'
                   AND late=0 AND ts BETWEEN ? AND ? ORDER BY ts DESC,rowid DESC LIMIT ?""",
                (host,user,t-WINDOW,t,self.threshold))]
            if len(ids)==self.threshold:
                return R1, ids[::-1]
        if kind=="service.restart":
            row=db.execute("""SELECT id FROM events WHERE host=? AND actor=''
                AND kind='config.change' AND late=0 AND ts BETWEEN ? AND ?
                ORDER BY ts DESC,rowid DESC LIMIT 1""",(host,t-self.pair,t)).fetchone()
            if row:
                return R2,[row[0],eid]
        return None,[]

    def ingest(self,raw):
        event=normalize(raw)
        eid,source,host,kind,user,t=event
        with self.transaction() as db:
            known=db.execute("SELECT id,source,host,kind,actor,ts FROM events WHERE id=?",(eid,)).fetchone()
            if known:
                if tuple(known)!=event:
                    raise Conflict("Идентификатор уже занят другим событием")
                return {"result":"duplicate","id":eid}
            last=db.execute("SELECT max(ts) FROM events WHERE host=? AND actor=? AND late=0",
                            (host,user)).fetchone()[0]
            late=last is not None and t<last
            db.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?,?)",(*event,now(),int(late)))
            result={"result":"late" if late else "stored","id":eid}
            if late: return result
            rule,ids=self._match(db,event)
            if not rule: return result
            active=db.execute("""SELECT id FROM incidents WHERE rule=? AND host=?
                               AND actor=? AND state!='closed'""",(rule,host,user)).fetchone()
            if active:
                iid=active[0]
            else:
                iid=db.execute("""INSERT INTO incidents(rule,host,actor,ts,state,created)
                    VALUES(?,?,?,?,'new',?)""",(rule,host,user,t,now())).lastrowid
                db.execute("INSERT INTO actions(incident,state,verdict,changed) VALUES(?,'new','',?)",
                           (iid,now()))
                body=f"Mini-SIEM · #{iid} · {rule} · {NAMES[rule]} · {iso(t)}"
                db.execute("INSERT INTO outbox(incident,body) VALUES(?,?)",(iid,body))
            db.executemany("INSERT OR IGNORE INTO evidence VALUES(?,?)",[(iid,s) for s in ids])
            return {**result, "incident":iid,"rule":rule,"opened":not bool(active)}

    def transition(self,iid,state,verdict=""):
        with self.transaction() as db:
            row=db.execute("SELECT state FROM incidents WHERE id=?",(iid,)).fetchone()
            if not row: raise KeyError(iid)
            if row[0] not in ACTIONS or ACTIONS[row[0]][0]!=state:
                raise Conflict("Переход не разрешён для текущего статуса")
            if (state=="closed" and verdict not in CLOSE) or (state!="closed" and verdict):
                raise Invalid("Для закрытия выберите результат проверки")
            db.execute("UPDATE incidents SET state=?, verdict=? WHERE id=?",(state,verdict,iid))
            db.execute("INSERT INTO actions(incident,state,verdict,changed) VALUES(?,?,?,?)",
                       (iid,state,verdict,now()))
        return {"incident":iid,"state":state,"verdict":verdict}

    def detail(self,iid):
        rows=self.rows("SELECT * FROM incidents WHERE id=?",(iid,))
        if not rows: raise KeyError(iid)
        return {**rows[0],"events":self.rows("""SELECT e.* FROM events e JOIN evidence v ON e.id=v.event
             WHERE v.incident=? ORDER BY e.ts,e.rowid""",(iid,)),
             "actions":self.rows("SELECT * FROM actions WHERE incident=? ORDER BY num",(iid,)),
             "notification":self.rows("SELECT * FROM outbox WHERE incident=?",(iid,))[0]}

    def snapshot(self):
        return {"counts":self.rows("""SELECT (SELECT count(*) FROM events) AS events,
            (SELECT count(*) FROM incidents WHERE state!='closed') AS active,
            (SELECT count(*) FROM incidents WHERE state='closed') AS closed,
            (SELECT count(*) FROM events WHERE late=1) AS late""")[0],
            "incidents":self.rows("""SELECT i.*, count(v.event) AS n FROM incidents i
             JOIN evidence v ON i.id=v.incident GROUP BY i.id ORDER BY i.id DESC LIMIT 100"""),
            "events":self.rows("SELECT * FROM events ORDER BY rowid DESC LIMIT 100")}
