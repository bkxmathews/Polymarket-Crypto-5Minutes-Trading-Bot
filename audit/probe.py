import asyncio,os,time,threading,httpx,sys,runpy
from unittest.mock import Mock,AsyncMock,patch
from types import SimpleNamespace as N
from decimal import Decimal as D
from concurrent.futures import ThreadPoolExecutor
import bot as b
from easy_app.stats import compute_stats,load_trades
from pathlib import Path
from execution.risk_engine import RiskEngine
run=asyncio.run
S=b.IntegratedBTCStrategy
def check(label,value,expected):
 print("OBS",label,repr(value),flush=True)
 assert value==expected,(label,value,expected)
def fresh():
 s=S(enable_grafana=False,simulation=True)
 s._latest_spot_price=D(100)
 s._predictor_enabled=True
 s._predictor_fetch_candle_context=AsyncMock(return_value=None)
 s._predictor=Mock(prices=[],predict=Mock(return_value=('UP',3)))
 s._predictors={'btc':s._predictor}
 s._predictor_submit_next_round_immediately=Mock()
 s._schedule_redeem_on_win=Mock()
 return s
b.PREDICTOR_USE_CLOB_BOOK=False
s=fresh()
s.redis_client=Mock()
s.redis_client.get.return_value='invalid'
check('redis_invalid_simulation',run(s.check_simulation_mode()),False)
s.redis_client=None
s._place_real_order=AsyncMock(return_value=True)
log=Path('diag'+str(time.time_ns()))
os.environ['ORDER_SUMMARY_LOG_FILE']=str(log)
k=(1500000000,0)
run(s._make_predictor_trade(k,{'yes_token_id':'A'},1))
def pending():return s._predictor_pending_bet('btc')
check('before_fill',pending()['trade_key'],k)
event=N(client_order_id='x',reason='no match',last_qty=1,last_px=.45)
s.on_order_rejected(event)
check('after_reject',bool(pending()),True)
check('restart_pending',fresh()._predictor_has_any_pending_bet(),False)
s._fetch_polymarket_resolution=AsyncMock(return_value='DOWN')
run(s._evaluate_last_submitted_bet_for_martingale())
stats=compute_stats(load_trades(log))
check('rejected_loss_pending_next',(stats.losses,stats.pending,s._stake_usd),(1,1,D(2)))
s._predictor_store_pending_bet('btc',dict(trade_key=k,stake=D(4),bet_outcome='UP'))
s.on_order_filled(event)
check('partial_unchanged',pending()['stake'],D(4))
s.on_order_denied(event)
check('after_denial',bool(pending()),True)
s._latest_spot_price=None
with patch.object(b,'PREDICTOR_RESOLUTION_MODE','submit_spot'):
 run(s._evaluate_last_submitted_bet_for_martingale())
check('missing_spot_pending',pending(),None)
b.append_predictor_order_summary_line((1500000300,0),'UP',D(1),'FLAT')
check('flat_losses',compute_stats(load_trades(log)[-1:]).losses,1)
s=fresh()
def resolve(data):
 with patch.object(httpx,'AsyncClient') as c:
  c.return_value.__aenter__.return_value.get.return_value=httpx.Response(200,json=data)
  return run(s._fetch_polymarket_resolution(k[0],timeout_sec=.02,poll_sec=.01))
check('unclosed',resolve([dict(closed=False,outcomePrices=['0.96','0.04'])]),'UP')
check('inverted',resolve([dict(outcomes=['Down','Up'],outcomePrices=[1,0])]),'UP')
check('empty',resolve([]),None)
ladder=[]
for win in [False]*6+[True]:
 s._predictor_apply_martingale_from_result(win,s._stake_usd)
 ladder.append(int(s._stake_usd))
check('ladder',ladder,[2,4,8,16,1,2,1])
with patch.object(b,'MARTINGALE_BASE_USD',D(22)):
 check('cap16',s._predictor_clamped_stake(),D(22))
check('negative_allowed',RiskEngine().validate_new_position(D(-1),'long',D('.5'))[0],True)
s._multi_asset=True
s._predictor_apply_martingale_from_result(False,D(1),'btc')
check('separate',[s._predictor_clamped_stake(x) for x in ['btc','eth']],[D(2),D(1)])
s=fresh()
key=(int(time.time())+300,0)
with ThreadPoolExecutor(4) as pool:
 list(pool.map(lambda _:s._make_predictor_trade_sync(key,{'yes_token_id':'A'},1),range(8)))
check('parallel_same_key_calls',s._predictor_fetch_candle_context.await_count,1)
s._predictor_last_submit_ts=0
s._make_predictor_trade_sync((key[0]+600,0),{'yes_token_id':'B'},3)
check('overwritten',pending()['trade_key'][0],key[0]+600)
fake=Mock(instrument_id='old',_no_instrument_id='oldDown')
fake.cache.instrument.return_value=N(size_precision=2,min_quantity=5)
fake.order_factory.market.side_effect=lambda **kw:N(**kw)
async def send(amt):
 return await S._place_real_order(fake,None,D(amt),D('.5'),'short',{'slug':'new'})
