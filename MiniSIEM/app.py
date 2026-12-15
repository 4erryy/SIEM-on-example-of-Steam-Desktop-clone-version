"""Интерфейс локальной лаборатории. Внешние службы не требуются."""
from html import escape
import json
from pathlib import Path
from urllib.parse import parse_qs
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.middleware.trustedhost import TrustedHostMiddleware
from core import Store,Invalid,Conflict,DEFAULT_DB,NAMES,LABEL,CLOSE,iso
from agent import demo

BASE=Path(__file__).resolve().parent
STATUS={"new":"Новый","review":"В работе","closed":"Закрыт"}
def make_app(path):
    store=Store(path)
    api=FastAPI(title="Mini-SIEM",docs_url=None,redoc_url=None,openapi_url=None)
    api.state.store=store
    api.add_middleware(TrustedHostMiddleware,allowed_hosts=["127.0.0.1","localhost","testserver"])
    @api.middleware("http")
    async def local_only(req, call_next):
        origin=req.headers.get("origin")
        if req.method=="POST" and origin and origin!=f"{req.url.scheme}://{req.url.netloc}":
            return JSONResponse({"error":"Запрос с другого сайта"},403)
        if req.method=="POST" and req.headers.get("sec-fetch-site")=="cross-site":
            return JSONResponse({"error":"Недопустимый источник"},403)
        res=await call_next(req)
        res.headers["Cache-Control"]="no-store"
        res.headers["Content-Security-Policy"]="default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
        return res
    @api.exception_handler(Invalid)
    async def bad(req,exc): return JSONResponse({"error":str(exc)},422)
    @api.exception_handler(Conflict)
    async def conflict(req,exc): return JSONResponse({"error":str(exc)},409)
    @api.exception_handler(KeyError)
    async def missing(req,exc): return JSONResponse({"error":"Карточка не найдена"},404)

    async def read_body(req):
        body=bytearray()
        async for part in req.stream():
            if len(body)+len(part)>4096: raise HTTPException(413,"Размер запроса больше 4096 байт")
            body.extend(part)
        return bytes(body)

    async def payload(req):
        if req.headers.get("content-type","").split(";")[0].strip()!="application/json":
            raise HTTPException(415,"Ожидался JSON")
        def unpack(pairs):
            obj=dict(pairs)
            if len(obj)!=len(pairs): raise Invalid("Повтор поля JSON")
            return obj
        try: return json.loads(await read_body(req),object_pairs_hook=unpack)
        except (json.JSONDecodeError,UnicodeDecodeError,RecursionError): raise Invalid("Некорректный JSON") from None

    @api.post("/api/events")
    async def new_event(req:Request): return store.ingest(await payload(req))
    @api.get("/api/summary")
    def summary(): return store.snapshot()
    @api.get("/api/incidents/{iid}")
    def incident(iid:int): return store.detail(iid)
    @api.post("/api/incidents/{iid}")
    async def change(iid:int,req:Request):
        d=await payload(req)
        if not isinstance(d,dict) or set(d)-{"state","verdict"} or not all(isinstance(s,str) for s in d.values()):
            raise Invalid("Проверьте поля статуса")
        return store.transition(iid,d.get("state",""),d.get("verdict",""))

    @api.get("/style.css")
    def css(): return Response((BASE/"style.css").read_text(encoding="utf-8"),media_type="text/css")

    @api.get("/",response_class=HTMLResponse)
    def home():
        s=store.snapshot()
        cards="".join(f'<div><span>{title}</span><b>{s["counts"][key]}</b></div>'
            for key,title in [("events","События"),("active","Открытые инциденты"),("closed","Закрытые"),("late","Опоздавшие события")])
        incidents="".join(f"""<tr><td><a href="/incident/{i['id']}">#{i['id']} · {i['rule']}</a></td>
            <td><a href="/incident/{i['id']}">{NAMES[i['rule']]}</a></td><td>{i['host']}</td>
            <td>{i['actor'] or '—'}</td><td>{i['n']}</td><td>{badge(i['state'])}</td></tr>""" for i in s['incidents'])
        inside=f"""<header><div><h1>Мониторинг</h1><p>Учебный стенд SteamLab · время UTC</p></div>
        <form method="post" action="/demo"><button>Загрузить пример</button></form></header>
        <div class="cards">{cards}</div><h2>Инциденты</h2>"""
        inside+=table(["Номер","Правило","Узел","Пользователь","События","Статус"],incidents,"Инцидентов пока нет. Загрузите пример или запустите агент.")
        inside+="<h2>Журнал событий</h2>"+events_table(s["events"])
        return layout("Мониторинг",inside+f'<p>Показаны последние 100 записей каждого списка. <a href="/">Обновить</a></p>')

    @api.post("/demo")
    def load_demo():
        for ev in demo(): store.ingest(ev)
        return RedirectResponse("/",303)

    @api.get("/incident/{iid}",response_class=HTMLResponse)
    def view(iid:int):
        d=store.detail(iid)
        form=f'<form method="post" action="/incident/{iid}">'
        if d["state"]=="new":
            form+='<button name="action" value="review">Принять в работу</button>'
        elif d["state"]=="review":
            form+='<button name="action" value="confirmed">Подтвердить и закрыть</button> <button class="light" name="action" value="benign">Штатная активность</button>'
        else: form+=f'<strong>{CLOSE[d["verdict"]]}</strong>'
        form+="</form>"
        inner=f"""<p><a href="/">← Все инциденты</a></p><header><div><p>Карточка #{iid} · {d['rule']} · {d['host']} · {badge(d['state'])}</p>
        <h1>{NAMES[d['rule']]}</h1></div>{form}</header>"""
        inner+='<h2>Связанные события</h2>'+events_table(d["events"])
        inner+='<h2>История действий</h2>'+table(["Время сервера, UTC","Состояние","Решение"],"".join(
            f'<tr><td>{a["changed"]}</td><td>{STATUS[a["state"]]}</td><td>{CLOSE.get(a["verdict"],"—")}</td></tr>' for a in d["actions"]))
        note=d["notification"]
        return layout(f"Инцидент {iid}",inner+f'<h2>Уведомление</h2><section>{escape(note["body"])}<p>Статус очереди: {note["status"]}</p></section>')

    @api.post("/incident/{iid}")
    async def act(iid:int,req:Request):
        body=(await read_body(req)).decode("utf-8",errors="replace")
        action=parse_qs(body).get("action",[""])[0]
        if action=="review": store.transition(iid,"review")
        elif action in CLOSE: store.transition(iid,"closed",action)
        else: raise Invalid("Неизвестное действие")
        return RedirectResponse(f"/incident/{iid}",303)
    return api

