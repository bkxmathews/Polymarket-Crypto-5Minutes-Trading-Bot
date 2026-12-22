'use strict'
const $=id=>document.getElementById(id)
const tabs=['Painel','Mercados','Operações','Desempenho','Configurações','Logs','Agentes']
const names={PAUSE:'Pausado',STOP:'Encerrado',RUN:'Em execução',KILL:'Emergência'}
const esc=x=>String(x??'—').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;')
const cash=x=>(x/1e6).toLocaleString('pt-BR',{style:'currency',currency:'USD',maximumFractionDigits:4})
const time=x=>new Date(x*1000).toLocaleTimeString('pt-BR')
const val=x=>x==null?'—':Number(x).toFixed(3)
const metric=(k,v)=>'<div class="card"><small>'+k+'</small><div class="value">'+v+'</div></div>'
const actions='<div class="actions"><button class="primary" data-c="RUN">Iniciar</button><button data-c="PAUSE">Pausar</button><button data-c="STOP">Encerrar</button></div>'
const keys={risk_fraction:'Fração máxima da banca (0,05 = 5%)',lab_fraction:'Fração máxima ML (laboratório)',kelly:'Fração de Kelly',edge:'Margem líquida mínima por cota',depth_fraction:'Fração máxima da profundidade',per_order:'Máximo por ordem',per_asset:'Máximo por ativo',total:'Exposição total',daily:'Perda diária UTC',drawdown:'Drawdown máximo',slots:'Posições simultâneas',price:'Preço máximo',spread:'Spread máximo',slip:'Slippage máximo',momentum:'Movimento mínimo V2',interval:'Intervalo em segundos'}
let paired=null,pairedTime=null
let tab=0,data,init=false,comparison='',loading=false
async function compare(){
 if(loading)return
 loading=true
 try{
  const r=await fetch('/research',{cache:'no-store'})
  if(!r.ok)throw Error()
  const full=await r.json()
  paired=full.phase6.matched62
  pairedTime=Date.now()/1000
  const report=full.phase4
  const labels={v2_signal:'Momentum V2',phase3_signal:'Estatística F3',adaptive:'ML F4',phase5:'Limite F5',phase6:'Especialistas F6'}
  if(report.f6_since){report.comparison_since=report.f6_since;report.comparison=report.f6_comparison}
  comparison=report.comparison_since?'<p class="sub">Desde '+new Date(report.comparison_since*1000).toLocaleString('pt-BR')+' · consulta '+time(Date.now()/1000)+'</p>'+Object.entries(report.comparison).map(([arm,v])=>'<div class="line"><b>'+esc(labels[arm])+'</b> · PnL '+cash(v.realized_micro)+' · exposição atual '+cash(v.exposure_micro)+'<br>Encerradas '+v.closed+' · drawdown '+cash(v.max_drawdown_micro)+' · acerto direcional '+(v.directional_accuracy==null?'—':(v.directional_accuracy*100).toFixed(1)+'%')+'</div>').join(''):'<p>Aguardando primeira amostra F5.</p>'
 }catch(e){paired=null;pairedTime=null;comparison='<p>Pesquisa indisponível.</p>'}
 loading=false
 draw()
}
$('tabs').innerHTML=tabs.map((s,i)=>'<button data-i="'+i+'">'+s+'</button>').join('')
$('tabs').onclick=e=>{if(e.target.dataset.i){tab=Number(e.target.dataset.i);draw();if(tab===6)loadAgents();window.scrollTo(0,0)}}
$('kill').onclick=()=>send('KILL')
$('screen').onclick=e=>{if(e.target.id==='compare')return compare();const c=e.target.dataset.c;if(c)send(c)}
function setup(d){
 const c=d.config
 $('assets').innerHTML=d.assets.map(a=>'<label><input type="checkbox" id="a'+a+'" '+(c.assets.includes(a)?'checked':'')+'>'+a.toUpperCase()+'</label>').join('')
 function input(k,l,x){return '<label>'+l+'<input type="number" step="any" inputmode="decimal" id="f'+k+'" value="'+esc(x)+'"></label>'}
 $('fields').innerHTML=Object.keys(keys).map(k=>input(k,keys[k],c[k])).join('')
 $('custom').innerHTML=d.assets.map(a=>input(a,a.toUpperCase(),c.overrides[a]??'')).join('')
 $('fields').insertAdjacentHTML('beforeend','<label><input type="checkbox" id="adaptive"> Saída simulada experimental</label>')
 $('adaptive').checked=c.adaptive_exit
 init=true
}
$('form').onsubmit=e=>{
 e.preventDefault()
 const c={stake:'1',adaptive_exit:$('adaptive').checked,assets:data.assets.filter(a=>$('a'+a).checked),overrides:{}}
 for(const k in keys)c[k]=['slots','interval'].includes(k)?Number($('f'+k).value):$('f'+k).value
 for(const a of data.assets)if($('f'+a).value)c.overrides[a]=$('f'+a).value
 send('SAVE',c)
}
const age=x=>x==null?'—':(data.now-x).toFixed(2)+' s'
function quoteInfo(m){
 const out=[]
 if(m.calibration){
  const p=m.calibration
  out.push('F5 · consenso UP '+val(p.prior)+' · treino '+esc(p.train)+' · validação '+esc(p.validation))
  out.push('Brier modelo / mercado '+val(p.model_brier)+' / '+val(p.market_brier))
  out.push('Subjacente '+esc(m.spot?.source||'indisponível')+' · preço '+val(m.spot?.spot)+' · movimento do contrato UP separado')
  for(const [side,o] of Object.entries(m.offers||{})){
   out.push(esc(side)+' · P '+val(o.probability)+' · EV conservador '+val(o.lower_ev)+' · '+esc(o.reason))
   if(o.required)out.push('Cotas calculadas / necessárias '+val(o.requested/1e6)+' / '+val(o.required/1e6)+' · mínimo com custos '+cash(o.min_budget))
  }
 }
 if(m.gamma!=null){
  out.push('Gamma UP '+val(m.gamma)+' · centro CLOB '+val(m.mid)+' · diferença '+val(m.deviation)+' / 0,200')
  out.push('Idade dos metadados Gamma na leitura '+val(m.gamma_age)+' s')
  if(m.confirm_required)out.push(m.confirmed?'Par CLOB reconfirmado':'Divergência antiga · decisão exige reconfirmação')
 }
 if(m.up_stamp||m.down_stamp){
  for(const k of ['up','down']){
   out.push(k.toUpperCase()+' bid / ask '+val(m[k+'_bid'])+' / '+val(m[k])+' · níveis '+esc((m[k+'_levels']||[]).join('/'))+' · mín. '+val(m[k+'_min'])+' cotas')
  }
  out.push('Diferença entre livros '+val(m.skew)+' / 4 s · spread '+val(m.spread)+' / '+val(m.spread_limit))
 }
 if(m.history!=null)out.push('Histórico anterior '+m.history+' de 3 necessários em 60 s')
 if(m.reset)out.push(esc(m.reset))
 if(m.cap!=null)out.push('Ask '+val(m.first_ask)+' · teto '+val(m.cap)+' · liquidez US$ '+val(m.eligible)+' · reserva '+(m.budget?cash(m.budget):'—'))
 if(m.second_ask!=null)out.push('Releitura '+val(m.second_ask)+' · spread '+val(m.second_spread))
 if(m.period!=null)out.push('Período '+val(m.period)+' s · meta '+esc(m.interval)+' s')
 if(m.gamma_ms!=null)out.push('Gamma '+esc(m.gamma_ms)+' ms · livros em paralelo '+esc(m.pair_ms)+' ms')
 return out.join('<br>')
}
function market(a){
 const m=data.markets[a]||{}
 const t=m.start?Math.max(0,Math.floor(m.start+300-data.now)):0
 return '<div class="card"><div class="row"><h3>'+a.toUpperCase()+'</h3><small>'+(m.online?'● Atual':'○ Sem cotação válida')+' · '+t+'s</small></div>'+
 '<h2>UP '+val(m.up)+'　DOWN '+val(m.down)+'</h2><p><b>'+esc(m.signal)+'</b> · '+esc(m.status||m.reason||'Aguardando início')+'</p>'+
 (m.status?'<small>Decisão anterior · '+esc(m.reason)+'</small>':'')+
 '<p class="sub">Idade UP '+age(m.up_stamp)+' · DOWN '+age(m.down_stamp)+' · limite '+data.maxAge+' s<br>Profundidade UP (3 níveis) US$ '+val(m.depth)+'<br>Volume Gamma '+val(m.volume)+' · coleta '+esc(m.ms)+' ms<br>Pressão '+val(m.pressure)+' · Volatilidade '+val(m.volatility)+'<br>Movimento '+val(m.momentum)+' · Equilíbrio '+val(m.breakeven)+'<br>EV/cota '+val(m.expected_per_share)+' · n '+esc(m.samples??0)+(m.exploratory?' · exploratório':'')+'</p>'+
 (tab===1?'<p class="line sub">'+quoteInfo(m)+'</p>':'')+'</div>'
}
function orderInfo(o){
 const r=o.diagnostic||{}
 return '<p><b>'+esc(r.reason||'')+'</b></p><p class="sub">Teto '+val(o.cap)+
  (r.first_ask!=null?' · ask inicial '+val(r.first_ask)+ (r.legacy?'':' · slippage máximo '+val(r.slip_limit)+' · preço máximo '+val(r.price_limit)+'<br>Previstas '+val(r.planned)+' cotas · mínimo '+val(r.minimum)):'')+
  (r.ask!=null?'<br>Ask na execução '+val(r.ask)+' · elegíveis '+val(r.quantity_available)+' cotas<br>Idade '+val(r.age)+' s / 8 s · atraso '+val(r.delay)+' s / 6 s<br>Spread '+val(r.spread)+' / '+val(r.spread_limit):'')+'</p>'
}
function draw(){
 if(!data)return
 const d=data,a=d.account,mode=d.emergency?.blocked?'KILL':d.mode,c=d.config
 const live=d.now-d.session.heartbeat<Math.max(c.interval+25,40)
 $('mode').textContent=live||mode==='KILL'?names[mode]:'Heartbeat atrasado'
 Array.from($('tabs').children).forEach((el,i)=>el.classList.toggle('active',tab===i))
 $('form').hidden=tab!==4
 if(!init)setup(d)
 const markets='<div class="cards">'+c.assets.map(market).join('')+'</div>'
 const status='<p class="sub">Heartbeat '+time(d.session.heartbeat)+' · Ciclo '+val(d.session.latency)+'s · Gamma + CLOB · '+c.assets.filter(x=>d.markets[x]?.online).length+'/'+c.assets.length+' atuais</p>'+(c.interval>=8?'<p class=sub>Intervalo ≥ validade do livro. Para reduzir lacunas, selecione 5 s em Configurações.</p>':'')
 let h=''
 if(tab===0)h=(mode==='KILL'?(d.emergency?.recorded&&d.emergency.persisted&&!d.emergency.publishing?'<div class="actions"><button data-c="RESET">Desarmar e manter encerrado</button></div>':''):actions)+
 '<div class="grid">'+metric('Saldo livre',cash(a.cash))+metric('Exposição',cash(a.exposure))+metric('PnL realizado',cash(a.pnl))+metric('Em aberto',a.slots)+'</div><h2>Monitoramento</h2>'+status+markets
 if(tab===1)h=status+markets+'<p class="sub">Preços de venda disponíveis por cota. Cotações antigas são apenas referência. Equilíbrio é a probabilidade mínima para cobrir preço limite e taxa estimada.</p>'
 if(tab===2)h='<h2>Últimas 100 intenções simuladas</h2>'+(d.orders.map(o=>'<article class="card"><div class="row"><h3>'+o.asset.toUpperCase()+' · '+o.side+'</h3><b>'+o.state+'</b></div><small>'+new Date(o.created*1000).toLocaleString('pt-BR')+' · '+o.id.slice(0,10)+'</small><p>Reserva inicial '+cash(o.budget)+' · Custo '+cash(o.spent)+'</p>'+orderInfo(o)+'<p>Cotas '+o.qty/1e6+' · Taxa '+cash(o.fees)+'</p>'+(o.sold?'<p>Vendidas '+o.sold/1e6+' · Restantes '+o.remaining/1e6+' · Crédito líquido '+cash(o.proceeds)+' · Taxa de saída '+cash(o.sale_fee)+'</p>':'')+'<p>Vencedor oficial '+esc(o.winner)+' · PnL '+(o.pnl===null?'—':cash(o.pnl))+'</p></article>').join('')||'Nenhuma ordem simulada.')
 if(tab===3){
 const s=d.stats,n=s.reduce((t,r)=>t+r.n,0),w=s.reduce((t,r)=>t+r.wins,0)
 const lo=Math.min(...a.curve),hi=Math.max(...a.curve)
 const pts=a.curve.map((v,i)=>[i*300/Math.max(1,a.curve.length-1),95-85*(v-lo)/Math.max(hi-lo,1)].join(',')).join(' ')
 h='<h2>Capital realizado · '+cash(a.capital)+'</h2><div class="card">'+(a.curve.length<2?'Sem liquidações':('<svg viewBox="0 0 300 105" preserveAspectRatio="none"><polyline fill="none" stroke="#63edd1" stroke-width="2" points="'+pts+'"/></svg><small>'+cash(lo)+' – '+cash(hi)+' · até 200 pontos</small>'))+'</div>'+
 '<div class="grid">'+metric('Liquidadas',n)+metric('Acertos',n?(100*w/n).toFixed(1)+'%':'—')+metric('Drawdown máx.',cash(a.worst))+metric('PnL hoje UTC',cash(a.today))+'</div><p class="sub">'+(n<100?'Amostra pequena. ':'')+'Estatísticas descritivas de simulação. Sem evidência de rentabilidade.</p>'+
 s.map(r=>'<div class="line">'+r.asset.toUpperCase()+' · '+r.filled+' com execução · '+r.wins+'/'+r.n+' acertos<br>PnL '+cash(r.pnl)+' · Taxas '+cash(r.fees)+'</div>').join('')
 }
 if(tab===3)h+='<h2>Laboratório</h2><p class="sub">Carteiras independentes. Somente simulação. Sem promoção automática ou conclusão de rentabilidade.</p><button id="compare">Comparar estratégias</button>'+comparison
 if(tab===4)h='<h2>Preferências da prática</h2>'+status+'<p class="sub">F5 · dimensionamento adaptativo. Limites monetários incluem taxas. V2 e ML são controles de pesquisa. Preços e frações usam escala de 0 a 1.</p>'+(Number(c.per_order)<=1?'<p>Teto antigo de US$ 1. Pode impedir qualquer entrada após taxas. Revise os limites por ordem e ativo.</p>':'')
 if(tab===5)h='<h2>Eventos e decisões</h2>'+[...d.events,...d.decisions].sort((a,b)=>b.at-a.at).map(r=>'<div class="line"><small>'+time(r.at)+'</small> <b>'+esc(r.kind||r.asset)+'</b> '+esc(r.detail||JSON.parse(r.data).reason)+(r.data?'<p class="sub">'+quoteInfo(JSON.parse(r.data))+'</p>':'')+'</div>').join('')
 if(tab===6)h=agentView()
 $('screen').innerHTML=h
}
$('logout').onclick=()=>send('LOGOUT')
window.addEventListener('pageshow',e=>{if(e.persisted)location.reload()})
let sequence=0, csrf, stopping=0
function storageStatus(s){
 const b=s?.backup
 $('storage').textContent=s?.blocked?'C2 · Banco bloqueado ('+s.blocked+'). Preserve o perfil e mantenha a emergência.':b?'Backup · '+b.status+' · '+new Date(b.at*1000).toLocaleString():'Backup ainda sem confirmação neste processo'
}
function showEmergency(e){
 const el=$('emergency')
 el.hidden=!e?.blocked
 el.textContent=e?.blocked?[
  'Bloqueio operacional ativado.',
  e.persisted?'Emergência persistida.':e.publishing?'Persistência em andamento.':'Falha de persistência. Mantenha o serviço bloqueado e repita a parada após verificar o armazenamento.',
  e.recorded?'Histórico registrado.':'Registro histórico pendente.',
  'Operações já admitidas podem exigir reconciliação.'
 ].join(' '):''
}
async function emergencyState(){
 const r=await fetch('/emergency',{cache:'no-store',signal:AbortSignal.timeout(4000)})
 if(r.status===401)location.replace('/')
 if(!r.ok)throw Error('Sem confirmação de emergência')
 const j=await r.json()
 storageStatus(j.storage)
 csrf=j.csrf
 return j.emergency
}
async function send(action,settings){
 const kill=action==='KILL'
 if(kill){stopping++;sequence++;$('alert').textContent='Aguardando confirmação do bloqueio…'}
 try{
 if(!csrf)await emergencyState()
 const r=await fetch(action==='LOGOUT'?'/logout':'/control',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify({action,settings,epoch:data?.epoch,ticket:data?.emergency?.ticket}),signal:AbortSignal.timeout(8000)})
 if(r.status===401||(r.ok&&action==='LOGOUT'))return location.replace('/')
 const j=await r.json()
 if(kill&&j.emergency){
  showEmergency(j.emergency)
  if(data){data.emergency=j.emergency;draw()}
 }
 if(!r.ok)throw Error(j.error||'Confirmação incompleta')
 $('alert').textContent=action==='SAVE'?'Preferências salvas.':''
 if(action==='SAVE')init=false
 }catch(e){$('alert').textContent=kill?'Parada sem confirmação completa. Verifique o estado e repita se necessário.':e.message}
 finally{if(kill)stopping--;if(!stopping)await refresh()}
}
async function refresh(){
 if(stopping)return
 const n=++sequence
 try{
 const r=await fetch('/state',{cache:'no-store',signal:AbortSignal.timeout(6000)})
 if(r.status===401)return location.replace('/')
 if(!r.ok)throw Error()
 const next=await r.json()
 if(n!==sequence)return
 storageStatus(next.storage)
 data=next
 csrf=data.csrf
 showEmergency(data.emergency)
 if(tab===6)loadAgents()
 draw()
 }catch(e){
 if(n!==sequence)return
 $('mode').textContent='Painel indisponível · estado desconhecido'
 try{
  const state=await emergencyState()
  if(n!==sequence)return
  showEmergency(state)
  if(state.blocked)$('mode').textContent='Emergência'
 }catch{
  if(n===sequence){$('emergency').hidden=false;$('emergency').textContent='Sem confirmação atual do bloqueio.'}
 }
 }
}
let telemetry=null,fetchingAgents=false
refresh()
let statusPending=false
setInterval(async()=>{
 if(statusPending||document.hidden)return
 statusPending=true
 try{await refresh()}finally{statusPending=false}
},1500)