check('local_return',run(send(1)),True)
first=fake.submit_order.call_args.args[0]
check('fallback',first.instrument_id,'oldDown')
run(send(8))
check('delayed_read_first_amount',os.environ['MARKET_BUY_USD'],'8.00')
fake.submit_order.side_effect=TimeoutError()
check('sync_failure',run(send(1)),False)
slug='btc-updown-5m-'+str(int(time.time())+500)
fake.current_instrument_index=-1
fake.cache.instruments.return_value=[N(id='c-'+x+'.POLYMARKET',info={'market_slug':slug,'outcome':x}) for x in ['Down','Up']]
S._load_all_btc_instruments(fake)
check('inverted_cache',fake._yes_token_id,'Down')
with patch.dict(sys.modules,{'execution.polymarket_client':N(get_polymarket_client=lambda:N(connect=AsyncMock(return_value=False)))}):
 d=runpy.run_path('execution/test_execution.py')
 for n in ['test_risk_engine','test_execution_engine','test_polymarket_client']:
  print('OBS stub',n,run(d[n]()))
from nautilus_trader.adapters.polymarket.execution import PolymarketExecutionClient as C
from nautilus_trader.model.enums import OrderType
from nautilus_trader.model.identifiers import InstrumentId
from inspect import getclosurevars
post=C._post_signed_order
check('adapter_patch',post.__name__,'_patched_post_signed_order')
f=Mock()
f._patch_market_resign_by_coid={'id':AsyncMock(return_value='second')}
order=N(client_order_id='id',order_type=OrderType.MARKET)
calls=[]
async def emulate(client,o,signed,**kw):
 calls.append(signed)
 if len(calls)==1:client.generate_order_rejected(reason='read timeout')
cell=dict(zip(post.__code__.co_freevars,post.__closure__))['_orig_post_signed_order']
original=cell.cell_contents
try:
 cell.cell_contents=emulate
 run(post(f,order,'first'))
finally:cell.cell_contents=original
check('timeout_posts',calls,['first','second'])
f._get_collateral_balance_pusd=AsyncMock(return_value=100)
f._get_neg_risk_for_instrument.return_value=False
f._clock.timestamp.return_value=0
f._post_signed_order=AsyncMock()
first.instrument_id=InstrumentId.from_str('0xabc-123.POLYMARKET')
first.side=first.order_side
first.strategy_id='demo'
os.environ['MARKET_BUY_USD']='8.00'
run(C._submit_market_order(f,N(order=first),Mock()))
check('first_adapter_amount',f._http_client.create_market_order.call_args.args[0].amount,8.)
import easy_app.process as proc
bar=threading.Barrier(2)
def idle():
 bar.wait(timeout=2)
 return {'running':False}
with patch.object(proc,'get_status',idle),patch.object(proc.subprocess,'Popen') as pop,patch.object(proc,'_write_status'):
 with ThreadPoolExecutor(2) as pool:
  list(pool.map(lambda _:proc.start_bot(live=False),range(2)))
 check('parallel_starts',pop.call_count,2)
try:b.run_integrated_bot(simulation=True,enable_grafana=False)
except RuntimeError as e:check('practice_requires_keys','Missing required env vars' in str(e),True)
else:raise AssertionError
from streamlit.testing.v1 import AppTest
a=AppTest.from_file(str(Path('easy_app/main.py').resolve())).run(timeout=30)
check('panel',(len(a.exception),len(a.error)),(0,0))
r=RiskEngine()
r._daily_pnl=D(-5)
check('at_daily_limit',r.validate_new_position(D(1),'long',D('.5'))[0],True)
r._daily_pnl=D(-6)
check('past_daily_limit',r.validate_new_position(D(1),'long',D('.5'))[0],False)
s=fresh()
s._fetch_market_context=AsyncMock(return_value={})
s._process_signals=Mock(return_value=[])
s.price_history=[.5]*25
s.paper_trades=[]
with patch.object(b.random,'uniform',return_value=.05):
 for price in ['.5','.7']:
  run(s._make_trading_decision(D(price)))
check('trend_paper',[(x.direction,x.outcome) for x in s.paper_trades],[('LONG','WIN')])
check('paper_restart',len(fresh().paper_trades),0)
s=fresh()
s._multi_asset=True
s._latest_spot_by_asset={'btc':D(100),'eth':D(30)}
s._active_assets=['btc','eth']
s._predictors['eth']=s._predictor
for asset in s._active_assets:
 s._make_predictor_trade_sync((asset,key[0],0),{'asset_id':asset,'yes_token_id':'A'},1)
check('multi_pending',list(s._predictor_last_bet_by_asset),['btc'])
for sign,expected in [(1,'UP'),(-1,'DOWN')]:
 model=b.LightweightPredictor()
 for i in range(25):model.update(100+i*sign,1,1)
 check('signal_'+expected,model.predict(None,None)[0],expected)
s=fresh()
with patch.object(httpx,'AsyncClient') as c:
 c.return_value.__aenter__.return_value.get.side_effect=[httpx.Response(200,json=[dict(closed=False,clobTokenIds=['up','down'])]),httpx.Response(200,json={'price':'0.04'})]
 check('clob_open',run(s._fetch_polymarket_resolution(k[0])),'DOWN')
s._stake_usd=D(16)
s._predictor_store_pending_bet('btc',dict(trade_key=k,stake=D(16),bet_outcome='UP'))
s._fetch_polymarket_resolution=AsyncMock(return_value='DOWN')
run(s._evaluate_last_submitted_bet_for_martingale())
check('cap_continues',(s._stake_usd,s._martingale_max_loss_stopped,s._predictor_submit_next_round_immediately.call_count),(D(1),False,1))
import polymarket_auto_redeem as ar
with patch.object(httpx,'Client') as c:
 result=c.return_value.__enter__.return_value.get.return_value
 result.json.return_value={'data':[{'redeemable':True}]}
 check('wrapped_positions',ar.fetch_redeemable_positions('demo'),[])
