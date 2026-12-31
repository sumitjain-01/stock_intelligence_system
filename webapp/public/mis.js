const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)];
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const num=(v,d=0)=>Number(v).toLocaleString('en-IN',{minimumFractionDigits:d,maximumFractionDigits:d});
const rs=v=>(Math.round(v)<0?'-₹':'₹')+num(Math.abs(v));
const day=d=>new Date(d.slice(0,10)+'T00:00').toLocaleDateString('en-IN',{day:'numeric',month:'short',year:'numeric'});
const cls=v=>v<0?'dn':v>0?'up':'', sum=(r,f)=>r.reduce((a,x)=>a+x[f],0);
const n=(v,d=0)=>`<td class="n">${num(v,d)}</td>`, c=(v,d=0)=>`<td class="n ${cls(v)}">${num(v,d)}</td>`, red=(v,d=0)=>`<td class="n ${v<0?'dn':''}">${num(v,d)}</td>`;
const tbl=(h,rows,foot='')=>`<table><thead><tr>${h.map(x=>`<th${x[0]==='>'?' class="n"':''}>${x.replace(/^>/,'')}</th>`).join('')}</tr></thead><tbody>${rows.join('')||`<tr><td colspan="${h.length}">Nothing here yet.</td></tr>`}</tbody>${foot&&`<tfoot><tr>${foot}</tr></tfoot>`}</table>`;
const link=s=>`<button class="link" data-h="${esc(s)}">${esc(s)}</button>`;
const E='<td></td>', NAME={OPEN:'Opening balance',BUY:'Buy',SELL:'Exit',ROLL:'Rollover',MOVE:'Move'};
try{const t=localStorage.getItem('theme');if(t)document.documentElement.dataset.theme=t;}catch(e){}

const API=(window.DASH_API||'').replace(/\/+$/,'')+'/api/mis/';
let TOKEN='',S=null,me=null,kind='BUY',curAcc='',curTab='',past=null,pastAvg=null,divs=null,divYear=null,divEv=null;
try{TOKEN=sessionStorage.getItem('mis_token')||'';}catch(e){}
const setToken=t=>{TOKEN=t;try{t?sessionStorage.setItem('mis_token',t):sessionStorage.removeItem('mis_token');}catch(e){}};
let tt;function toast(m,bad){const t=$('#toast');t.textContent=m;t.className='show'+(bad?' bad':'');clearTimeout(tt);tt=setTimeout(()=>t.className='',4000);}
async function call(path,body){
  const h=TOKEN?{Authorization:'Bearer '+TOKEN}:{};
  if(body)h['Content-Type']='application/json';
  let r;try{r=await fetch(API+path,{method:body?'POST':'GET',headers:h,body:body&&JSON.stringify(body)});}
  catch(e){throw Error('Cannot reach the server. Check your connection.');}
  if(r.ok)return path.endsWith('.xlsx')?r.blob():r.json();
  const j=await r.json().catch(()=>({}));
  if(r.status===401&&path!=='login')signedOut();
  throw Error(j.msg||'Something went wrong. Please try again.');
}
const can=()=>me&&me.role!=='viewer';

/* sign in */
function signedOut(){setToken('');S=me=past=pastAvg=divs=divYear=divEv=null;$('#app').hidden=true;$$('dialog[open]').forEach(d=>d.id!=='login'&&d.close());$$('#h-body,#s-body,#s-hits,#e-fields,.tw,.sheet,.stats').forEach(x=>x.innerHTML='');pic=null;$('#pic-img').removeAttribute('src');$('#who').textContent='';if(!$('#login').open)$('#login').showModal();}
$('#login').addEventListener('cancel',e=>e.preventDefault());
$('#login-form').onsubmit=async e=>{
  e.preventDefault();$('#li-err').textContent='';
  try{const r=await call('login',{user:$('#li-user').value,password:$('#li-pw').value});setToken(r.token);$('#li-pw').value='';$('#login').close();start();}
  catch(x){$('#li-err').textContent=x.message;$('#li-pw').select();}
};
$('#out').onclick=()=>call('logout',{}).catch(()=>{}).then(signedOut);
function askPassword(force){$('#pw-err').textContent='';$('#pw-form').reset();$('#pw-sub').textContent=force?'Choose your own password before you start. At least 10 characters.':'At least 10 characters. You will sign in again afterwards.';$('#pw-cancel').hidden=force;$('#pwd').dataset.force=force?'1':'';$('#pwd').showModal();}
$('#pw').onclick=()=>me&&askPassword(false);
$('#pwd').addEventListener('cancel',e=>{if($('#pwd').dataset.force)e.preventDefault();});
$('#pw-form').onsubmit=async e=>{
  e.preventDefault();
  if($('#pw-new').value!==$('#pw-two').value){$('#pw-err').textContent='The two new passwords do not match.';return;}
  try{const r=await call('password',{old:$('#pw-old').value,new:$('#pw-new').value});$('#pwd').close();signedOut();toast(r.msg);}catch(x){$('#pw-err').textContent=x.message;}
};
async function start(){
  try{
    me=await call('me');if(me.must_change)return askPassword(true);
    $('#who').textContent=me.name;$$('nav [data-role]').forEach(b=>b.hidden=!b.dataset.role.split(' ').includes(me.role));
    await load();
    $('#f-acc').innerHTML=$('#f-toacc').innerHTML=S.accounts.map(a=>`<option>${esc(a)}</option>`).join('');
    $('#f-tag').innerHTML=S.tags.map(a=>`<option>${esc(a)}</option>`).join('');
    $('#f-date').value=$('#f-date').max=S.today;
    $('#app').hidden=false;setKind('BUY');
    const t=location.hash.slice(1),b=$(`nav [data-tab="${CSS.escape(t)}"]`);show(b&&!b.hidden?t:'master');
    if(S.prices.age>900)refreshPrices(true);
  }catch(x){if(me)toast(x.message,true);else signedOut();}
}
async function load(){S=await call('state');me=S.me;render();}

/* prices */
async function refreshPrices(quiet){
  try{const r=await call('prices',{});if(!r.started&&!quiet)toast('Prices were refreshed less than a minute ago.');
    for(let i=0;i<30;i++){await load();if(!S.prices.running)break;await new Promise(r=>setTimeout(r,1500));}
  }catch(x){if(!quiet)toast(x.message,true);}
}
function renderPrices(){
  const p=S.prices,bad=p.failed.length?` No new price for ${p.failed.length} stock${p.failed.length>1?'s':''}: ${esc(p.failed.slice(0,5).join(', '))}${p.failed.length>5?'…':''}.`:'';
  $$('.pricebar:not(#p-count):not(#dv-check)').forEach(x=>x.innerHTML=`<span>${p.running?'Getting live prices…':p.newest?`Prices: ${day(p.newest)}${p.newest.length>10?', '+p.newest.slice(11):''}.`:''}${bad}</span><button class="btn small" data-prices ${p.running?'disabled':''}>Refresh prices</button>`);
}

