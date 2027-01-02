// Copyright (c) 2026 CodeFalcon
// SPDX-License-Identifier: MIT
const el=id=>document.getElementById(id);
const form=el('config'), dialog=el('dialog'), fields=form.elements;
const amount=(n,coin)=>(n/1e8).toLocaleString('en-US',{maximumFractionDigits:8})+' '+coin;
function renderPayouts(outputs,split,payouts,reward,coin,wallet){
  outputs.replaceChildren();split.replaceChildren();
  for(const p of payouts){
   const part=document.createElement('span');part.style.flex=p.sats+' 1 0';split.append(part);
   const row=document.createElement('div');row.className='out';
   const script=item('button',p.address||p.script);script.className='copy';script.title=p.address?'Copy address':'Address unavailable · Copy output script';

   const label=item('b',p.role);
   if(p.role==='Wallet'&&p.address&&(p.mine||p.address===wallet)){
    const badge=item('span','You');
    badge.className='own-wallet';
    label.append(badge);
   }
   row.append(label,script,item('span',(100*p.sats/reward).toFixed(2)+'%'),item('strong',amount(p.sats,coin)));
   outputs.append(row);
  }
}
function hashrate(value){
 const units=['H/s','kH/s','MH/s','GH/s','TH/s','PH/s','EH/s'];
 let i=0;
 while(value>=1000 && i<units.length-1){value/=1000;i++}
 return value.toLocaleString('en-US',{maximumFractionDigits:2})+' '+units[i];
}
function item(tag,text){
 const node=document.createElement(tag);node.textContent=text;return node;
}
function duration(since){
 const s=Math.max(0,Math.floor(Date.now()/1000)-since);
 return [Math.floor(s/3600),Math.floor(s/60)%60,s%60].map(n=>String(n).padStart(2,'0')).join(':');
}

// LAN dashboards on plain HTTP do not have the secure Clipboard API.
async function copyText(text){
 if(navigator.clipboard?.writeText){
  try{await navigator.clipboard.writeText(text);return true}catch{}
 }
 const field=document.createElement('textarea');
 field.readOnly=true;
 field.value=text;
 field.className='clipboard-source';
 const focus=document.activeElement;
 document.body.append(field);
 try{
  field.focus({preventScroll:true});
  field.select();
  field.setSelectionRange(0,text.length);
  return document.execCommand('copy');
 }catch{return false}
 finally{
  field.remove();
  focus?.focus({preventScroll:true});
 }
}
let copyTimer;
document.addEventListener('click', async event=>{
 const button=event.target.closest('button.copy');if(!button)return;
 const text=button.textContent;
 if(!text)return;
 const copied=await copyText(text);
 clearTimeout(copyTimer);
 document.querySelectorAll('.copy.copied').forEach(b=>b.classList.remove('copied'));
 if(copied)button.classList.add('copied');
 else window.prompt('Select and copy this value:',text);
 const status=el('copyStatus');
 status.textContent=copied?'Copied to clipboard':'Automatic copy unavailable';
 copyTimer=setTimeout(()=>{button.classList.remove('copied');status.textContent=''},2000);
});
 const n=v=>v==null?'—':v.toLocaleString('en-US',{maximumFractionDigits:4});
