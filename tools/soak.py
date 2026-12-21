"""Public GET only. Private temporary SQLite ledger, no personal configuration."""
import sys
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parents[1]))
import tempfile,time,json
from practice.engine import Engine
from practice.ledger import Ledger
from practice.risk import command
from practice.market import ASSETS
s=Ledger(tempfile.mkdtemp()+'/db')
s.recover()
command(s,'SAVE',dict(assets=list(ASSETS)))
command(s,'RUN')
e=Engine(s)
t=time.monotonic()
for k in range(36):
 if k:time.sleep(8)
 e.cycle()
 with s.tx(False) as db:
  print(round(time.monotonic()-t,2),[(a,json.loads(d)['reason']) for a,d in db.execute('select asset,data from decisions order by id desc limit 7')],flush=True)
  if k==35:
   print([tuple(r) for r in db.execute('select state,count(*) from orders group by state')], db.execute('select count(*) from results').fetchone()[0],db.execute('pragma integrity_check').fetchone()[0])