/* sheets */
// realised P&L continues from the Excel's own figure (base); null = the Excel has none
function stats(r,base,since){const real=(base||0)+since,note=base==null?`Since ${day(S.start_date)}. The Excel has no figure.`:since?`Excel ${rs(base)}, since then ${rs(since)}`:'As in the Excel';const inv=sum(r,'cost'),mv=sum(r,'mv'),pl=mv-inv,d=sum(r,'day');
  return [['Invested',rs(inv),0,''],['Market value',rs(mv),0,''],['Unrealised P&L',rs(pl),pl,inv?num(pl/inv*100,2)+'%':''],['Realised P&L',rs(real),real,note],['Change today',rs(d),d,'']]
    .map(x=>`<div class="stat"><small>${esc(x[0])}</small><b class="${cls(x[2])}">${x[1]}</b><em>${esc(x[3])}</em></div>`).join('');}
function renderAcc(){
  curAcc=curAcc||S.accounts[0];
  const r=S.positions.filter(p=>p.account===curAcc).sort((a,b)=>a.scrip.localeCompare(b.scrip)),inv=sum(r,'cost'),pl=sum(r,'pnl');
  $('#accs').innerHTML=S.accounts.map(a=>`<button type="button" data-a="${esc(a)}" aria-pressed="${a===curAcc}">${esc(a)}</button>`).join('');
  $('#acc-stats').innerHTML=stats(r,S.excel_realised_by[curAcc],sum(S.exits.filter(x=>x.account===curAcc),'pnl'));
  $('#acc-table').innerHTML=tbl(['Stock','Industry','Held as','>Qty','>Account price','>Carried cost','>Invt value','>Market price','>Market value','>P&amp;L (₹)','>P&amp;L %'],
    r.map(x=>`<tr><td>${link(x.scrip)}</td><td>${esc(x.industry)}</td><td>${esc(x.tag)}</td>${n(x.qty)}${n(x.actual,2)}${n(x.avg,2)}${n(x.cost)}${n(x.price,2)}${n(x.mv)}${c(x.pnl)}${c(x.pnl_pct,2)}</tr>`),
    r.length&&`<td>Total</td>${E}${E}${n(sum(r,'qty'))}${E}${E}${n(inv)}${E}${n(sum(r,'mv'))}${c(pl)}${c(pl/inv*100,2)}`||'');
}
function group(rows,key){const g={};rows.forEach(x=>{const o=g[x[key]]??={k:key,name:x[key],count:0,cost:0,mv:0};o.count++;o.cost+=x.cost;o.mv+=x.mv;});return Object.values(g).sort((a,b)=>b.mv-a.mv);}
function groupTable(title,count,rows){const mv=sum(rows,'mv');
  return tbl([title,count,'>Invested','>Market value','>P&amp;L (₹)','>% of market value',''],rows.map(o=>`<tr><td>${esc(o.name)}</td>${n(o.count)}${n(o.cost)}${n(o.mv)}${c(o.mv-o.cost)}${n(mv?o.mv/mv*100:0,1)}<td class="barcell"><i style="width:${mv?o.mv/mv*100:0}%"></i></td></tr>`),
    `<td>Total</td>${n(sum(rows,'count'))}${n(sum(rows,'cost'))}${n(mv)}${c(mv-sum(rows,'cost'))}${E}${E}`);}
