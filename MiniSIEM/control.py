"""Проверка зафиксированных параметров при иной доле положительных сценариев."""
from random import Random
from collections import Counter
import json,tempfile,argparse
from pathlib import Path
from core import Store
from agent import sample
from evaluate import scores,write_csv,BASE

SEED=20261214

def run(out):
    out.mkdir(exist_ok=True,parents=True)
    records,streams,summaries=[],[],[]
    rng=Random(SEED)
    overall=Counter()
    with tempfile.TemporaryDirectory() as td:
        s=Store(Path(td)/'control.db')
        for rule in ['R1','R2']:
            counts=Counter()
            labels=[1]*20+[0]*180
            rng.shuffle(labels)
            for i,y in enumerate(labels):
                key=f"check-{rule}-{i:03d}"
                # Сначала задается контекст. Наблюдаемые события зависят от него, но диапазоны пересекаются.
                if rule=='R1':
                    n=rng.randint(4,8) if y else rng.choices([1,2,3,4,5,6],[50,25,12,8,4,1])[0]
                    ts=sorted(rng.sample(range(151),n))
                    events=[sample(f'{key}-{j}','login.fail',t,key) for j,t in enumerate(ts)]
                else:
                    lag=rng.randint(0,85) if y else rng.randint(40,360)
                    events=[sample(key+'-a','config.change',0,key),sample(key+'-b','service.restart',lag,key)]
                got=any([s.ingest(e).get('rule')==rule for e in events])
                cell=('T' if got==bool(y) else 'F')+('P' if got else 'N')
                counts[cell]+=1
                records.append(dict(case=key,rule=rule,label=y,prediction=int(got),cell=cell))
                streams.append(dict(case=key,rule=rule,label=y,events=events))
            summaries.append(dict(rule=rule,**scores(counts)));overall.update(counts)
    summaries.append(dict(rule='micro',**scores(overall)))
    write_csv(out/'control_decisions.csv',records)
    write_csv(out/'control_metrics.csv',summaries)
    with (out/'control.jsonl').open('w',encoding='utf-8') as f:
        for record in streams: f.write(json.dumps(record)+'\n')
    print("seed",SEED,"events",sum(len(q['events']) for q in streams))
    for row in summaries: print(row)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--out',type=Path,default=BASE/'results')
    run(p.parse_args().out)
