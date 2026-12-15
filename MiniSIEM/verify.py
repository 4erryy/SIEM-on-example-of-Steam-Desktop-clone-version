"""Независимая сверка файлов опыта. Не импортирует реализацию коррелятора."""
import argparse,csv,json
from pathlib import Path
from datetime import datetime
from collections import Counter
from math import ceil
from statistics import median

def rows(path):
    with path.open(encoding='utf-8-sig',newline='') as f: return list(csv.DictReader(f))

def check(test,msg):
    if not test: raise ValueError(msg)

def reference(events,rule,k):
    # В каждом эпизоде один узел. Полный перебор по отсортированным временам.
    t=[int(datetime.fromisoformat(e['time'].replace('Z','+00:00')).timestamp()) for e in events]
    check(t==sorted(t) and len({e['host'] for e in events})==1,'Нарушена изоляция эпизода')
    if rule=='R1':
        check(all(e['kind']=='login.fail' for e in events) and len({e['user'] for e in events})==1,'Данные R1')
        return any(t[i+k-1]-t[i]<=120 for i in range(len(t)-k+1))
    check([e['kind'] for e in events]==['config.change','service.restart'],'Данные R2')
    return t[1]-t[0]<=k

def verify(src):
    for control in (False,True):
        data='control' if control else 'scenarios'
        prefix='control_' if control else ''
        episodes=[json.loads(line) for line in (src/(data+'.jsonl')).read_text(encoding="utf-8").splitlines()]
        by_id={s['case']:s for s in episodes}
        check(len(by_id)==len(episodes)==(400 if control else 80),'Количество эпизодов')
        decisions=rows(src/(prefix+'decisions.csv'))
        seen=set()
        counts=Counter()
        for d in decisions:
            s=by_id[d['case']]
            rule=d['rule']
            k=int(d.get('setting',5 if rule=='R1' else 60))
            key=(d['case'],rule,k)
            check(key not in seen,'Повтор решения')
            seen.add(key)
            pred=reference(s['events'],rule,k)
            y=s['label']
            cell=('T' if pred==bool(y) else 'F')+('P' if pred else 'N')
            check(y==int(d['label']) and int(d['prediction'])==int(pred) and cell==d['cell'],str(key))
            counts[(rule,k,cell)]+=1
            if (rule,k) in [('R1',5),('R2',60)]: counts[('micro',0,cell)]+=1
        check(len(seen)==(400 if control else 280),'Не хватает решений')
        for d in rows(src/(prefix+'metrics.csv')):
            rule=d['rule']
            k=0 if rule=='micro' else int(d.get('setting',5 if rule=='R1' else 60))
            for cell in ('TP','FP','FN','TN'):
                check(int(d[cell])==counts[rule,k,cell],str(d))
        print(data,':',len(episodes),'episodes,',len(seen),'decisions OK')
    samples=rows(src/'latency.csv')
    check(len(samples)==1000,'Количество измерений')
    for s in rows(src/'latency_summary.csv'):
        g=s['group']
        ns=sorted(int(r['ns']) for r in samples if g=='all' or int(r['opened'])==int(g=='opening'))
        check(len(ns)==int(s['n']),'Размер группы')
        for q in (50,95,99,100):
            check(round(ns[ceil(q*len(ns)/100)-1]/1e6,3)==float(s[f'p{q}_ms']),'Квантиль')
    print('latency: 1000 samples OK')

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('folder',type=Path,nargs='?',default=Path(__file__).resolve().parent/'evidence')
    verify(p.parse_args().folder)