function renderMasterTable(){
  const q=$('#m-q').value.trim().toLowerCase(),r=S.master.filter(x=>(x.scrip+' '+x.industry).toLowerCase().includes(q)),inv=sum(r,'cost'),pl=sum(r,'pnl');
  $('#m-table').innerHTML=tbl(['Stock','Industry','Type','Held in','Remark','>Qty','>Price','>Invt value','>Market price','>Market value','>P&amp;L (₹)','>P&amp;L %'],
    r.map(x=>`<tr><td>${link(x.scrip)}</td><td>${esc(x.industry)}</td><td>${esc(x.type)}</td><td>${esc(x.accounts.join(', '))}</td><td>${esc(x.remark)}</td>${n(x.qty)}${n(x.avg,2)}${n(x.cost)}${n(x.price,2)}${n(x.mv)}${c(x.pnl)}${c(x.pnl_pct,2)}</tr>`),
    `<td>Total</td>${E}${E}${E}${E}${n(sum(r,'qty'))}${E}${n(inv)}${E}${n(sum(r,'mv'))}${c(pl)}${c(inv?pl/inv*100:0,2)}`);
}
function renderMaster(){
  $('#m-stats').innerHTML=stats(S.master,S.excel_realised,sum(S.exits,'pnl'));
  renderMasterTable();
  $('#tags').innerHTML=groupTable('Held as','>Holdings',group(S.positions,'tag'));
  $('#sectors').innerHTML=groupTable('Sector','>Stocks',group(S.master,'industry'));
}
function renderExits(){
  const X=[...S.exits].reverse();
  $('#x-table').innerHTML=tbl(['Date','Stock','Account','Type','>Qty','>Exit price','>Average cost','>P&amp;L, average (₹)','>FIFO cost','>P&amp;L, FIFO (₹)'],
    X.map(x=>`<tr><td>${day(x.date)}</td><td>${link(x.scrip)}</td><td>${esc(x.account)}</td><td>${esc(x.type)}</td>${n(x.qty)}${n(x.price,2)}${n(x.avg,2)}${c(x.pnl)}<td class="n">${num(x.fifo,2)}${x.fifo_dated?'':' *'}</td>${c(x.pnl_fifo)}</tr>`),
    X.length?`<td>Total</td>${E}${E}${E}${E}${E}${E}${c(sum(X,'pnl'))}${E}${c(sum(X,'pnl_fifo'))}`:'');
  $('#x-note').textContent=X.some(x=>!x.fifo_dated)?'* Uses the opening balance from the Excel. FIFO is only an estimate until the real purchase dates are added.':'';
}
async function renderPast(){
  try{past??=await call('past_exits');}catch(x){return toast(x.message,true);}
  const q=$('#p-q').value.trim().toLowerCase(),r=past.filter(x=>(x.scrip+' '+x.date).toLowerCase().includes(q));
  $('#p-count').textContent=`${num(r.length)} exits, total P&L ${rs(sum(r,'pnl'))}`;
  $('#p-table').innerHTML=tbl(['Date','Stock','Industry','>Qty','>Price','>Exit price','>P&amp;L (₹)'],r.map(x=>`<tr><td>${day(x.date)}</td><td>${link(x.scrip)}</td><td>${esc(x.industry)}</td>${n(x.qty)}${n(x.avg,2)}${n(x.price,2)}${c(x.pnl)}</tr>`));
}
async function renderAveraging(){
  try{pastAvg??=await call('past_averages');}catch(x){return toast(x.message,true);}
  if(!S)return;
  const q=$('#v-q').value.trim().toLowerCase(),r=[...[...S.averages].reverse(),...pastAvg].filter(x=>(x.scrip+' '+x.date).toLowerCase().includes(q));
  $('#v-count').textContent=`${num(r.length)} averaging${r.length===1?'':'s'}`;
  $('#v-table').innerHTML=tbl(['Date','Stock','Held as','Account','>Old qty','>Old price','>Added qty','>Buy price','>Added value','>New qty','>New price','>New value','>Price change'],
    r.map(x=>`<tr><td>${x.date?day(x.date):'Not in Excel'}</td><td>${link(x.scrip)}</td><td>${esc([x.tag||x.type,x.note].filter(Boolean).join(', '))}</td><td>${esc(x.account||'')}</td>${n(x.old_qty)}${n(x.old_avg,2)}${n(x.qty)}${n(x.price,2)}${n(x.qty*x.price)}${n(x.new_qty)}<td class="n"><b>${num(x.new_avg,2)}</b></td>${n(x.new_qty*x.new_avg)}<td class="n">${x.new_avg>=x.old_avg?'+':''}${num(x.new_avg-x.old_avg,2)}</td></tr>`));
}
/* dividends */
const fyName=y=>'FY'+String(y).slice(2), net=x=>x.gross-(x.tds||0), divDay=x=>x.date||x.record_date;
const blank='<td class="n">-</td>', opt=(v,d=0)=>v==null?blank:n(v,d);
// TDS is known only when every row has it (the Excel records it from FY27)
const divSum=(name,r)=>{const known=r.length&&r.every(x=>x.tds!=null);return {name,count:r.length,gross:sum(r,'gross'),tds:known?sum(r,'tds'):null,net:known?r.reduce((a,x)=>a+net(x),0):null};};
const by=(r,f)=>{const g=new Map();r.forEach(x=>{const k=f(x);g.has(k)?g.get(k).push(x):g.set(k,[x]);});return [...g].map(([k,v])=>divSum(k,v));};
const divTable=(title,rows,all,cell=esc)=>tbl([title,'>Dividends','>Gross (₹)','>TDS (₹)','>Net (₹)'],rows.map(o=>`<tr><td>${cell(o.name)}</td>${n(o.count)}${n(o.gross)}${opt(o.tds)}${opt(o.net)}</tr>`),rows.length?`<td>Total</td>${n(all.count)}${n(all.gross)}${opt(all.tds)}${opt(all.net)}`:'');
function renderComing(){
  const when=divEv.checked?`Last checked ${day(divEv.checked)}, ${divEv.checked.slice(11,16)}.`:'Not checked yet.';
  $('#dv-check').innerHTML=`<span>${when} ${esc(divEv.problem)}</span>${can()?'<button class="btn small" id="dv-now">Check now</button>':''}`;
  const rows=[];
  for(const e of divEv.events){
    const P=S.positions.filter(p=>p.scrip===e.scrip),qty=sum(P,'qty'),due=e.ex_date<=S.today;
    // after the ex-date a dividend shows here only if NSE's text did not give a clear amount and nobody entered it
    if(!P.length||(due&&(e.dps!=null||e.ex_date<=S.start_date||divs.some(x=>x.scrip===e.scrip&&divDay(x)>=e.ex_date))))continue;
    rows.push(`<tr><td>${link(e.scrip)}</td><td>${day(e.ex_date)}</td><td>${day(e.record_date)}</td>${opt(e.dps,2)}<td>${esc(P.map(p=>`${p.account} ${num(p.qty)}`).join(', '))}</td>${e.dps==null?blank:n(e.dps*qty)}<td>${e.dps==null?`Amount not clear, please add it yourself: ${esc(e.subject)}`:'Will be entered on the ex-date'}</td></tr>`);
  }
  $('#dv-next').innerHTML=rows.length?tbl(['Stock','Ex-date','Record date','>Per share','Held now','>Expected gross (₹)',''],rows):'<p class="tally" style="margin:12px">No dividend announced yet for the stocks you hold.</p>';
}
async function renderDividends(){
  try{[divs,divEv]=await Promise.all([divs??call('dividends'),call('dividend_events')]);}catch(x){return toast(x.message,true);}
  if(!S)return;
  renderComing();
  const years=[...new Set(divs.map(x=>x.fy))].sort((a,b)=>b-a);
  if(divYear!==0&&!years.includes(divYear))divYear=years[0]??0;
  $('#dv-add').hidden=!can();
  $('#dv-years').innerHTML=[...years,0].map(y=>`<button type="button" data-fy="${y}" aria-pressed="${y===divYear}">${y?fyName(y):'All years'}</button>`).join('');
  const R=divs.filter(x=>!divYear||x.fy===divYear),all=divSum('',R),accs=[...new Set([...S.accounts,...R.map(x=>x.account)])],hd=R.filter(x=>x.note==='HDFC sheet'),au=R.filter(x=>x.event&&!x.date);
  const no='Not recorded in the Excel before FY27';
  $('#dv-stats').innerHTML=[['Gross dividend',rs(all.gross),hd.length?`Includes ${rs(sum(hd,'gross'))} from the HDFC sheet`:''],['TDS',all.tds==null?'-':rs(all.tds),all.tds==null?no:''],['Net dividend',all.net==null?'-':rs(all.net),all.net==null?no:au.length?`Includes ${rs(au.reduce((a,x)=>a+net(x),0))} entered automatically, credit date not added`:''],['Dividends',num(all.count),`${new Set(R.map(x=>x.scrip)).size} stocks`]]
    .map(x=>`<div class="stat"><small>${x[0]}</small><b>${x[1]}</b><em>${x[2]}</em></div>`).join('');
  // all years: one line a year, one column an account
  $('#dv-acc').innerHTML=divYear?divTable('Account',by(R,x=>x.account).sort((a,b)=>accs.indexOf(a.name)-accs.indexOf(b.name)),all)
    :tbl(['Gross (₹)',...accs.map(a=>'>'+esc(a)),'>Total'],years.map(y=>{const r=R.filter(x=>x.fy===y);return `<tr><td>${fyName(y)}</td>${accs.map(a=>{const v=sum(r.filter(x=>x.account===a),'gross');return v?n(v):blank;}).join('')}<td class="n"><b>${num(sum(r,'gross'))}</b></td></tr>`;}),`<td>Total</td>${accs.map(a=>n(sum(R.filter(x=>x.account===a),'gross'))).join('')}${n(all.gross)}`);
  $('#dv-stock').innerHTML=divTable('Stock',by(R,x=>x.scrip).sort((a,b)=>b.gross-a.gross),all,link);
  const q=$('#dv-q').value.trim().toLowerCase(),r=R.filter(x=>[x.scrip,x.account,x.type,x.note].join(' ').toLowerCase().includes(q));
  $('#dv-count').textContent=`${num(r.length)} dividend${r.length===1?'':'s'}, gross ${rs(sum(r,'gross'))}`;
  $('#dv-table').innerHTML=tbl(['Date','Stock','Account','Type','>Qty','>Per share','>Gross (₹)','>TDS (₹)','>Net (₹)','By',''],
    r.map(x=>`<tr><td>${divDay(x)?`${day(divDay(x))}<br><small>${x.date?'Credited':'Record date'}</small>`:`${fyName(x.fy)}<br><small>No date in Excel</small>`}</td><td>${link(x.scrip)}${x.note?`<br><small>${esc(x.note)}</small>`:''}</td><td>${esc(x.account)}</td><td>${esc(x.type)}</td>${n(x.qty)}${n(x.dps,2)}${n(x.gross)}${opt(x.tds)}${x.tds==null?blank:n(net(x))}<td>${byWho('dividend',x.id,x.by_user)}</td><td>${can()?rowBtns('dividend',x.id,1):''}</td></tr>`));
}
const DF=$('#div-form').elements;
// office rule: 10% TDS on a payment above 10,000, none on F&O. It can be typed over.
const divRule=()=>{const g=DF.qty.value*DF.dps.value;return g>10000&&!DF.type.value.startsWith('F&O')?+(g*.1).toFixed(2):0;};
let tdsTyped=false;
function divForm(e){
  const s=DF.scrip.value.trim().toUpperCase(),at=e?.target.name;
  if(at==='tds')tdsTyped=DF.tds.value!=='';
  const P=S.positions.filter(p=>p.scrip===s&&p.account===DF.account.value&&(p.type==='F&O')===DF.type.value.startsWith('F&O')),held=sum(P,'qty');
  if(['scrip','account','type'].includes(at))DF.qty.value=held||'';      // start from what this account holds now
  $('#dv-held').textContent=held?`Quantity (holds ${num(held)} now)`:'Quantity';
  if(!tdsTyped)DF.tds.value=DF.qty.value&&DF.dps.value?divRule():'';
  const g=DF.qty.value*DF.dps.value;
  $('#dv-sum').textContent=g?`Gross ${rs(g)}, TDS ${rs(DF.tds.value)}, net ${rs(g-DF.tds.value)}`:'TDS fills in at 10% when the dividend is above ₹10,000. You can change it.';
}
$('#dv-add').onclick=()=>{
  $('#div-form').reset();$('#dv-err').textContent='';tdsTyped=false;
  DF.account.innerHTML=S.accounts.map(a=>`<option>${esc(a)}</option>`).join('');DF.type.innerHTML=S.div_types.map(a=>`<option>${esc(a)}</option>`).join('');
  DF.date.max=DF.record_date.max=DF.date.value=S.today;divForm();$('#div').showModal();
};
$('#div-form').addEventListener('input',divForm);
$('#div-form').onsubmit=async e=>{
  e.preventDefault();const b=Object.fromEntries(new FormData(e.target)),btn=e.submitter;b.scrip=b.scrip.trim().toUpperCase();$('#dv-err').textContent='';
  const twin=divs.find(x=>x.scrip===b.scrip&&x.account===b.account&&x.qty===+b.qty&&x.dps===+b.dps&&(b.date?x.date===b.date:x.record_date===b.record_date))||divs.find(x=>x.event&&x.scrip===b.scrip&&x.account===b.account&&x.dps===+b.dps);
  if(twin&&!confirm(`The same dividend is already saved: ${b.scrip}, ${b.account}, ${num(twin.qty)} shares${twin.event?', entered automatically':''}.\nSave it again?`))return;
  if(btn)btn.disabled=true;
  // the stock, dates and rate stay filled in, ready for the next account
  try{const r=await call('dividend',b);divs=null;divYear=null;DF.qty.value=DF.tds.value='';tdsTyped=false;divForm();await renderDividends();toast(r.msg);}
  catch(x){$('#dv-err').textContent=x.message;}finally{if(btn)btn.disabled=false;}
};
function renderDaily(){
  const r=S.master,inv=sum(r,'cost'),pl=sum(r,'pnl'),tv=sum(r,'tv'),d=sum(r,'day');
  $('#d-title').textContent=S.prices.newest?'Portfolio as on '+day(S.prices.newest):'Portfolio';
  $('#d-sum').innerHTML=`Change today <b class="${cls(d)}">${rs(d)}</b>`;
  $('#d-table').innerHTML=tbl(['Sr.No.','Scrip','Industry','Qty','Price','Invt Value','Market Price','Market Value','P&amp;L (INR)','P&amp;L (%)','Target Price','Target Value','Target P&amp;L (INR)','Target P&amp;L (%)','Type'],
    r.map((x,i)=>`<tr>${n(i+1)}<td>${esc(x.scrip)}</td><td>${esc(x.industry)}</td>${n(x.qty)}${n(x.avg,2)}${n(x.cost)}${n(x.price,2)}${n(x.mv)}${red(x.pnl)}${red(x.pnl_pct,2)}${n(x.target,2)}${n(x.tv)}${red(x.tpnl)}${red(x.tpnl_pct)}<td>${esc(x.type)}</td></tr>`),
    `${E}<td>TOTAL</td>${E}${n(sum(r,'qty'))}${E}${n(inv)}${E}${n(sum(r,'mv'))}${red(pl)}${red(inv?pl/inv*100:0,2)}${E}${n(tv)}${red(tv-inv)}${red(inv?(tv/inv-1)*100:0)}${E}`
    +[['Unrealized',pl],['Realized',S.excel_realised+sum(S.exits,'pnl')]].map(x=>`</tr><tr>${E.repeat(7)}<td>${x[0]}</td>${red(x[1])}${E.repeat(6)}`).join(''));
}
function desc(e){
  const ch=e.charges?`, charges ₹${num(e.charges,2)}`:'';
  if(e.kind==='OPEN')return `${num(e.qty)} at ₹${num(e.price,2)}, carried cost ₹${num(e.price2,2)}`;
  if(e.kind==='ROLL')return `Sold old month ₹${num(e.price,2)}, bought new month ₹${num(e.price2,2)}${ch}`;
  if(e.kind==='MOVE')return `${num(e.qty)} moved to ${e.account2} ${e.type2}: sold ₹${num(e.price,2)}, bought ₹${num(e.price2,2)}${ch}`;
  return `${num(e.qty)} at ₹${num(e.price,2)}${ch}`;
}
const EH=['Date','Stock','Entry','Account','Type','Details','By',''];
const entryRow=e=>`<tr><td>${day(e.date)}</td><td>${link(e.scrip)}</td><td>${NAME[e.kind]}</td><td>${esc(e.account)}</td><td>${esc(e.type)}</td><td>${esc(desc(e))}</td><td>${byWho('entry',e.id,e.by_user)}</td><td>${canEntry(e)?rowBtns('entry',e.id,1):''}</td></tr>`;
const byWho=(what,id,by)=>{const e=S.edited[what+':'+id];return esc(by)+(e?`<br><small>Edited by ${esc(e.user)}, ${day(e.at)}</small>`:'');};
const rowBtns=(what,id,del)=>`<div class="rowbtns"><button class="btn small" data-edit="${what}:${id}">Edit</button>${del?`<button class="btn small danger" data-del="${what}:${id}">Delete</button>`:''}</div>`;
const canEntry=e=>can()&&(e.kind!=='OPEN'||me.role==='admin');
async function loadPast(){[past,pastAvg,divs]=await Promise.all([past??call('past_exits'),pastAvg??call('past_averages'),divs??call('dividends')]);}
// every record of one stock, newest first: entries made here, then the old exits and averagings from the Excel
function stockRows(s){
  const own=S.entries.filter(e=>e.scrip===s).map(e=>{const x=S.exits.find(y=>y.id===e.id),ch=e.charges?`Charges ₹${num(e.charges,2)}`:'';
    return {what:'entry',date:e.date,id:e.id,name:NAME[e.kind],acc:e.account,type:e.type,qty:e.qty,price:e.price,pnl:x?.pnl,by:e.by_user,btn:canEntry(e)?rowBtns('entry',e.id,1):'',
      info:[e.kind==='OPEN'?`Carried cost ₹${num(e.price2,2)}`:e.kind==='ROLL'?`Sold ₹${num(e.price,2)}, bought ₹${num(e.price2,2)}`:e.kind==='MOVE'?`To ${e.account2} ${e.type2}, bought ₹${num(e.price2,2)}`:x?`Average cost ₹${num(x.avg,2)}`:'',ch].filter(Boolean).join('. ')};});
  const ex=past.filter(x=>x.scrip===s).map(x=>({what:'exit',date:x.date,id:x.id,name:'Exit',qty:x.qty,price:x.price,pnl:x.pnl,by:'Excel',info:`Buy price ₹${num(x.avg,2)}`,btn:can()?rowBtns('exit',x.id):''}));
  const av=pastAvg.filter(x=>x.scrip===s).map(x=>({what:'average',date:x.date,id:x.id,name:'Averaging',type:x.tag,qty:x.qty,price:x.price,by:'Excel',info:`${x.note?x.note+'. ':''}Average ₹${num(x.old_avg,2)} → ₹${num(x.new_avg,2)}, qty ${num(x.old_qty)} → ${num(x.new_qty)}`,btn:can()?rowBtns('average',x.id):''}));
  const dv=divs.filter(x=>x.scrip===s).map(x=>({what:'dividend',date:divDay(x),when:fyName(x.fy),id:x.id,name:'Dividend',acc:x.account,type:x.type,qty:x.qty,price:x.dps,by:x.by_user,info:[x.tds==null?'':x.tds?`TDS ₹${num(x.tds)}, net ₹${num(net(x))}`:'No TDS',x.note].filter(Boolean).join('. '),btn:can()?rowBtns('dividend',x.id,1):''}));
  return [...own,...ex,...av,...dv].sort((a,b)=>b.date.localeCompare(a.date)||b.id-a.id);
}
async function showStock(s,box){
  try{await loadPast();}catch(x){return toast(x.message,true);}
  if(!S)return;
  const st=S.stocks[s],P=S.positions.filter(p=>p.scrip===s),R=stockRows(s),D=divs.filter(x=>x.scrip===s),qty=sum(P,'qty'),cost=sum(P,'cost'),mv=sum(P,'mv'),real=sum(R.filter(x=>x.pnl!=null),'pnl');
  const cards=[['Held now',num(qty),0,P.map(p=>`${p.account} ${num(p.qty)} (${p.tag})`).join(', ')],['Average price',qty?'₹'+num(cost/qty,2):'-',0,qty?'Invested '+rs(cost):''],['Market value',rs(mv),0,st?.price?'Price ₹'+num(st.price,2):''],
    ['Unrealised P&L',rs(mv-cost),mv-cost,cost?num((mv/cost-1)*100,2)+'%':''],['Realised P&L, this stock',rs(real),real,`${R.filter(x=>x.pnl!=null).length} exits`],['Dividends, gross',rs(sum(D,'gross')),0,D.length?`${D.length} dividend${D.length>1?'s':''}`:'None recorded']];
  const html=`<div class="stats six">${cards.map(x=>`<div class="stat"><small>${esc(x[0])}</small><b class="${cls(x[2])}">${x[1]}</b><em>${esc(x[3])}</em></div>`).join('')}</div>
    <h2>Every trade</h2><div class="tw">${tbl(['Date','Entry','Account','Type','>Qty','>Price','>Value','>P&amp;L (₹)','Details','By',''],R.map(x=>`<tr><td>${x.date?day(x.date):x.when||'Not in Excel'}</td><td><b>${x.name}</b></td><td>${esc(x.acc||'')}</td><td>${esc(x.type||'')}</td>${x.qty?n(x.qty):'<td class="n">All</td>'}${n(x.price,2)}${x.qty?n(x.qty*x.price):E}${x.pnl==null?E:c(x.pnl)}<td class="details">${esc(x.info)}</td><td>${byWho(x.what,x.id,x.by)}</td><td>${x.btn}</td></tr>`))}</div>`
    +(can()&&st?`<h2>Target and details</h2><form class="inline" data-stock><label>Target price (₹)<input name="target" type="number" min="0" step="any" value="${esc(st.target)}"></label><label>Industry<input name="industry" list="inds" maxlength="40" value="${esc(st.industry)}"></label><label>Remark<input name="remark" maxlength="60" value="${esc(st.remark)}"></label>${P.filter(p=>p.type==='Cash').map(p=>`<label>${esc(p.account)} held as<select data-acc="${esc(p.account)}">${(S.tags.includes(p.tag)?S.tags:[p.tag,...S.tags]).map(t=>`<option${t===p.tag?' selected':''}>${esc(t)}</option>`).join('')}</select></label>`).join('')}<button class="btn primary">Save details</button></form>`:'');
  if(!box){$('#h-title').textContent=s;$('#h-sub').textContent=[st?.name,st?.industry].filter(Boolean).join(', ');if(!$('#hist').open)$('#hist').showModal();}
  box=box||$('#h-body');box.innerHTML=(box.id==='s-body'?`<h1 style="margin-bottom:12px">${esc(s)}</h1>`:'')+html;box.dataset.scrip=s;
  const f=box.querySelector('[data-stock]');
  if(f)f.onsubmit=async ev=>{ev.preventDefault();
    const tags=[...f.querySelectorAll('[data-acc]')].filter(x=>S.tags.includes(x.value)).map(x=>({account:x.dataset.acc,tag:x.value}));
    try{const r=await call('stock',{scrip:s,target:f.elements.target.value,industry:f.elements.industry.value,remark:f.elements.remark.value,tags});await load();reshow();toast(r.msg);}catch(x){toast(x.message,true);}};
}
function reshow(){if($('#hist').open)showStock($('#h-body').dataset.scrip);if(curTab==='stock'&&$('#s-body').dataset.scrip)showStock($('#s-body').dataset.scrip,$('#s-body'));}
async function searchStock(pick){
  try{await loadPast();}catch(x){return toast(x.message,true);}
  if(!S)return;
  const flat=t=>t.toUpperCase().replace(/[^A-Z0-9]/g,''),q=flat($('#s-q').value),box=$('#s-body'),hits=$('#s-hits');
  const names=[...new Set([...Object.keys(S.stocks),...past.map(x=>x.scrip),...pastAvg.map(x=>x.scrip),...divs.map(x=>x.scrip)])];
  if(!q){hits.innerHTML='';box.innerHTML='';box.dataset.scrip='';return;}
  const rank=s=>flat(s)===q?0:flat(s).startsWith(q)?1:2;
  const m=names.filter(s=>flat(s).includes(q)||flat(S.stocks[s]?.name||'').includes(q)).sort((a,b)=>rank(a)-rank(b)||a.localeCompare(b));
  if(!m.length){hits.textContent='No trades found for this stock. Use the NSE symbol.';box.innerHTML='';box.dataset.scrip='';return;}
  const s=m.includes(pick)?pick:m[0];
  hits.innerHTML=m.length>1?m.slice(0,12).map(x=>`<button class="btn small" data-pick="${esc(x)}" aria-pressed="${x===s}">${esc(x)}</button>`).join(''):'';
  showStock(s,box);
}
$('#s-q').oninput=()=>searchStock();

