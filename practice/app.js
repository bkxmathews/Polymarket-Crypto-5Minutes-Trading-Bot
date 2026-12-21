'use strict'
const $=id=>document.getElementById(id)
const tabs=['Painel','Mercados','Operações','Desempenho','Configurações','Logs']
const names={PAUSE:'Pausado',STOP:'Encerrado',RUN:'Em execução',KILL:'Emergência'}
const esc=x=>String(x??'—').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;')
const cash=x=>(x/1e6).toLocaleString('pt-BR',{style:'currency',currency:'USD',maximumFractionDigits:4})
const time=x=>new Date(x*1000).toLocaleTimeString('pt-BR')
const val=x=>x==null?'—':Number(x).toFixed(3)
const metric=(k,v)=>'<div class="card"><small>'+k+'</small><div class="value">'+v+'</div></div>'
const actions='<div class="actions"><button class="primary" data-c="RUN">Iniciar</button><button data-c="PAUSE">Pausar</button><button data-c="STOP">Encerrar</button></div>'
const keys={stake:'Stake',per_order:'Máximo por ordem',per_asset:'Máximo por ativo',total:'Exposição total',daily:'Perda diária UTC',drawdown:'Drawdown máximo',slots:'Posições simultâneas',price:'Preço máximo',spread:'Spread máximo',slip:'Slippage máximo',momentum:'Movimento mínimo',interval:'Intervalo em segundos'}
let tab=0,data,init=false
$('tabs').innerHTML=tabs.map((s,i)=>'<button data-i="'+i+'">'+s+'</button>').join('')
$('tabs').onclick=e=>{if(e.target.dataset.i){tab=Number(e.target.dataset.i);draw();window.scrollTo(0,0)}}
$('kill').onclick=()=>send('KILL')
$('screen').onclick=e=>{const c=e.target.dataset.c;if(c)send(c)}
function setup(d){
 const c=d.config
 $('assets').innerHTML=d.assets.map(a=>'<label><input type="checkbox" id="a'+a+'" '+(c.assets.includes(a)?'checked':'')+'>'+a.toUpperCase()+'</label>').join('')
 function input(k,l,x){return '<label>'+l+'<input type="number" step="any" inputmode="decimal" id="f'+k+'" value="'+esc(x)+'"></label>'}
 $('fields').innerHTML=Object.keys(keys).map(k=>input(k,keys[k],c[k])).join('')
 $('custom').innerHTML=d.assets.map(a=>input(a,a.toUpperCase(),c.overrides[a]??'')).join('')
 init=true
}
$('form').onsubmit=e=>{
 e.preventDefault()
 const c={assets:data.assets.filter(a=>$('a'+a).checked),overrides:{}}
 for(const k in keys)c[k]=['slots','interval'].includes(k)?Number($('f'+k).value):$('f'+k).value
 for(const a of data.assets)if($('f'+a).value)c.overrides[a]=$('f'+a).value
 send('SAVE',c)
}
function market(a){
 const m=data.markets[a]||{}
 const t=m.start?Math.max(0,Math.floor(m.start+300-data.now)):0
 return '<div class="card"><div class="row"><h3>'+a.toUpperCase()+'</h3><small>'+(m.online?'● Atual':'○ Sem cotação válida')+' · '+t+'s</small></div>'+
 '<h2>UP '+val(m.up)+'　DOWN '+val(m.down)+'</h2><p><b>'+esc(m.signal)+'</b> · '+esc(m.reason??'Aguardando início')+'</p>'+
 '<p class="sub">Spread '+val(m.spread)+' · Profundidade UP (3 níveis) US$ '+val(m.depth)+'<br>Volume Gamma '+val(m.volume)+' · '+esc(m.ms)+' ms<br>Pressão '+val(m.pressure)+' · Volatilidade '+val(m.volatility)+'<br>Movimento '+val(m.momentum)+' · Equilíbrio '+val(m.breakeven)+'<br>EV/cota '+val(m.expected_per_share)+' · n '+esc(m.samples??0)+(m.exploratory?' · exploratório':'')+'</p></div>'
}
function draw(){
 if(!data)return
 const d=data,a=d.account,mode=d.mode,c=d.config
 const live=d.now-d.session.heartbeat<Math.max(c.interval+25,40)
 $('mode').textContent=live?names[mode]:'Heartbeat atrasado'
 Array.from($('tabs').children).forEach((el,i)=>el.classList.toggle('active',tab===i))
 $('form').hidden=tab!==4
 if(!init)setup(d)
 const markets='<div class="cards">'+c.assets.map(market).join('')+'</div>'
 const status='<p class="sub">Heartbeat '+time(d.session.heartbeat)+' · Ciclo '+val(d.session.latency)+'s · Gamma + CLOB · '+c.assets.filter(x=>d.markets[x]?.online).length+'/'+c.assets.length+' atuais</p>'
 let h=''
 if(tab===0)h=(mode==='KILL'?'<p>Novas entradas bloqueadas.</p><div class="actions"><button data-c="RESET">Desarmar e manter encerrado</button></div>':actions)+
 '<div class="grid">'+metric('Saldo livre',cash(a.cash))+metric('Exposição',cash(a.exposure))+metric('PnL realizado',cash(a.pnl))+metric('Em aberto',a.slots)+'</div><h2>Monitoramento</h2>'+status+markets
 if(tab===1)h=status+markets+'<p class="sub">Preços de venda disponíveis por cota. Cotações antigas são apenas referência. Equilíbrio é a probabilidade mínima para cobrir preço limite e taxa estimada.</p>'
 if(tab===2)h='<h2>Últimas 100 intenções simuladas</h2>'+(d.orders.map(o=>'<article class="card"><div class="row"><h3>'+o.asset.toUpperCase()+' · '+o.side+'</h3><b>'+o.state+'</b></div><small>'+new Date(o.created*1000).toLocaleString('pt-BR')+' · '+o.id.slice(0,10)+'</small><p>Reserva inicial '+cash(o.budget)+' · Custo '+cash(o.spent)+'</p><p>Cotas '+o.qty/1e6+' · Taxa '+cash(o.fees)+'</p><p>Vencedor oficial '+esc(o.winner)+' · PnL '+(o.pnl===null?'—':cash(o.pnl))+'</p></article>').join('')||'Nenhuma ordem simulada.')
 if(tab===3){
 const s=d.stats,n=s.reduce((t,r)=>t+r.n,0),w=s.reduce((t,r)=>t+r.wins,0)
 const lo=Math.min(...a.curve),hi=Math.max(...a.curve)
 const pts=a.curve.map((v,i)=>[i*300/Math.max(1,a.curve.length-1),95-85*(v-lo)/Math.max(hi-lo,1)].join(',')).join(' ')
 h='<h2>Capital realizado · '+cash(a.capital)+'</h2><div class="card">'+(a.curve.length<2?'Sem liquidações':('<svg viewBox="0 0 300 105" preserveAspectRatio="none"><polyline fill="none" stroke="#63edd1" stroke-width="2" points="'+pts+'"/></svg><small>'+cash(lo)+' – '+cash(hi)+' · até 200 pontos</small>'))+'</div>'+
 '<div class="grid">'+metric('Liquidadas',n)+metric('Acertos',n?(100*w/n).toFixed(1)+'%':'—')+metric('Drawdown máx.',cash(a.worst))+metric('PnL hoje UTC',cash(a.today))+'</div><p class="sub">'+(n<100?'Amostra pequena. ':'')+'Estatísticas descritivas de simulação. Sem evidência de rentabilidade.</p>'+
 s.map(r=>'<div class="line">'+r.asset.toUpperCase()+' · '+r.filled+' com execução · '+r.wins+'/'+r.n+' acertos<br>PnL '+cash(r.pnl)+' · Taxas '+cash(r.fees)+'</div>').join('')
 }
 if(tab===4)h='<h2>Preferências da prática</h2>'+status
 if(tab===5)h='<h2>Eventos e decisões</h2>'+[...d.events,...d.decisions].sort((a,b)=>b.at-a.at).map(r=>'<div class="line"><small>'+time(r.at)+'</small> <b>'+esc(r.kind||r.asset)+'</b> '+esc(r.detail||JSON.parse(r.data).reason)+'</div>').join('')
 $('screen').innerHTML=h
}
async function send(action,settings){
 try{
 const r=await fetch('/control',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,settings})})
 const j=await r.json()
 if(!r.ok)throw Error(j.error||'Ação recusada')
 $('alert').textContent=action==='SAVE'?'Preferências salvas.':''
 if(action==='SAVE')init=false
 await refresh()
 }catch(e){$('alert').textContent=e.message}
}
async function refresh(){
 try{
 const r=await fetch('/state',{cache:'no-store'})
 if(!r.ok)throw Error()
 data=await r.json()
 draw()
 }catch(e){$('mode').textContent='Sem conexão · estado desconhecido'}
}
refresh()
setInterval(refresh,2500)
