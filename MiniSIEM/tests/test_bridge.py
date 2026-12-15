from pathlib import Path
from datetime import datetime
import sys,unittest,json
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from bridge import convert
from core import Invalid
from agent import demo

class BridgeChecks(unittest.TestCase):
    def test_metadata_import(self):
        path=Path(__file__).resolve().parents[1]/"examples"/"agent.jsonl"
        events=[convert(json.loads(s)) for s in path.read_text().splitlines()]
        self.assertEqual(events,demo())

    def test_unexpected_fields_blocked(self):
        e={"timestamp":1796115600,"source":"agent","id":"a1","host":"lab","kind":"login.ok","user":"demo"}
        for change in ({"message":"test"},{"timestamp":-100},{"timestamp":True},{"source":"unknown"}):
            with self.assertRaises(Invalid): convert({**e,**change})