async function loadAgents(){
 if(fetchingAgents)return
 fetchingAgents=true
 try{
  const r=await fetch('/agents',{cache:'no-store',signal:AbortSignal.timeout(5000)})
  telemetry=r.ok?await r.json():null
 }catch(e){telemetry=null}
 fetchingAgents=false
 if(tab===6)draw()
}
function chart(rows){
 if(rows.length<2)return '<p>Dados insuficientes</p>'
 const prices=rows.map(r=>r[1]),lo=Math.min(...prices),hi=Math.max(...prices)
 const pts=rows.map(([t,p])=>[(t-rows[0][0])*300/(rows.at(-1)[0]-rows[0][0]||1),74-68*(p-lo)/(hi-lo||1)].join(',')).join(' ')
 return '<svg viewBox="0 0 300 80"><polyline fill="none" stroke="#63edd1" stroke-width="2" points="'+pts+'"/></svg><small>'+time(rows[0][0])+' – '+time(rows.at(-1)[0])+' · '+lo+' – '+hi+'</small>'
}
function agentView(){
 const t=telemetry
 if(!t)return '<p>Telemetria indisponível</p>'
 const rss=t.resources.rss_kib
 return '<h2>Especialistas F6</h2><article class="card" style="overflow-wrap:anywhere">'+
 '<b>'+esc(t.channel)+' · '+(t.split?'split':'multiplex')+' · '+(t.websocket?'WS habilitado':'HTTP')+'</b> · '+time(t.at)+
 (t.profile_error?'<p>'+esc(t.profile_error)+'</p>':'')+
 '<p>Fila '+t.queue+'/'+t.capacity+' · pico '+t.queue_peak+' · threads '+t.resources.threads+' · RSS '+(rss==null?'indisponível':(rss/1024).toFixed(1)+' MiB')+' · CPU acumulada '+val(t.resources.cpu_s)+' s</p>'+
 'Relógio · '+t.sync.valid+' amostras · RTT p95 '+val(t.sync.rtt_ms.p95)+' ms · desvio do offset '+val(t.sync.offset_std_ms)+' ms'+
 '<p>SQLite · espera p95 '+val(t.sqlite.wait_ms.p95)+' ms · escrita p95 '+val(t.sqlite.hold_ms.p95)+' ms</p>Falhas externas '+esc(JSON.stringify(t.errors))+
 '<p>WS CLOB · '+(t.market_ws?.enabled?'habilitado':'desativado')+' · falhas '+esc(t.market_ws?.failures)+' · último erro '+esc(t.market_ws?.error)+'</p>'+
 '<button id="compare">Avaliar fora da amostra</button>'+(pairedTime?'<p>Consulta '+time(pairedTime)+' · grupos por ativo, horizonte e regime</p>':'')+'</article>'+data.config.assets.map(a=>{
 const f=t.feeds[a],r=t.latest[a],p=r?.prediction
 if(!f)return '<p>'+esc(a.toUpperCase())+' · coleta inativa</p>'
 const lag=f.latency_ms,availability=t.availability[a]
 const progress=(t.training.by_asset[a]||[]).map(w=>
 '<div class="line">H'+w.horizon+' · '+w.vectors_1h+'/'+w.attempts_1h+' vetores na última hora · '+w.eligible+' rotulados na janela<br>'+
 w.train+'/120 · '+w.selection+'/60 · '+w.validation+'/40 · '+(w.ready_to_fit?'apto para ajuste':'coletando')+'</div>').join('')
 const scores=Object.entries(paired||{}).filter(([k])=>k.startsWith(a+'/')).map(([key,values])=>
 '<h4>'+esc(key)+'</h4>'+Object.entries(values).map(([k,v])=>'<div class="line">'+esc(k)+' · n '+v.n+' · Brier '+val(v.brier)+' · log loss '+val(v.log_loss)+'</div>').join('')).join('')
 const reasons={CLOCK_UNKNOWN:'Sincronização insuficiente',INCOMPLETE:'Janela de barras incompleta',NO_TRADES:'Sem negócios observados',REJECTED:'Dados rejeitados',STALE:'Cotação expirada',DISCONNECTED:'WS desconectado',DIVERGENCE:'Divergência entre fontes',OK:'Dados utilizáveis'}
 return '<article class="card" style="overflow-wrap:anywhere"><h3>'+esc(a.toUpperCase())+' · '+esc(f.state)+'</h3>'+esc(f.source)+' · '+esc(reasons[f.quality]||f.quality)+' · idade '+val(f.age)+' s'+
 '<p>Disponibilidade '+(availability?.fraction==null?'em medição':(100*availability.fraction).toFixed(1)+'%')+' · '+val(availability?.observed_s)+' s observados · até 10 min</p>'+
 'Offset '+val(f.clock?.offset)+' ± '+val(f.clock?.uncertainty)+' s<br>p50 / 95 / 99 ms · '+[lag.p50,lag.p95,lag.p99].map(val).join(' / ')+' · fila p95 '+val(f.queue_ms.p95)+
 '<br>Aceitos WS '+(f.stats.ws||0)+' · HTTP '+(f.stats.http||0)+' · barras consecutivas '+f.bars.length+'/'+f.required+'<br>Rejeições '+esc(JSON.stringify(f.rejections))+'<br>Contadores '+esc(JSON.stringify(f.stats))+
 '<h4>Próximo ajuste · '+time(t.training.at)+'</h4>Treino · seleção · validação'+progress+
 (pairedTime?(scores||'<p>Sem amostra prospectiva comum</p>'):'')+
 '<h4>Binance · '+esc(a.toUpperCase())+'USDT · fechamento 5 s</h4>'+chart(f.bars.map(b=>[b[0]+5,b[4]]))+(a==='btc'?'<p>Coinbase BTCUSD · '+val(f.btc_usd?.price)+'</p>':'')+
 '<h4>Polymarket · UP · ponto médio</h4>'+chart(t.contracts[a]||[])+
 (!p?'<p>Sem avaliação nesta sessão</p>':'<h4>Última avaliação · '+new Date(r.at*1000).toLocaleString('pt-BR')+'</h4>'+esc(r.contract)+' · '+esc(p.version)+' · '+esc(r.regime)+' · '+r.elapsed_us+' µs<p>Ajustados · '+esc(r.trained?.join(', ')||'nenhum')+'<br>Auditoria · '+esc(r.audit)+'<br>Estrategista · '+esc(r.signal)+' · '+esc(r.reason)+' · '+esc(r.execution)+'</p>Treino / seleção / validação · '+[p.train,p.selection,p.validation].join(' / ')+'<p>UP '+val(p.up)+' · mercado '+val(p.prior)+' · Wilson local '+val(p.low)+' – '+val(p.high)+'</p>'+
 Object.entries(p.agents).map(([name,v])=>'<div class="line"><b>'+esc(name)+' · '+esc(v.version)+'</b> · '+esc(v.status)+'<br>UP '+val(v.up)+' · peso '+val(v.weight)+' · contribuição '+val(v.contribution)+'<br>Wilson '+val(v.low)+' – '+val(v.high)+' · n '+esc(v.local_n)+'<br>Brier '+val(v.validation?.brier)+' · log loss '+val(v.validation?.log_loss)+'<br>Treino '+esc(v.fit_us)+' µs · previsão '+v.inference_us+' µs<p>'+esc(JSON.stringify(v.inputs))+'</p></div>').join(''))+'</article>'
 }).join('')
}
