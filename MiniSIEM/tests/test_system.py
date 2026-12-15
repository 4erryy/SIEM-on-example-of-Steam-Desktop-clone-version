from pathlib import Path
import sys
import unittest
import tempfile
import json
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from core import Store,Invalid,Conflict,normalize
from agent import sample,demo
from app import make_app
from notify import flush,deliver
from fastapi.testclient import TestClient

class Checks(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db=Path(self.temp.name)/"monitor.db"
        self.s=Store(self.db)
    def failures(self,times):
        return [self.s.ingest(sample(f"f{i}","login.fail",t)) for i,t in enumerate(times)]

    def test_demo_replay(self):
        for e in demo()*2: self.s.ingest(e)
        self.assertEqual(self.s.snapshot()['counts'],dict(events=10,active=2,closed=0,late=0))
        self.assertEqual([x['id'] for x in self.s.detail(1)['events']],['e01','e02','e04','e06','e07'])
        self.assertEqual([x['id'] for x in self.s.detail(2)['events']],['e05','e08'])
    def test_boundary_inclusive(self):
        a=self.failures([0,24,51,80,120])
        self.assertFalse(any('incident' in r for r in a[:-1]))
        self.assertEqual(a[-1]['rule'],'R1')
    def test_boundary_outside(self):
        self.assertNotIn('incident',self.failures([0,24,51,80,121])[-1])
    def test_group_by_host_and_user(self):
        self.failures([0,10,20,30])
        for h,u in [('lab-02','demo'),('lab-01','other')]:
            self.assertNotIn('incident',self.s.ingest(sample(h,'login.fail',40,h,u)))
    def test_time_normalization(self):
        e=sample('same','login.fail',0)
        self.s.ingest(e)
        other={**e,'time':'2026-12-01T12:00:00+03:00','host':'LAB-01','user':'DEMO'}
        self.assertEqual(self.s.ingest(other)['result'],'duplicate')
    def test_pair_boundary(self):
        for i,delay in enumerate((0,60,61)):
            host='h'+str(i)
            self.s.ingest(sample('c'+host,'config.change',1,host))
            r=self.s.ingest(sample('r'+host,'service.restart',1+delay,host))
            self.assertEqual('incident' in r,delay<=60)
    def test_pair_other_host(self):
        self.s.ingest(sample('c','config.change',0,'h1'))
        self.assertNotIn('incident',self.s.ingest(sample('r','service.restart',15,'h2')))
    def test_late_events_retained_not_counted(self):
        self.failures([0,10,30,40])
        r=self.s.ingest(sample('late','login.fail',20))
        self.assertEqual(r['result'],'late')
        self.assertEqual(self.s.snapshot()['counts'],dict(events=5,active=0,closed=0,late=1))
    def test_duplicate_conflict(self):
        self.s.ingest(demo()[0])
        with self.assertRaises(Conflict): self.s.ingest({**demo()[0],'user':'u2'})
    def test_one_open_and_linked_evidence(self):
        a=self.failures([0,1,2,3,4,5,6])
        self.assertEqual(sum(r.get('opened',False) for r in a),1)
        self.assertEqual(len(self.s.detail(1)['events']),7)
        self.assertEqual(len(flush(self.s)),1)
    def test_schema_rejection(self):
        for change in ({'password':'fictional'},{'time':'2026-12-01T00:00:00'},
                       {'host':'<x>'},{'source':'system'},{'kind':'other'},{'time':'2026-13-41T00:00:00Z'}):
            with self.assertRaises(Invalid): self.s.ingest({**demo()[0],**change})
        self.assertEqual(self.s.snapshot()['counts']['events'],0)
    def test_persistence_and_decision(self):
        self.failures(range(5))
        with self.assertRaises(Conflict): self.s.transition(1,'closed','confirmed')
        self.s.transition(1,'review')
        with self.assertRaises(Invalid): self.s.transition(1,'closed')
        self.s.transition(1,'closed','benign')
        card=Store(self.db).detail(1)
        self.assertEqual(card['verdict'],'benign')
        self.assertEqual([a['state'] for a in card['actions']],['new','review','closed'])
        self.assertTrue(self.s.ingest(sample("again","login.fail",5))["opened"])
    def test_notification_contract_and_retry(self):
        self.failures(range(5))
        def fake(req,timeout):
            d=json.loads(req.data)
            self.assertEqual(set(d),{'text','chat_id'})
            self.assertEqual(d['chat_id'],'42')
            self.assertNotIn('demo',d['text'])
            self.assertNotIn('lab-01',d['text'])
            self.assertTrue(req.full_url.endswith('/sendMessage'))
            return BytesIO(b'{"ok":true}')
        self.assertEqual(flush(self.s,lambda body:deliver(body,'123:stub','42',lambda *a,**k:BytesIO(b'{"ok":false}')))[0][1],'pending')
        self.assertEqual(flush(self.s,lambda body:deliver(body,'123:stub','42',fake))[0][1],'sent')
        self.assertEqual(flush(self.s),[])
    def test_parallel_replay(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            result=list(pool.map(self.s.ingest,[demo()[0]]*8))
        self.assertEqual(sum(r['result']=='duplicate' for r in result),7)
        self.assertEqual(self.s.snapshot()['counts']['events'],1)
    def test_http_and_user_flow(self):
        with TestClient(make_app(self.db)) as client:
            self.assertEqual(client.get('/').status_code,200)
            self.assertEqual(client.post('/demo').status_code,200)
            self.assertIn('e07',client.get('/incident/1').text)
            self.assertIn('В работе',client.post('/incident/1',data={'action':'review'}).text)
            self.assertIn('Штатная активность',client.post('/incident/1',data={'action':'benign'}).text)
            self.assertEqual(client.get('/api/incidents/1').json()['state'],'closed')
            self.assertEqual(client.get('/api/incidents/99').status_code,404)
            self.assertEqual(client.get('/api/summary').json()['counts']['active'],1)
    def test_http_rejection(self):
        with TestClient(make_app(self.db)) as c:
            self.assertEqual(c.post('/api/events',json=demo()[0]).status_code,200)
            self.assertEqual(c.post('/api/events',json={**demo()[0],'host':'other'}).status_code,409)
            self.assertEqual(c.post('/api/events',json={"token":"fictional"}).status_code,422)
            self.assertEqual(c.post('/api/events',content="{}",headers={"content-type":"text/plain"}).status_code,415)
            self.assertEqual(c.post('/api/events',json={"x":"s"*4100}).status_code,413)
            self.assertEqual(c.post('/demo',headers={'origin':'https://example.org'}).status_code,403)
            self.assertEqual(c.post('/api/events',content='{"x":1,"x":2}',headers={"content-type":"application/json"}).status_code,422)
            self.assertEqual(c.get('/api/summary').json()['counts']['events'],1)
if __name__=="__main__": unittest.main()
