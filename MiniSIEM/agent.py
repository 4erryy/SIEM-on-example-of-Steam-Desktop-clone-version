"""Источник учебных событий и локальный клиент. Не читает системные файлы или учётные данные."""
from datetime import datetime, timezone
from pathlib import Path
from urllib import request, error
import argparse
import json

BASE=Path(__file__).resolve().parent
T0=int(datetime(2026,12,1,9,0,tzinfo=timezone.utc).timestamp())

def sample(eid,kind,delta,host="lab-01",user="demo"):
    t=datetime.fromtimestamp(T0+delta,timezone.utc).isoformat().replace("+00:00","Z")
    ev={"id":eid,"source":"system" if kind=="service.restart" else "steamlab",
        "time":t,"kind":kind,"host":host}
    if kind.startswith("login."): ev["user"]=user
    return ev

def demo():
    return [sample('e01','login.fail',0),sample('e02','login.fail',20),
            sample('e03','login.ok',23,'lab-02','user2'),
            sample('e04','login.fail',40),sample('e05','config.change',50),
            sample('e06','login.fail',60),sample('e07','login.fail',80),
            sample('e08','service.restart',90),
            sample('e09','login.fail',95,'lab-02','user2'),
            sample('e10','service.restart',110,'lab-02')]

def send(event,port=8090):
    data=json.dumps(event).encode()
    req=request.Request(f'http://127.0.0.1:{port}/api/events',data=data,
                        headers={'Content-Type':'application/json'})
    opener=request.build_opener(request.ProxyHandler({}))
    try:
        with opener.open(req,timeout=8) as response:
            return json.load(response)
    except error.HTTPError as ex:
        raise RuntimeError(f"HTTP {ex.code}: {ex.read().decode('utf-8')}") from None
    except error.URLError:
        raise RuntimeError("Сервер недоступен. Проверьте запуск и номер порта.") from None

if __name__=="__main__":
    p=argparse.ArgumentParser(description="Агент передачи тестовых событий на 127.0.0.1")
    p.add_argument("file",type=Path,nargs="?",default=BASE/"examples"/"demo.jsonl")
    p.add_argument("--port",default=8090,type=int)
    args=p.parse_args()
    try:
        for i,line in enumerate(args.file.read_text(encoding="utf-8-sig").splitlines(),1):
            if line.strip():
                print(i,send(json.loads(line),args.port))
    except (ValueError,OSError,RuntimeError) as exc:
        p.exit(1,f"Ошибка: {exc}\n")
