"""Преобразование учебных записей после EventCollector.enrich. Только тестовые метаданные."""
from datetime import datetime,timezone
from pathlib import Path
from math import isfinite
import json,argparse
from core import Invalid,normalize

def convert(record):
    if not isinstance(record,dict) or record.get("source")!="agent":
        raise Invalid("Нужна запись учебного агента")
    allowed={"id","host","kind","user","timestamp","source"}
    if set(record)-allowed or not {"id","host","kind","timestamp"}.issubset(record):
        raise Invalid("Недопустимый набор полей")
    t=record["timestamp"]
    if type(t) not in (int,float) or not 946684800<=t<4102444800 or not isfinite(t):
        raise Invalid("Ожидалось время Unix в секундах за 2000–2099 гг.")
    ev={k:record[k] for k in ("id","host","kind","user") if k in record}
    ev["source"]="system" if ev["kind"]=="service.restart" else "steamlab"
    ev["time"]=datetime.fromtimestamp(int(t),timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    normalize(ev)
    return ev

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("source_file",type=Path)
    p.add_argument("output_file",type=Path)
    args=p.parse_args()
    try:
        lines=args.source_file.read_text(encoding="utf-8-sig").splitlines()
        data=[convert(json.loads(s)) for s in lines if s.strip()]
        with args.output_file.open("x",encoding="utf-8") as f:
            for e in data: f.write(json.dumps(e)+"\n")
        print(f"Преобразовано записей: {len(data)}")
    except (OSError,ValueError) as err:
        p.exit(1,f"Ошибка преобразования: {err}\n")