/* edit one record */
let editing=null;
const T2=t=>['type','Type',[...new Set([...S.div_types,t])]];
function openEdit(what,id){
  const r=(what==='entry'?S.entries:what==='exit'?past:what==='dividend'?divs:pastAvg).find(x=>x.id===id),k=r.kind;
  const D=['date','Date','date'],Q=['qty','Quantity'],ch=['charges','Brokerage and charges (₹)'],A=['account','Account',S.accounts],T=['type','Type',['Cash','F&O']];
  const f=what==='dividend'?[['date','Credit date','date'],['record_date','Record date','date'],['account','Account',[...new Set([...S.accounts,r.account])]],T2(r.type),Q,['dps','Dividend per share (₹)'],['tds','TDS (₹)'],['note','Note','text']]
    :what==='exit'?[D,Q,['avg','Buy price (₹)'],['price','Exit price (₹)']]
    :what==='average'?(r.note.startsWith('Shifted')?[D]:[D,['old_qty','Old quantity'],['old_avg','Old price (₹)'],['qty','Added quantity'],['price','Buy price (₹)']])
    :k==='OPEN'?[Q,['price','Account price (₹)'],['price2','Carried cost (₹)']]
    :k==='ROLL'?[D,A,['price','Old month sold at (₹)'],['price2','New month bought at (₹)'],ch]
    :k==='MOVE'?[D,Q,A,T,['account2','To account',S.accounts],['type2','To type',['Cash','F&O']],['price','Sold at (₹)'],['price2','Bought at (₹)'],ch]
    :[D,A,T,Q,['price',k==='BUY'?'Buy price (₹)':'Exit price (₹)'],ch];
  editing={what,r};
  $('#e-title').textContent=`Edit ${r.scrip}: ${what==='exit'?'Exit':what==='average'?'Averaging':what==='dividend'?'Dividend':NAME[k]}`;
  $('#e-sub').textContent=what==='dividend'?(r.tds==null?'The Excel has no TDS for this one. Leave it blank if you do not know it.':'If you change the quantity or rate, correct the TDS too.'):what==='exit'?'This is an old exit from the Excel. The realised P&L on the master sheet stays at your Excel’s figure.':what==='average'?'This is an old record from the Excel. Changing it does not change your holding.':k==='OPEN'?'This is the opening balance from the Excel. Changing it changes your holding.':'All sheets update when you save.';
  $('#e-fields').innerHTML=f.map(([key,label,t])=>`<label>${esc(label)}${Array.isArray(t)?`<select name="${key}">${t.map(o=>`<option${o===r[key]?' selected':''}>${esc(o)}</option>`).join('')}</select>`:`<input name="${key}" ${t==='date'?`type="date" max="${S.today}"`:t==='text'?'maxlength="80"':'type="number" min="0" step="any"'} value="${esc(t==='date'||t==='text'?r[key]:r[key]==null?'':+(+r[key]).toFixed(6))}">`}</label>`).join('');
  $('#e-err').textContent='';$('#edit').showModal();
}
$('#edit-form').onsubmit=async e=>{
  e.preventDefault();const {what,r}=editing,b={...r,what};
  // send a number only if it was really changed, so rounding on screen never alters the saved value
  $$('#e-fields [name]').forEach(i=>{if(i.value!==i.defaultValue||i.tagName==='SELECT')b[i.name]=i.value;});
  try{const m=await call('edit',b);if(what==='exit')past=null;if(what==='average')pastAvg=null;if(what==='dividend')divs=null;
    divs=null;$('#edit').close();await load();reshow();if(curTab==='exits')renderPast();toast(m.msg);}
  catch(x){$('#e-err').textContent=x.message;}
};

