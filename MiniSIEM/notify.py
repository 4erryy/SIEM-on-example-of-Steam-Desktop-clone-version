"""Отдельный обработчик очереди. Без --send только показывает локальные сообщения."""
import argparse
import os
import json
import re
from urllib import request
from pathlib import Path
from core import Store, DEFAULT_DB

def deliver(body,token,chat,transport=request.urlopen):
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]+",token) or not re.fullmatch(r"-?\d+",chat):
        raise ValueError("Неверная конфигурация")
    req=request.Request("https://api.telegram.org/bot"+token+"/sendMessage",
        data=json.dumps({"chat_id":chat,"text":body},ensure_ascii=False).encode(),
        headers={"Content-Type":"application/json"})
    with transport(req,timeout=8) as resp:
        if not json.load(resp).get("ok"): raise RuntimeError("Нет подтверждения")

def flush(store,send=None):
    rows=store.rows("SELECT * FROM outbox WHERE status='pending' ORDER BY incident")
    result=[]
    for row in rows:
        iid=row["incident"]
        if send is None:
            result.append((iid,"preview",row["body"]))
            continue
        with store.transaction() as db:
            changed=db.execute("UPDATE outbox SET status='sending' WHERE incident=? AND status='pending'",(iid,)).rowcount
        if not changed: continue
        try:
            send(row["body"])
            state="sent"
        except Exception:
            state="pending"
        with store.transaction() as db:
            db.execute("UPDATE outbox SET status=? WHERE incident=?",(state,iid))
        result.append((iid,state,row["body"]))
    return result

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--db",type=Path,default=DEFAULT_DB)
    p.add_argument("--send",action="store_true",help="Явно отправить ожидающие уведомления в Telegram")
    args=p.parse_args()
    send=None
    if args.send:
        token,chat=os.getenv("TG_TOKEN"),os.getenv("TG_CHAT_ID")
        if not token or not chat: p.error("Задайте TG_TOKEN и TG_CHAT_ID")
        send=lambda body:deliver(body,token,chat)
    for row in flush(Store(args.db),send): print(*row)