function diagnostics(d){
 const rows=(id,pairs)=>el(id).replaceChildren(...pairs.flatMap(([key,value])=>[item('dt',key),item('dd',value??'—')]));
 const stat=key=>{const [count,diff]=d.share_stats[key];return n(count)+' · '+n(diff)+' diff'};
 el('ready').textContent=d.online?'● Ready':d.connected?'Connected':'Offline';
 el('ready').className=d.online?'up':'';
 rows('clientStats',[['Local accepted',stat('local_ok')],['Local rejected',stat('local_bad')],
  ['Pool accepted',stat('pool_ok')],['Pool rejected',stat('pool_bad')],['Unconfirmed',stat('unconfirmed')],
  ['Pool minimum',n(d.minimum)],['Pool public key',d.public_key],['Process uptime',duration(Math.floor(Date.now()/1000)-d.uptime)]]);
 const j=d.current_job;
 el('jobNumber').textContent=j?'Job #'+d.job_id:'Waiting for work';
 el('headerStats').closest('details').hidden=!j;
 rows('jobStats',j?[['Height',n(d.height)],['Block value',amount(d.reward,d.coin)],['Difficulty',n(j.difficulty)],
  ['Transactions',n(j.transactions)],['Transaction size',n(j.size)+' B'],['Weight',n(j.weight)],['SigOps',n(j.sigops)],
  ['Verified',new Date(j.created*1000).toLocaleString('en-GB',{hour12:false}).replaceAll('/', '-' )]]:[]);
 rows('headerStats',j?[['Previous block',j.previous],['Target',j.target],['Witness',j.witness],['Block version','0x'+j.version.toString(16)+' · '+j.version],
  ['Bits',j.bits],['Time / min',j.time+' / '+(j.minimum??'—')],['Limits','Size '+n(j.limits[0])+' · Weight '+n(j.limits[1])+' · SigOps '+n(j.limits[2])]]:[]);
}
let initial=true;
const restartDialog=el('restartDialog');
el('restart').onclick=()=>restartDialog.showModal();
el('restartCancel').onclick=()=>restartDialog.close();
restartDialog.onclose=()=>{el('restartForm').reset();el('restartError').textContent=''};
el('restartForm').onsubmit=async e=>{
 e.preventDefault();
 const submit=el('restartConfirm');
 if(submit.disabled)return;
 submit.disabled=true;
 try{
  const key=btoa(Array.from(new TextEncoder().encode(el('restartKey').value),n=>String.fromCharCode(n)).join(''));
  const result=await fetch('/restart',{method:'POST',headers:{'Content-Type':'application/json','X-FalconLink':'settings','X-Settings-Key':key},body:JSON.stringify({confirm:true})});
  if(result.status===401){el('restartLock').hidden=false;el('restartError').textContent='Enter the correct settings password.';return}
  if(!result.ok||!(await result.json()).ok)throw new Error();
  restartDialog.close();el('state').className='';el('state').textContent='Restarting';
 }catch{el('restartError').textContent='Could not confirm restart. Check the gateway status.'}
 finally{submit.disabled=false}
};
function showFeed(id,feed){
 const out=el(id);
 out.className=feed?.connected?'up':feed?.port?'waiting':'';
 const last=feed?.last?' · Last signal '+new Date(feed.last*1000).toLocaleTimeString():'';
 out.textContent=!feed?'Unknown':!feed.port?'Off · RPC only':
  (feed.connected?'● Connected':'Connecting · RPC fallback')+' :'+feed.port+last;
 out.title=feed?.connected&&!feed.last?'ZMQ handshake complete. Waiting for first hashblock.':'';
}
function showPublicIp(address,checking=false){
 const button=el('publicIp'),status=el('ipStatus');
 button.hidden=!address;
 button.textContent=address||'';
 status.hidden=!!address;
 status.textContent=checking?'Checking…':'Unavailable';
}
async function refresh(){
 try{
  const d=await (await fetch('/stats.json',{signal:AbortSignal.timeout(2500)})).json();
  diagnostics(d);
  showPublicIp(d.public_ip,d.checking_ip);
  showFeed('zmqState',d.zmq);
  showFeed('esfZmqState',d.esf_zmq);
  el('auxFeed').hidden=!d.merged;
  el('restartLock').hidden=!d.locked;
  el('restartKey').required=!!d.locked;
  const profile=d.miner_info?.profiles[d.coin.toLowerCase()];
  el('profileNote').hidden=!profile;
  if(profile)el('profileNote').textContent=profile.name+' · '+profile.algorithm+' · SV1. Choose TIDES, SOLO or Surge in Settings.';
  const local=d.miner_host.startsWith('127.');
  el('scope').textContent=!d.listening?'Not listening':local?'Listening · Local only':'● Listening · LAN';
  el('scope').className=d.listening&&!local?'up':'';
  el('endpoint').textContent='stratum+tcp://'+d.miner_host+':'+d.miner_port;
  el('username').textContent=(d.wallet||'YOUR_'+d.coin+'_ADDRESS')+'.worker01';
  el('lan').textContent=!d.listening?(d.listener_error||'Waiting for node and settings.'):local?'Only this computer can connect. Set Gateway LAN IP in Settings for other miners.':`Remote miners: open TCP port ${d.miner_port} on your router and forward it to ${d.miner_host}:${d.miner_port}. Connect using your public IP and this port. Allow only trusted miners.`;
  el('attempt').textContent=d.miner_time?new Date(d.miner_time*1000).toLocaleTimeString()+' · '+d.miner_event:'No miner connections this session.';
  el('linkstate').textContent=d.connected?'● Connected':'Not connected';
  el('linkstate').className=d.connected?'up':'';
  el('upstream').textContent=d.upstream;
  el('payoutMode').textContent=({solo:'SOLO',surge:'Surge',tides:'TIDES'})[d.payout_mode]||'Unknown';
  el('tag').textContent=d.tag||'—';
  const active=d.merged && d.connected && d.online && d.aux_height;
  const refreshing=d.merged && d.connected && d.online && d.aux_state==='refreshing';
  el('mergePanel').hidden=!['XBT','XBTC'].includes(d.coin);
  el('mergeStatus').textContent=!d.merged?'Off':active?'● Active':refreshing?'● Refreshing':'● Waiting';
  el('mergeStatus').className=!d.merged?'off':active||refreshing?'up':'';
  el('auxState').textContent=!d.merged?'Enable ESF in Settings':active
   ?d.coin+' + ESF · '+el('payoutMode').textContent
   :refreshing?'Refreshing job · '+d.coin+' + ESF'
   :!d.aux_local?'Set ESF node in Settings':d.connected&&d.online?(d.aux_status||'Waiting for ESF work')+(d.aux_state==='primary'?' · '+d.coin+' only':''):'Waiting for a pool job';
  el('secondary').textContent=d.miner_tag||'—';
  el('effective').textContent=n(d.requested)+' / '+n(d.minimum_difficulty);
  el('floor').textContent='Pool minimum: '+n(d.minimum)+' · Local-only shares do not earn pool credit.';
  el('state').textContent=d.online?'Online':d.status;
  el('state').className=d.online?'up':'';
  for(const key of ['height','accepted','rejected'])el(key).textContent=d[key]?.toLocaleString()??'—';
  el('rate').textContent=hashrate(d.hashrate);
  el('count').textContent=d.clients.length;
  el('diff').textContent=d.difficulty?'VarDiff · 10s target / FixDiff · d=':'';
  el('empty').hidden=!!d.clients.length;
  el('clients').replaceChildren(...d.clients.map(c=>{
   const row=document.createElement('tr');
   row.title='Upstream difficulty: '+n(c.pool_difficulty);
   for(const v of [c.worker||'Authorizing…',hashrate(c.hashrate),c.difficulty?(c.diff_mode==='FIXED'?'FixDiff ':'VarDiff ')+n(c.difficulty):'—',c.agent||'—',c.ip,duration(c.since),c.accepted,c.local_only||0,c.rejected,c.last?new Date(c.last*1000).toLocaleTimeString():'—'])row.append(item('td',v));
   return row;
  }));
  document.body.dataset.coin=d.coin;
  el('chain').textContent=d.chain;
  el('nodeVersion').textContent=d.node_version||'Unavailable';
  el('auxSoftware').hidden=!(d.merged&&d.aux_local);
  el('auxNodeVersion').textContent=d.aux_node_version||'Unavailable';
  el('primarySymbol').textContent=d.coin;
  el('plan').textContent=el('payoutMode').textContent;
  el('mergeStats').hidden=!(active||refreshing);
  el('auxHeight').textContent=refreshing?'Refreshing…':'#'+n(d.aux_height);
  el('auxAccepted').textContent=n(d.aux_accepted);
  el('auxRejected').textContent=n(d.aux_rejected);
  el('version').textContent='v'+d.version;
  el('reward').textContent=d.reward?'Job #'+d.job_id+' · '+amount(d.reward,d.coin):'';
  renderPayouts(el('outputs'),el('split'),d.payouts,d.reward,d.coin,d.wallet);
  el('auxPayouts').hidden=!d.merged;
  el('auxWait').textContent=refreshing?'Refreshing ESF job…':'Waiting for a verified ESF job.';
  el('auxWait').hidden=!!d.aux_reward;
  el('auxReward').textContent=d.aux_reward?'#'+n(d.aux_height)+' · '+el('payoutMode').textContent+' · '+amount(d.aux_reward,'ESF'):'';
  renderPayouts(el('auxOutputs'),el('auxSplit'),d.aux_payouts||[],d.aux_reward,'ESF');
  el('explain').textContent=d.reward?'Current job · Payout addresses and amounts, not balances. Unrecognized outputs show their scripts. A payout requires an accepted block.'+(d.payouts.some(p=>p.role==='Pool output')?' The pool output may include more than the fee.':''):'Waiting for a verified job. Outputs appear here before mining starts.';
  if(initial&&d.status==='Open settings')await settings();
  initial=false;
 }catch{
  showPublicIp(null);
  showFeed('zmqState');showFeed('esfZmqState');
  el('nodeVersion').textContent='Unavailable';
  el('auxSoftware').hidden=true;
  el('auxPayouts').hidden=true;
  el('mergeStatus').textContent='Unknown';
  el('mergeStats').hidden=true;
  el('mergeStatus').className='off';
  el('auxState').textContent='Gateway data unavailable';
  el('scope').textContent='Unknown';el('scope').className='';el('linkstate').textContent='Unknown';el('linkstate').className='';el('state').textContent='Disconnected';el('state').className=''}
 setTimeout(refresh,3000);
}
let original,access='';
const unlock=el('unlock');
el('cancel').onclick=()=>unlock.close();
unlock.onclose=()=>{el('key').value='';el('wrong').textContent=''};
el('unlock-form').onsubmit=async e=>{
 e.preventDefault();
 access=btoa(Array.from(new TextEncoder().encode(el('key').value),n=>String.fromCharCode(n)).join(''));
 await settings();
};
const names={bc3:'BitcoinIII',fjar:'FJARCODE',xbt:'Bitcoin Knots',xbtc:'Bitcoin Knots Cash',esf:'ElevenSeventyFive'};
function showAux(){
 const enabled=['xbt','xbtc'].includes(fields.coin.value)&&el('auxEnabled').checked;
 el('auxOption').hidden=!['xbt','xbtc'].includes(fields.coin.value);
 for(const item of form.querySelectorAll('[data-aux]')){
  item.hidden=!enabled;
  const input=item.querySelector('input');
  if(input){
   input.disabled=!enabled;
   input.required=enabled&&input.name!=='esf_zmq_port'&&(input.type!=='password'||!original.esf_rpcurl);
  }
 }
}
el('auxEnabled').onchange=()=>{showAux();selectPayout()};
function selectPayout(){
 const coin=fields.coin.value,preset=original.presets[coin];
 if(!preset)return;
 const mode=fields.payout_mode.value;
 const port=id=>({solo:original.solo_ports[id],surge:original.surge_ports[id],tides:original.presets[id].pool_port})[mode];
 if(fields.pool_pubkey.value===preset.pool_pubkey&&[preset.pool_port,original.surge_ports[coin],original.solo_ports[coin]].includes(Number(fields.pool_port.value))){
  fields.pool_port.value=port(coin);
 }
 el('payoutHint').textContent='Pool port: '+fields.pool_port.value+
  (['xbt','xbtc'].includes(coin)&&el('auxEnabled').checked?' · ESF: '+port('esf'):'')+
  (mode==='solo'?' · 99% to the finder, 1% pool fee. No shared payouts.':'');
}
form.addEventListener('change',e=>{
 if(e.target.name==='payout_mode')selectPayout();
 if(e.target.name==='coin')selectCoin();
});
fields.pool_port.oninput=selectPayout;
function selectCoin(){
 form.dataset.coin=fields.coin.value.toUpperCase();
 el('primaryNode').textContent=form.dataset.coin;
 const same=fields.coin.value===original.coin;
 const fjar=fields.coin.value==='fjar',bc3=fields.coin.value==='bc3',minimum=bc3?0.0008:fjar?1:2048;
 el('algorithm').textContent=original.profiles[fields.coin.value];
 fields.difficulty.value=same?original.difficulty:minimum;
 fields.minimum_difficulty.value=same?original.minimum_difficulty:(fjar||bc3?0.0001:2048);
 el('diffLabel').textContent=fjar?'Initial difficulty · FJAR units':'Initial difficulty';
 fields.minimum_difficulty.max=fields.difficulty.value;
 fields.difficulty.oninput=()=>{
  const initial=fields.difficulty.valueAsNumber;
  if(!fields.difficulty.validity.valid)return;
  fields.minimum_difficulty.max=initial;
  if(fields.minimum_difficulty.valueAsNumber>initial)fields.minimum_difficulty.value=initial;
 };
 fields.wallet.placeholder=fjar?'FJAR CashAddr or CodeQuantum':'Payout address';
 const preset=original.presets[fields.coin.value];
 fields.wallet.value=same?original.wallet:'';
 fields.esf_address.value=same?original.esf_address||'':'';
 el('auxEnabled').checked=!!fields.esf_address.value;
 showAux();
 for(const k of ['pool_host','pool_port','pool_pubkey'])fields[k].value=same?original[k]:preset?.[k]??'';
 selectPayout();
 fields.zmq_port.value=same?original.zmq_port||'':'';
 el('primaryNode').title=names[fields.coin.value];
 el('hint').textContent=bc3?'Use a synced BitcoinIII node and the BC3Hash library. Connect a BC3Hash miner to the local Stratum port.':preset?'Use a synced '+fields.coin.value.toUpperCase()+' node. For a separate miner, enter the private LAN IP of this computer.':'Experimental profile. Requires a matching FalconLink server, key and port. Do not use a BLAKE2b endpoint.';
}
async function settings(){
 const response=await fetch('/settings',{headers:{'X-Settings-Key':access}});
 if(response.status===401){
  access='';
  if(unlock.open)el('wrong').textContent='Incorrect password. Try again.';
  else unlock.showModal();
  return;
 }
 original=await response.json();
 unlock.close();
 el('remove').hidden=!original.locked;
 form.reset();el('error').textContent='';
 for(const [k,v] of Object.entries(original))if(fields[k])fields[k].value=v;
 selectCoin();dialog.showModal();
}
el('gateway-config').onclick=settings;el('close').onclick=()=>dialog.close();
dialog.onclose=()=>{access='';form.reset()};
form.onsubmit=async event=>{
 event.preventDefault();el('save').disabled=true;
 try{
  if(fields.new_password.value!==el('confirm').value){el('error').textContent='Settings passwords do not match.';return}
  const result=await fetch('/settings',{method:'POST',headers:{'Content-Type':'application/json','X-FalconLink':'settings','X-Settings-Key':access},body:JSON.stringify(Object.fromEntries(new FormData(form)))});
  const data=await result.json();
  if(data.ok)dialog.close();else el('error').textContent=data.error;
 }catch{el('error').textContent='Could not save. Check the gateway connection.'}
 finally{el('save').disabled=false}
};
refresh();