/* add trade */
const val=id=>$(id).value.trim();
function draft(){
  const b={kind,date:val('#f-date'),price:val('#f-price'),charges:val('#f-charges')};
  if(kind!=='ROLL')b.qty=val('#f-qty');
  if(kind==='BUY')return {...b,scrip:val('#f-scrip').toUpperCase(),name:val('#f-name'),account:val('#f-acc'),type:val('#f-type'),target:val('#f-target'),industry:val('#f-ind'),tag:val('#f-tag')};
  const [scrip,account,type]=(val('#f-pos')||'||').split('|');
  Object.assign(b,{scrip,account,type});
  if(kind!=='SELL')b.price2=val('#f-price2');
  if(kind==='MOVE')Object.assign(b,{account2:val('#f-toacc'),type2:val('#f-totype'),tag:val('#f-tag')});
  return b;
}
const ready=b=>b.scrip&&b.date&&b.price&&(kind==='ROLL'||b.qty)&&(kind==='BUY'||kind==='SELL'||b.price2);
let seq=0,pt;
function preview(){
  clearTimeout(pt);const mine=++seq,b=draft(),box=$('#preview');
  if(!ready(b)){box.textContent='Fill in the form to see how the holding will change.';return;}
  pt=setTimeout(async()=>{
    let out;try{out=await call('preview',b);}catch(x){if(mine===seq)box.innerHTML=`<p class="msg">${esc(x.message)}</p>`;return;}
    if(mine!==seq)return;
    const {before:o,after:a,exit:x,holding:h}=out,r=[['Holding',esc(h.join(', '))],['Quantity',`${num(o?o.qty:0)} → ${num(a?a.qty:0)}`],
      [kind==='BUY'||kind==='SELL'?'Average cost':'Carried cost',`${o?'₹'+num(o.avg,2):'new'} → ${a?'₹'+num(a.avg,2):'closed'}`]];
    if(kind==='BUY')r.push(['Value of this purchase',rs(b.qty*b.price),1]);
    if(x)r.push(['P&amp;L, average cost',rs(x.pnl),1,cls(x.pnl)],['P&amp;L, FIFO (tax)'+(x.fifo_dated?'':', estimate'),rs(x.pnl_fifo),0,cls(x.pnl_fifo)]);
    if(kind==='ROLL'){const d=b.price2-b.price;r.push([d>0?'Contango: buy price goes up by':d<0?'Backwardation: buy price goes down by':'No price difference','₹'+num(Math.abs(d),2),1]);}
    box.innerHTML=`<dl class="pv">${r.map(y=>`<dt class="${y[2]?'big':''}">${y[0]}</dt><dd class="${y[2]?'big':''} ${y[3]||''}">${y[1]}</dd>`).join('')}</dl>`;
  },250);
}
function fields(){
  $$('#form [data-for]').forEach(l=>l.hidden=!l.dataset.for.split(' ').includes(kind));
  const s=val('#f-scrip').toUpperCase();
  if(kind!=='BUY'||!s||S.stocks[s])$('#l-name').hidden=true;
  if((kind==='BUY'?val('#f-type'):val('#f-totype'))==='F&O')$('#l-tag').hidden=true;
  $('#l-price').textContent={BUY:'Buy price (₹)',SELL:'Exit price (₹)',ROLL:'Old month sold at (₹)',MOVE:'Sold at (₹)'}[kind];
  $('#l-price2').textContent=kind==='ROLL'?'New month bought at (₹)':'Bought at (₹)';
}
function fillPos(){
  const P=S.positions.filter(p=>kind!=='ROLL'||p.type==='F&O').sort((a,b)=>a.scrip.localeCompare(b.scrip)),old=val('#f-pos'),k=p=>[p.scrip,p.account,p.type].join('|');
  $('#f-pos').innerHTML=P.map(p=>`<option value="${esc(k(p))}">${esc(p.scrip)}, ${esc(p.account)}, ${esc(p.type)}, ${num(p.qty)} held</option>`).join('');
  if(P.some(p=>k(p)===old))$('#f-pos').value=old;
}
function setKind(k){kind=k;$$('#kinds button').forEach(b=>b.setAttribute('aria-pressed',b.dataset.k===k));fillPos();fields();preview();}
function renderTrade(){
  $('#scrips').innerHTML=Object.values(S.stocks).map(s=>`<option value="${esc(s.scrip)}">`).join('');
  $('#inds').innerHTML=[...new Set(Object.values(S.stocks).map(s=>s.industry))].sort().map(s=>`<option value="${esc(s)}">`).join('');
  $('#recent').innerHTML=tbl(EH,S.entries.filter(e=>e.kind!=='OPEN').sort((a,b)=>b.id-a.id).slice(0,30).map(entryRow));
  fillPos();
}
$('#form').addEventListener('input',e=>{
  if(e.target.id==='f-scrip'){const s=S.stocks[val('#f-scrip').toUpperCase()];if(s){$('#f-target').value=s.target??'';$('#f-ind').value=s.industry;}}
  fields();preview();
});
$('#form').onsubmit=async e=>{
  e.preventDefault();const b=draft(),btn=$('#save');
  if(!ready(b))return toast('Please fill in every box first.',true);
  btn.disabled=true;
  try{const r=await call('entry',b);divs=null;['#f-qty','#f-price','#f-price2','#f-charges','#f-scrip','#f-name','#f-target','#f-ind'].forEach(i=>$(i).value='');await load();fields();preview();toast(r.msg);}
  catch(x){toast(x.message,true);}finally{btn.disabled=false;}
};

