"""Запуск демонстрации в чистой БД без удаления или изменения предыдущих данных."""
import argparse
from datetime import datetime
from pathlib import Path
import tempfile
import threading
import time
import webbrowser
import uvicorn
from app import make_app
from agent import demo,send

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--port",type=int,default=8090)
    parser.add_argument("--no-browser",action="store_true")
    args=parser.parse_args()
    folder=Path(__file__).resolve().parent/"data"
    folder.mkdir(exist_ok=True)
    run=Path(tempfile.mkdtemp(prefix=datetime.now().strftime("demo-%Y%m%d-%H%M%S-"),dir=folder))
    db=run/"monitor.db"
    srv=uvicorn.Server(uvicorn.Config(make_app(db),host="127.0.0.1",port=args.port,access_log=False))
    def fill():
        for _ in range(300):
            if srv.started: break
            time.sleep(.05)
        else: return
        try:
            for ev in demo(): send(ev,args.port)
            url=f"http://127.0.0.1:{args.port}/"
            print(f"Готово: {url}\nБаза данных: {db}",flush=True)
            if not args.no_browser: webbrowser.open(url)
        except RuntimeError as err: print(err,flush=True)
    threading.Thread(target=fill,daemon=True).start()
    srv.run()
if __name__=="__main__": main()
