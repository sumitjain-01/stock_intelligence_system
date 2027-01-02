/* Shared by both pages (/ portfolio, /news news): the menu, the one sign-in, and calls to the server. */
const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)];
const SERVER=(window.DASH_API||'').replace(/\/+$/,'');
let TOKEN='',me=null,ready=()=>{};
try{TOKEN=localStorage.getItem('desk_token')||'';}catch(e){}
const setToken=t=>{TOKEN=t;try{t?localStorage.setItem('desk_token',t):localStorage.removeItem('desk_token');}catch(e){}};
const can=()=>me&&me.role!=='viewer';
let tt;function toast(m,bad){const t=$('#toast');t.textContent=m;t.className='show'+(bad?' bad':'');clearTimeout(tt);tt=setTimeout(()=>t.className='',4500);}

async function request(path,body){
  const h=TOKEN?{Authorization:'Bearer '+TOKEN}:{};if(body)h['Content-Type']='application/json';
  let r;try{r=await fetch(SERVER+path,{method:body?'POST':'GET',headers:h,body:body&&JSON.stringify(body)});}
  catch(e){throw Error('Cannot reach the server. Check your connection.');}
  if(r.ok)return r;
  const j=await r.json().catch(()=>({}));
  if(r.status===401&&TOKEN)signedOut('Please sign in again.');
  throw Error(j.msg||j.error||'Something went wrong. Please try again.');
}
const call=async(path,body)=>{const r=await request('/api/mis/'+path,body);return path.endsWith('.xlsx')?r.blob():r.json();};

/* menu: name, page, section, its tabs, who sees it */
const MENU=[
  ['Portfolio',[['Live MTM','/','mtm'],['Holdings','/','master',[['master','All accounts'],['accounts','By account']]],['Daily sheet','/','daily'],['Add trade','/','trade',0,'editor'],
    ['Stock search','/','stock'],['History','/','exits',[['exits','Exits'],['averaging','Averaging']]],['Dividends','/','dividends'],['Performance','/','performance']]],
  ['News',[['Alerts','/news','news',[['news','All alerts'],['dividends','Dividends announced']]],['Results','/news','results'],['Watchlist','/news','watchlist'],['Heatmaps','/news','heatmaps']]],
  ['Settings',[['News bot','/news','overview',[['overview','Status'],['costs','Costs']]],['Users','/','people',0,'admin']]]];
const PAGE=location.pathname.startsWith('/news')?'/news':'/';
const allowed=i=>!i[4]||me.role==='admin'||i[4]===me.role;
const href=(p,t)=>(p===PAGE?'':p)+'#'+t;
const itemOf=t=>MENU.flatMap(g=>g[1]).find(i=>i[1]===PAGE&&(i[2]===t||(i[3]||[]).some(x=>x[0]===t)));
function drawMenu(){
  $('#side').innerHTML=`<div class="brand">Sambhavna</div><nav aria-label="Main">${MENU.map(([g,items])=>`<p>${g}</p>`+items.filter(allowed).map(i=>`<a href="${href(i[1],i[2])}" data-item="${i[1]+i[2]}">${i[0]}</a>`).join('')).join('')}</nav>
    <div class="me"><b id="who"></b><button id="pw">Change password</button><button id="out">Sign out</button></div>`;
  $('#who').textContent=me.name;
  $('#pw').onclick=()=>askPassword(false);
  $('#out').onclick=()=>call('logout',{}).catch(()=>{}).then(()=>signedOut());
}
/* called by the page whenever it opens a section */
function mark(tab){
  const i=itemOf(tab);document.body.classList.remove('menu');$$('dialog[open]').forEach(d=>d.close());$('#menu').textContent='Menu';
  $$('#side nav a').forEach(a=>a.dataset.item===i[1]+i[2]?a.setAttribute('aria-current','page'):a.removeAttribute('aria-current'));
  $('#tabs').hidden=!i[3];
  $('#tabs').innerHTML=(i[3]||[]).map(x=>`<a href="#${x[0]}"${x[0]===tab?' aria-current="page"':''}>${x[1]}</a>`).join('');
  requestAnimationFrame(()=>scrollTo(0,0));      // the browser would jump to the section itself
  document.title=i[0]+' · Sambhavna';
}