/* users */
async function renderPeople(){
  try{
    const [u,a]=await Promise.all([call('users'),call('audit')]);
    $('#u-table').innerHTML=tbl(['User','Role','Status',''],u.map(x=>`<tr><td>${esc(x.name)}</td><td><select data-role-of="${esc(x.name)}" aria-label="Role of ${esc(x.name)}" ${x.name===me.name?'disabled':''}>${['viewer','editor','admin'].map(r=>`<option${r===x.role?' selected':''}>${r}</option>`).join('')}</select></td><td>${x.active?(x.must_change?'Must set own password':'Active'):'Blocked'}</td><td>${x.name===me.name?'You':`<button class="btn small" data-block="${esc(x.name)}" data-active="${x.active?'':'1'}">${x.active?'Block':'Unblock'}</button>`}</td></tr>`));
    $('#audit').innerHTML=tbl(['When','User','Action','Details'],a.map(x=>`<tr><td>${esc(x.at)}</td><td>${esc(x.user)}</td><td>${esc(x.action)}</td><td style="white-space:normal;overflow-wrap:anywhere">${esc(x.detail)}</td></tr>`));
  }catch(x){toast(x.message,true);}
}
async function editUser(b){try{toast((await call('user_edit',b)).msg);}catch(x){toast(x.message,true);}renderPeople();}
$('#add-user').onsubmit=async e=>{e.preventDefault();
  try{const r=await call('user_add',{name:val('#u-name'),role:val('#u-role'),password:$('#u-pw').value});e.target.reset();toast(r.msg);renderPeople();}catch(x){toast(x.message,true);}};
