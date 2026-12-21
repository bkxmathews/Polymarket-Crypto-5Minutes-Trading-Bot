import sys,os,asyncio,runpy,inspect
if os.path.exists(".git") or os.path.exists(".env") or not os.path.isfile("bot.py"): raise SystemExit("Use fresh git archive without .env")
sys.path.insert(0,os.getcwd())
def guard(event,args):
 if event in ('socket.connect','socket.getaddrinfo','subprocess.Popen'):raise PermissionError('offline')
sys.addaudithook(guard)
if sys.argv[1]=='pytest':
 import pytest
 sys.exit(pytest.main(sys.argv[2:]))
if sys.argv[1]=='probe':runpy.run_path(os.path.join(os.path.dirname(__file__),'probe.py'));sys.exit()
for path in sys.argv[1:]:
 try:d=runpy.run_path(path)
 except Exception as e:print('CHECK',path,type(e).__name__,str(e)[:120]);continue
 for k,f in d.items():
  if k.startswith('test_') and inspect.iscoroutinefunction(f):
   try:r=asyncio.run(asyncio.wait_for(f(),15))
   except Exception as e:r=type(e).__name__
   print('CHECK',path,k,r,flush=True)