/* sign in */
document.body.insertAdjacentHTML('afterbegin',`<div id="topbar" hidden><div class="brand">Sambhavna</div><button id="menu">Menu</button></div><aside id="side" hidden></aside>
<div id="signin" hidden><form id="login-form"><div class="brand">Sambhavna</div>
  <label>User name<input id="li-user" autocomplete="username" autocapitalize="none" spellcheck="false" required></label><label>Password<input id="li-pw" type="password" autocomplete="current-password" required></label>
  <p class="err" id="li-err" role="alert"></p><button class="btn primary">Sign in</button></form></div>`);
document.body.insertAdjacentHTML('beforeend',`<dialog id="pwd" class="small"><form id="pw-form"><h1>Change password</h1><p class="sub" id="pw-sub"></p>
  <label>Current password<input id="pw-old" type="password" autocomplete="current-password" required></label>
  <label>New password<input id="pw-new" type="password" minlength="10" autocomplete="new-password" required></label>
  <label>New password again<input id="pw-two" type="password" autocomplete="new-password" required></label>
  <p class="err" id="pw-err" role="alert"></p><div class="actions" style="margin:0"><button class="btn primary">Change password</button><button type="button" class="btn" id="pw-cancel">Cancel</button></div></form></dialog>
<div id="toast" role="status"></div>`);
$('#menu').onclick=()=>{$('#menu').textContent=document.body.classList.toggle('menu')?'Close':'Menu';};
// a fresh page load clears everything that was on screen and in memory
function signedOut(msg){setToken('');try{msg?sessionStorage.setItem('desk_msg',msg):sessionStorage.removeItem('desk_msg');}catch(e){}location.reload();}
window.addEventListener('storage',e=>{if(e.key==='desk_token'&&(!e.newValue||!me))location.reload();});
function signIn(msg){$('#signin').hidden=false;$('#li-err').textContent=msg||'';$('#li-user').focus();}
$('#login-form').onsubmit=async e=>{
  e.preventDefault();const b=e.target.querySelector('button');$('#li-err').textContent='';b.disabled=true;
  try{const r=await call('login',{user:$('#li-user').value,password:$('#li-pw').value});setToken(r.token);$('#li-pw').value='';boot(ready);}
  catch(x){$('#li-err').textContent=x.message;$('#li-pw').select();}finally{b.disabled=false;}
};
function askPassword(force){$('#pw-err').textContent='';$('#pw-form').reset();$('#pw-sub').textContent=force?'Choose your own password before you start. At least 10 characters.':'At least 10 characters. You will sign in again afterwards.';$('#pw-cancel').hidden=force;$('#pwd').dataset.force=force?'1':'';$('#pwd').showModal();}
$('#pw-cancel').onclick=()=>$('#pwd').close();
$('#pwd').addEventListener('cancel',e=>{if($('#pwd').dataset.force)e.preventDefault();});
$('#pw-form').onsubmit=async e=>{
  e.preventDefault();
  if($('#pw-new').value!==$('#pw-two').value){$('#pw-err').textContent='The two new passwords do not match.';return;}
  try{const r=await call('password',{old:$('#pw-old').value,new:$('#pw-new').value});signedOut(r.msg);}catch(x){$('#pw-err').textContent=x.message;}
};
/* start the page once someone is signed in */
async function boot(go){
  ready=go;let msg='';try{msg=sessionStorage.getItem('desk_msg')||'';sessionStorage.removeItem('desk_msg');}catch(e){}
  if(!TOKEN)return signIn(msg);
  try{me=await call('me');}catch(x){if(TOKEN)signIn(x.message);return;}
  $('#signin').hidden=true;
  if(me.must_change)return askPassword(true);
  drawMenu();$('#side').hidden=$('#topbar').hidden=false;
  try{await go();}catch(x){toast(x.message,true);}
}