$('#u-table').onchange=e=>{const w=e.target.dataset.roleOf;if(w)editUser({name:w,role:e.target.value});};

/* page */
function render(){renderPrices();renderTrade();renderAcc();renderMaster();renderExits();renderDaily();if(curTab==='averaging')renderAveraging();if(curTab==='dividends')renderDividends();}
function show(t){curTab=t;$$('nav button').forEach(b=>b.setAttribute('aria-current',b.dataset.tab===t));$$('main section').forEach(s=>s.hidden=s.id!==t);
  window.history.replaceState(null,'','#'+t);window.scrollTo(0,0);if(t==='exits')renderPast();if(t==='averaging')renderAveraging();if(t==='dividends')renderDividends();if(t==='stock'){reshow();$('#s-q').focus();}if(t==='people')renderPeople();}
$$('nav button').forEach(b=>b.onclick=()=>show(b.dataset.tab));
$('#kinds').onclick=e=>e.target.dataset.k&&setKind(e.target.dataset.k);
$('#accs').onclick=e=>{if(e.target.dataset.a){curAcc=e.target.dataset.a;renderAcc();}};
$('#m-q').oninput=renderMasterTable;$('#p-q').oninput=renderPast;$('#v-q').oninput=renderAveraging;$('#dv-q').oninput=renderDividends;
$('#dv-check').onclick=async e=>{if(e.target.id!=='dv-now')return;e.target.disabled=true;e.target.textContent='Checking…';
  try{toast((await call('dividend_check',{})).msg);}catch(x){toast(x.message,true);}divs=null;renderDividends();};
