"""Фиксированные сценарии с известным смыслом, не случайная выборка пользователей."""
import argparse,csv,json,tempfile,platform,sys,sqlite3,hashlib
from pathlib import Path
from math import ceil
from time import perf_counter_ns
from collections import Counter
import fastapi,uvicorn
from core import Store
from agent import sample
BASE=Path(__file__).resolve().parent

def cases():
    attempts={1:[3]*2+[4]*2+[5]*6+[6]*5+[7]*5,
              0:[1]*6+[2]*5+[3]*4+[4]*3+[5]*2}
    delays={1:[4,7,9,10,12,15,16,19,21,24,26,29,30,34,41,46,52,60,68,82],
            0:[18,35,55,61,65,69,72,81,91,95,99,110,120,128,136,140,151,166,178,190]}
    for rule,profile in [('R1',attempts),('R2',delays)]:
        for label,values in profile.items():
            for i,v in enumerate(values,1):
                key="lab-"+hashlib.sha256(f"{rule}-{label}-{i:02d}".encode()).hexdigest()[:10]
                if rule=='R1':
                    events=[sample(f"{key}-{k}",'login.fail',15*k,key) for k in range(v)]
                    story='неразрешённая серия' if label else 'ошибки пользователя'
                else:
                    events=[sample(key+'-a','config.change',0,key),sample(key+'-b','service.restart',v,key)]
                    story='несогласованное изменение' if label else 'плановая работа'
                yield key,rule,label,story,v,events

def write_csv(p,rows):
    with p.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=rows[0].keys())
        writer.writeheader(); writer.writerows(rows)

def scores(count):
    tp,fp,fn,tn=[count[k] for k in ('TP','FP','FN','TN')]
    return dict(TP=tp,FP=fp,FN=fn,TN=tn,precision=round(tp/(tp+fp),5) if tp+fp else None,
        recall=round(tp/(tp+fn),5) if tp+fn else None,
        f1=round(2*tp/(2*tp+fp+fn),5) if 2*tp+fp+fn else None,
        fpr=round(fp/(fp+tn),5) if fp+tn else None)

def evaluate(out,tmp):
    allrows=[]; reports=[]; memberships=Counter()
    for rule,parameters in [('R1',[3,4,5,6]),('R2',[30,60,90])]:
        for v in parameters:
            s=Store(tmp/f"{rule}-{v}.db",**({'threshold':v} if rule=='R1' else {'pair':v}))
            count=Counter()
            for key,which,y,story,x,events in cases():
                if rule!=which: continue
                res=[s.ingest(e) for e in events]
                pred=int(any(r.get('rule')==rule for r in res))
                cell=('T' if pred==y else 'F')+('P' if pred else 'N')
                count[cell]+=1
                if (rule,v) in [('R1',5),('R2',60)]: memberships[cell]+=1
                allrows.append(dict(case=key,rule=rule,setting=v,context=story,value=x,label=y,prediction=pred,cell=cell))
            reports.append(dict(rule=rule,setting=v,**scores(count)))
    reports.append(dict(rule='micro',setting='5+60',**scores(memberships)))
    write_csv(out/'decisions.csv',allrows)
    write_csv(out/'metrics.csv',reports)
    with (out/'scenarios.jsonl').open('w',encoding='utf-8') as f:
        for key,rule,label,story,x,events in cases():
            f.write(json.dumps(dict(case=key,label=label,context=story,events=events),ensure_ascii=False)+'\n')
    return reports

def bench(out,tmp):
    # Один поток, реальная локальная HTTP-сессия, без работы оператора и Telegram.
    import socket,threading,time
    import httpx
    from app import make_app
    app=make_app(tmp/'timing.db')
    sock=socket.socket()
    sock.bind(('127.0.0.1',0))
    url=f"http://127.0.0.1:{sock.getsockname()[1]}"
    server=uvicorn.Server(uvicorn.Config(app,log_level='error',access_log=False,lifespan='off'))
    thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True)
    thread.start()
    measures=[]
    try:
        for _ in range(250):
            if server.started: break
            time.sleep(.02)
        if not server.started: raise RuntimeError("Не удалось запустить тестовый сервер")
        with httpx.Client(base_url=url,timeout=10,trust_env=False) as c:
            for i in range(-50,1000):
                k=i+50
                ev=sample(f"t{k}","login.fail",k%5*10,f"case{k//5}")
                start=perf_counter_ns()
                res=c.post("/api/events",json=ev)
                ns=perf_counter_ns()-start
                res.raise_for_status()
                opened=int(res.json().get("opened",False))
                if opened!=int(k%5==4): raise AssertionError("Сбой на серии")
                if i>=0: measures.append(dict(index=i+1,opened=opened,ns=ns))
    finally:
        server.should_exit=True
        thread.join(timeout=10)
        sock.close()
    write_csv(out/'latency.csv',measures)
    stats=[]
    for group in ('all','ordinary','opening'):
        vals=sorted(r['ns'] for r in measures if group=='all' or r['opened']==int(group=='opening'))
        stats.append(dict(group=group,n=len(vals),**{f'p{q}_ms':round(vals[ceil(q*len(vals)/100)-1]/1e6,3) for q in (50,95,99,100)}))
    write_csv(out/'latency_summary.csv',stats)
    return stats

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--out',type=Path,default=BASE/'results')
    out=p.parse_args().out
    out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        metrics=evaluate(out,Path(td))
        times=bench(out,Path(td))
    about=dict(python=sys.version.split()[0],os=platform.system(),machine=platform.machine(),
        fastapi=fastapi.__version__,uvicorn=uvicorn.__version__,sqlite=sqlite3.sqlite_version)
    (out/'environment.json').write_text(json.dumps(about,indent=2),encoding='utf-8')
    print(about)
    for row in metrics+times: print(row)