def table(headers,rows,empty="Нет событий"):
    head="".join(f"<th>{h}</th>" for h in headers)
    if not rows: return f'<section>{empty}</section>'
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>'

def events_table(events):
    return table(["ID","Время события, UTC","Источник","Узел","Пользователь","Действие"],
        "".join(f"""<tr><td>{e['id']}</td><td>{iso(e['ts']).replace('T',' ')[:-1]}</td>
        <td>{e['source']}</td><td>{e['host']}</td><td>{e['actor'] or '—'}</td><td>{LABEL[e['kind']]}
        {' · опоздание' if e['late'] else ''}</td></tr>""" for e in events))

def badge(state): return f'<span class="badge {state}">{STATUS[state]}</span>'

def layout(title,inside):
    return f"""<!doctype html><html lang="ru"><head><meta charset="UTF-8"><title>{title} — Mini-SIEM</title>
    <meta name="viewport" content="width=device-width, initial-scale=1"><link rel="stylesheet" href="/style.css"></head>
    <body><nav><a href="/">Mini-SIEM</a><span>Локальный режим</span></nav><main>{inside}</main></body></html>"""

def serve():
    import uvicorn,argparse
    p=argparse.ArgumentParser()
    p.add_argument("--db",type=Path,default=DEFAULT_DB)
    p.add_argument("--port",type=int,default=8090)
    args=p.parse_args()
    uvicorn.run(make_app(args.db),host="127.0.0.1",port=args.port,access_log=False)
if __name__=="__main__": serve()