$('#dv-years').onclick=e=>{if(e.target.dataset.fy){divYear=+e.target.dataset.fy;renderDividends();}};
$('#print').onclick=()=>window.print();
/* daily sheet as one picture, drawn from the table on screen */
let pic=null;
const picName=()=>`Portfolio ${(S.prices.newest||S.today).slice(0,10)}.png`;
function drawSheet(){
  const table=$('#d-table table'),read=tr=>[...tr.cells].map(td=>({t:td.textContent,num:td.classList.contains('n'),red:td.classList.contains('dn')}));
  const head=[...table.tHead.rows[0].cells].map(th=>{const t=th.textContent,k=t.lastIndexOf(' ');return k<0?[t]:[t.slice(0,k),t.slice(k+1)];});
  const body=[...table.tBodies[0].rows].map(read),total=read(table.tFoot.rows[0]);   // nothing below the total
  const H=20,pad=9,m=20,top=54,headH=40,gap=12,totH=30,cv=document.createElement('canvas'),x=cv.getContext('2d');
  const font=(b,size=13)=>x.font=`${b?'600 ':''}${size}px -apple-system,"Segoe UI",Roboto,Arial,sans-serif`;
  const wide=(t,b)=>{font(b);return x.measureText(t).width;};
  const w=head.map((h,i)=>Math.ceil(Math.max(...h.map(t=>wide(t,true)),wide(total[i].t,true),...body.map(r=>wide(r[i].t,false))))+pad*2);
  const inner=w.reduce((a,b)=>a+b,0),W=inner+m*2,h=top+headH+body.length*H+gap+totH+m,k=2;
  cv.width=W*k;cv.height=h*k;x.scale(k,k);x.textBaseline='middle';
  const box=(col,y,hh)=>{x.fillStyle=col;x.fillRect(m,y,inner,hh);};
  const text=(t,at,y,align,col,b,size)=>{font(b,size);x.fillStyle=col;x.textAlign=align;x.fillText(t,at,y);};
  const line=(r,y,hh,b)=>{let at=m;r.forEach((c,i)=>{text(c.t,c.num?at+w[i]-pad:at+pad,y+hh/2+1,c.num?'right':'left',c.red?'#C62828':'#1A1F1D',b||i===1);at+=w[i];});};
  x.fillStyle='#fff';x.fillRect(0,0,W,h);
  text($('#d-title').textContent,m,top/2+2,'left','#1A1F1D',true,19);
  text($('#d-sum').textContent,W-m,top/2+2,'right',$('#d-sum b').classList.contains('dn')?'#C62828':'#157A43',true,15);
  box('#1F3A5F',top,headH);
  let at=m;head.forEach((hd,i)=>{const n=body[0]?.[i].num;hd.forEach((t,l)=>text(t,n?at+w[i]-pad:at+pad,top+headH/2+1+(hd.length>1?(l?8:-8):0),n?'right':'left','#fff',true));at+=w[i];});
  body.forEach((r,j)=>{const y=top+headH+j*H;if(j%2)box('#F1F5F9',y,H);line(r,y,H);});
  const y=top+headH+body.length*H+gap;
  box('#DCE6F1',y,totH);line(total,y,totH,true);
  // borders: a thin line round every cell, a dark frame round the table and round the total
  const grid=(from,rows,rh)=>{const end=from+rows*rh;x.fillStyle='#A9B4C0';
    for(let j=1;j<rows;j++)x.fillRect(m,from+j*rh-.5,inner,1);
    let c=m;w.slice(0,-1).forEach(v=>{c+=v;x.fillRect(c-.5,from,1,end-from);});};
  const frame=(from,hh)=>{x.strokeStyle='#1F3A5F';x.lineWidth=1.5;x.strokeRect(m,from,inner,hh);};
  grid(top,1,headH);grid(top+headH,body.length,H);grid(y,1,totH);
  frame(top,headH+body.length*H);frame(y,totH);
  return new Promise((ok,no)=>cv.toBlob(b=>b?ok(b):no(Error('Could not make the picture. Please try again.')),'image/png'));
}
$('#pic').onclick=async()=>{
  try{pic=await drawSheet();const i=$('#pic-img');if(i.src)URL.revokeObjectURL(i.src);i.src=URL.createObjectURL(pic);
    $('#pic-share').hidden=!(navigator.canShare&&navigator.canShare({files:[new File([pic],picName(),{type:'image/png'})]}));
    const d=new Date((S.prices.newest||S.today).slice(0,10)+'T00:00'),k=d.getDate(),th=k>10&&k<14?'th':['th','st','nd','rd'][k%10]||'th';
    $('#send-err').textContent='';$('#send-form').hidden=!can()||!S.send_to.length;$('#send-msg').value=`👆🏽Portfolio as on ${k}${th} ${d.toLocaleDateString('en-GB',{month:'long',year:'numeric'})}`;
    $('#send-to').innerHTML=S.send_to.map(t=>`<label><input type="checkbox" value="${t}" checked>${t==='discord'?'Discord':'Telegram'}</label>`).join('');
    $('#pic-dlg').showModal();}catch(x){toast(x.message,true);}
};
$('#send-form').onsubmit=async e=>{
  e.preventDefault();const to=$$('#send-to input:checked').map(x=>x.value),b=$('#send-go');
  if(!to.length)return toast('Choose where to send it.',true);
  if(!confirm(`Send this picture to ${to.map(t=>t==='discord'?'Discord':'Telegram').join(' and ')}?\nEveryone in the channel will see the holdings.`))return;
  $('#send-err').textContent='';b.disabled=true;b.textContent='Sending…';
  try{const image=await new Promise((ok,no)=>{const f=new FileReader();f.onload=()=>ok(f.result.split(',')[1]);f.onerror=no;f.readAsDataURL(pic);});
    const r=await call('send',{to,image,message:$('#send-msg').value});$('#pic-dlg').close();toast(r.msg);}
  catch(x){$('#send-err').textContent=x.message;}finally{b.disabled=false;b.textContent='Send';}
};
$('#pic-copy').onclick=async()=>{try{await navigator.clipboard.write([new ClipboardItem({'image/png':pic})]);$('#pic-dlg').close();toast('Picture copied. Paste it in the WhatsApp chat.');}catch(x){toast('This browser did not allow copying. Use Save picture.',true);}};
$('#pic-save').onclick=()=>{const a=document.createElement('a');a.href=$('#pic-img').src;a.download=picName();a.click();};
$('#pic-share').onclick=()=>navigator.share({files:[new File([pic],picName(),{type:'image/png'})]}).catch(x=>{if(x.name!=='AbortError')toast('Could not share. Use Save picture.',true);});
$('#xlsx').onclick=async()=>{try{const u=URL.createObjectURL(await call('daily.xlsx')),a=document.createElement('a');a.href=u;a.download=`Portfolio ${(S.prices.newest||S.today).slice(0,10)}.xlsx`;a.click();setTimeout(()=>URL.revokeObjectURL(u),10000);}catch(x){toast(x.message,true);}};
document.addEventListener('click',async e=>{
  const t=e.target.closest('[data-h],[data-edit],[data-pick],[data-del],[data-prices],[data-close],[data-block]');if(!t)return;
  if(t.dataset.h)showStock(t.dataset.h);
  else if(t.dataset.edit){const [w,id]=t.dataset.edit.split(':');openEdit(w,+id);}
  else if(t.dataset.pick)searchStock(t.dataset.pick);
  else if('close' in t.dataset)t.closest('dialog').close();
  else if('prices' in t.dataset)refreshPrices();
  else if(t.dataset.block)editUser({name:t.dataset.block,active:!!t.dataset.active});
  else if(t.dataset.del){
    const [what,id]=t.dataset.del.split(':'),dv=what==='dividend',x=(dv?divs:S.entries).find(y=>y.id===+id);
    if(!confirm(dv?`Delete this dividend?\n${x.scrip}, ${x.account}: ${num(x.qty)} shares, ${rs(x.gross)}`:`Delete this entry?\n${NAME[x.kind]}, ${x.scrip}, ${x.account}: ${desc(x)}`))return;
    try{const r=await call('delete',{what,id:x.id});divs=null;await load();reshow();toast(r.msg);}catch(y){toast(y.message,true);}
  }
});
TOKEN?start():signedOut();
