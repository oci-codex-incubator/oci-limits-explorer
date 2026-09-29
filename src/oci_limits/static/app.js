'use strict';
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const displayStatus = s => s==='CANCELED'?'WITHDRAWN':s;
const fmt = v => v == null ? '—' : Number(v).toLocaleString();
let csrf='', context='', view='explorer', state={rows:[],regions:[],completed:[],compartments:[]}, page=0, timer, drawerEpoch=0;
let tickets=[], policies=[], listErrors=[], listLoading=false, listError='', listEpoch=0, listPending=false;
let pollEpoch=0, scanChanging=false;
let servicesPrompted='', logsTimer, logsEpoch=0, logCursor=0, logGeneration=null, logEntries=[];
const PAGE_SIZE=12;
const QUOTA_EDITOR_MAX_STATEMENTS=100;
async function api(path, options={}) {
  const expected=context;
  const response=await fetch(`/api/${path}`, {...options, headers:{'Content-Type':'application/json','X-CSRF-Token':csrf,'X-Context':context,...options.headers}});
  const data=await response.json();
  if (!response.ok) { const error=new Error(typeof data.detail==='string' ? data.detail : 'Check the form fields and try again.'); error.status=response.status; throw error; }
  if (expected!==context && path!=='connect' && path!=='session') throw new Error('Workspace changed. Open the item again.');
  return data;
}
function notice(text='') { $('#notice').hidden=!text; $('#notice').textContent=text; }
function toast(text) { $('#toast').textContent=text; $('#toast').hidden=false; setTimeout(()=>$('#toast').hidden=true,4500); }
function empty(title, text) { return `<div class="empty"><div class="empty-symbol">◎</div><h2>${esc(title)}</h2><p>${esc(text)}</p></div>`; }
function errorMarkup(e) { return `<div class="error" role="alert">${esc(e.message||e)}<br><button type="button" class="text-button show-logs">View application logs →</button></div>`; }
function optionList(items, selected='', placeholder='') { return (placeholder?`<option value="">${esc(placeholder)}</option>`:'') + items.map(x=>`<option value="${esc(x.id)}" ${x.id===selected?'selected':''}>${esc(x.name)}</option>`).join(''); }
function updateFilters() {
  const r=$('#region').value, s=$('#service').value;
  $('#region').innerHTML=optionList((state.regions||[]).map(r=>({id:r,name:r})),r,'All regions');
  const services=[...new Map(state.rows.map(r=>[r.service,r.service_label||r.service])).entries()].sort((a,b)=>a[1].localeCompare(b[1]));
  $('#service').innerHTML=optionList(services.map(([id,name])=>({id,name})),s,'All services');
}
function updateRequestRegions() {
  const select=$('#request-region'), selected=select.value;
  const regions=[...new Set([...(state.regions||[]),...tickets.flatMap(t=>[t.request_region,...(t.resources||[]).map(r=>r.region)]).filter(Boolean)])];
  select.innerHTML=optionList(regions.map(region=>({id:region,name:region})),selected,'All regions');
}
async function connect() {
  pollEpoch++; clearTimeout(timer); closeDrawer(); context=''; listEpoch++; tickets=[]; policies=[]; listError=''; listLoading=false; listPending=view!=='explorer'; notice(); page=0;
  $('#connect').disabled=true;$('#request-scope').textContent='';
  const profile=$('#profile').value, demo=profile==='__demo__';
  const preference=loadServicePreference(profile); servicesPrompted='';
  state={rows:[],regions:[],completed:[],compartments:[],status:'connecting',mode:demo?'demo':'live'};
  render();
  try {
    const result=await api('connect',{method:'POST',body:JSON.stringify({profile:demo?'Demo':profile,mode:demo?'demo':'live',auto_load:demo||preference!==undefined,selected_services:preference??null,scan_all_regions:loadRegionPreference(profile)})});
    context=result.context; await poll();
  } catch(e) { notice(e.message); }
  finally { $('#connect').disabled=false; }
}
async function poll() {
  const current=context, epoch=pollEpoch;
  try {
    const data=await api('state');
    if(epoch!==pollEpoch || current!==context || (data.context && data.context!==context)) return;
    state=data; updateFilters(); render();
    if(listPending && view!=='explorer' && !['connecting','disconnected','error'].includes(state.status)) loadList();
    if(['connecting','discovering','loading'].includes(state.status)) timer=setTimeout(()=>{if(epoch===pollEpoch)poll();},1000);
    else if(state.status==='choosing' && servicesPrompted!==context) { servicesPrompted=context; configureServices(); }
    else if(view!=='explorer' && !listLoading) await loadList();
  } catch(e) { if(epoch===pollEpoch)notice(e.message); }
}
function searchMatch(text) {
  const words=$('#search').value.toLowerCase().trim().split(/\s+/).filter(Boolean);
  const original=String(text).toLowerCase();
  const aliases=original + (/ocpu|core/.test(original)?' cpu cpus processor processors':'');
  return words.every(w=>aliases.includes(w));
}
function render() {
  const demo=state.mode==='demo';
  $('#demo-banner').hidden=!demo; $('#mode-badge').textContent=demo?'Demo mode':state.profile?`OCI · ${state.profile}`:'Not connected';
  $('#mode-badge').className=`badge ${demo?'demo':'live'}`;
  $('#stat-limits').textContent=fmt(state.rows.length);
  $('#stat-services').textContent=fmt(new Set(state.rows.map(r=>r.service)).size);
  $('#stat-regions').textContent=`${state.completed?.length||0} / ${state.regions?.length||0}`;
  $('#stat-progress').textContent=state.status==='loading'?'Discovering in the background…':state.status==='connecting'?'Validating your profile…':state.status==='discovering'?'Discovering service names…':'Subscribed regions';
  $('#load-status').textContent=({ready:'● Selected scan complete',discovering:'◌ Discovering services…',choosing:'Choose services to load',canceled:'◐ Scan stopped',partial:'◐ Partial results',loading:'◌ Loading catalog…',connecting:'◌ Connecting…',error:'Connection needs attention',disconnected:'Choose a workspace'})[state.status]||'Choose a workspace';
  $('#request-count').textContent=tickets.length?String(tickets.filter(t=>['ACTIVE','IN_PROGRESS','ACCEPTED'].includes(t.status)).length):'';
  const errors=[...(state.errors||[]),...listErrors];
  $('#coverage').hidden=!errors.length; $('#coverage-title').textContent=`${errors.length} area${errors.length===1?'':'s'} need attention · results may be incomplete`;
  $('#coverage-errors').innerHTML=errors.map(e=>`<li>${esc(e)}</li>`).join('');
  $('#stats').hidden=view!=='explorer'; $('#filters').hidden=view!=='explorer';
  $('#request-filters').hidden=view!=='requests'; if(view==='requests')updateRequestRegions();
  $('#pagination').innerHTML='';
  $('#configure-services').disabled=scanChanging || !state.services?.length;
  $('#refresh').disabled=scanChanging;
  $('#quota-docs').hidden=view!=='quotas';
  $('#request-scope').hidden=view!=='requests';
  $('#cancel-scan').hidden=state.status!=='loading';
  const totalServices=state.services?.length||0;
  const chosen=state.selected_services==null?totalServices:state.selected_services.length;
  $('#selection-summary').hidden=!totalServices;
  const regionScope=state.scan_all_regions?'all subscribed regions':'home region only';
  $('#selection-summary').textContent=`Loading scope: ${chosen} of ${totalServices} services selected · ${regionScope}. Change this with Services to load.`;
  if(view==='explorer') renderExplorer(); else renderList();
}
function renderExplorer() {
  let rows=state.rows.filter(r=> searchMatch(`${r.description} ${r.name} ${r.service} ${r.service_label}`) && (!$('#region').value||r.region===$('#region').value) && (!$('#service').value||r.service===$('#service').value) && (!$('#eligibility').value||($('#eligibility').value==='increase'?r.increase:r.quota_supported)));
  page=Math.max(0,Math.min(page,Math.ceil(rows.length/PAGE_SIZE)-1));
  $('#result-count').textContent=`${rows.length.toLocaleString()} limits${$('#search').value?' match your search':''}`;
  if(!rows.length){ $('#content').innerHTML=empty(['loading','connecting','discovering'].includes(state.status)?'Your catalog is on its way…':'No limits to show',state.status==='error'?'Open scan details below to see what needs attention.':state.rows.length?'Try a different search or clear your filters.':'Choose an OCI profile and connect, or explore the demo workspace.'); return; }
  $('#content').innerHTML=`<table><thead><tr><th>Resource / limit</th><th>Service</th><th>Region / scope</th><th>Limit</th><th><span class="sr-only">Actions</span></th></tr></thead><tbody>${rows.slice(page*PAGE_SIZE,(page+1)*PAGE_SIZE).map(r=>`<tr><td><button class="resource-button" data-detail="${esc(r.id)}">${esc(r.description)}</button><span class="code-name" title="${esc(r.name)}">${esc(r.name)}</span></td><td><span class="service-cell"><span class="service-icon">${esc((r.service_label||r.service).slice(0,1))}</span>${esc(r.service_label||r.service)}</span></td><td class="region-cell">${esc(r.scope==='GLOBAL'?'All regions':r.region)}<span class="scope-label">${esc(r.ad||({REGION:'Regional',GLOBAL:'Global'}[r.scope])||r.scope)}</span></td><td class="numeric">${fmt(r.value)}</td><td><button class="row-action" data-increase="${esc(r.id)}" ${!r.increase?'disabled title="OCI does not mark this limit as increase eligible"':''}>Request increase ↗</button></td></tr>`).join('')}</tbody></table>`;
  $('#pagination').innerHTML=`<span>${page+1} of ${Math.ceil(rows.length/PAGE_SIZE)}</span><button id="previous-page" aria-label="Previous page" ${page===0?'disabled':''}>‹</button><button id="next-page" aria-label="Next page" ${(page+1)*PAGE_SIZE>=rows.length?'disabled':''}>›</button>`;
  $('#previous-page').onclick=()=>{page--;render();}; $('#next-page').onclick=()=>{page++;render();};
}
function setView(next) {
  closeDrawer(); view=next; page=0; $('#search').value=''; listErrors=[];
  document.querySelectorAll('.nav').forEach(n=>n.classList.toggle('active',n.dataset.view===view));
  const labels={explorer:['Limits explorer',''],requests:['Increase requests',''],quotas:['Quota policies','']};
  $('#title').textContent=$('#breadcrumb').textContent=labels[view][0]; $('#subtitle').textContent=labels[view][1];
  $('#search').placeholder=view==='explorer'?'Search resources, services, or limit names…':view==='requests'?'Search request number, title, or status…':'Search policy names and compartments…';
  listPending=false; render(); if(view!=='explorer') loadList();
}
async function loadList() {
  if(!context || ['connecting','disconnected'].includes(state.status)){listPending=true;return;}
  if(state.status==='error')return;
  listPending=false;
  const epoch=++listEpoch, requestedView=view; listLoading=true; listError=''; render();
  try {
    if(view==='requests') { const data=await api('requests?include_diagnostics=true'); if(epoch===listEpoch){tickets=data.items;listErrors=data.errors;if(data.all_sources_failed)listError=data.errors.join(' · ');$('#request-scope').textContent=data.scope;} }
    else if(view==='quotas') { const data=await api('quotas'); if(epoch===listEpoch){policies=data.items;listErrors=data.errors;} }
  }catch(e){ if(epoch===listEpoch) listError=e.message; }
  finally{if(epoch===listEpoch){listLoading=false;if(view===requestedView)render();}}
}
function renderList() {
  if(listLoading || listPending){$('#content').innerHTML='<div class="loading">Loading your workspace…</div>';return;}
  if(listError){$('#content').innerHTML=empty('This view needs attention',listError)+'<div class="list-retry"><button class="button secondary show-logs">View application logs</button><button id="retry-list" class="button secondary">Retry loading</button></div>'; $('#retry-list').onclick=loadList;$('#result-count').textContent='Could not load';return;}
  const selectedRegion=view==='requests'?$('#request-region').value:'';
  const list=(view==='requests'?tickets:policies).filter(x=>(!selectedRegion||x.request_region===selectedRegion||(x.resources||[]).some(r=>r.region===selectedRegion))&&searchMatch(view==='requests'?JSON.stringify(x):`${x.name||''} ${x.description||''} ${x.container_name||''}`));
  $('#result-count').textContent=`${list.length} ${view==='requests'?'limit increase requests':'quota policies'}`;
  if(!list.length){$('#content').innerHTML=empty(view==='requests'?(tickets.length?(selectedRegion?`No increase requests in ${selectedRegion}`:'No matching increase requests'):'OCI returned no visible limit requests'):'No matching quota policies',view==='requests'?'Use All regions or choose another region. Request visibility also depends on OCI permissions.':'Connect a profile or adjust your search to see accessible policies.');return;}
  $('#content').innerHTML=list.map(x=>view==='requests'?`<article class="request-card"><div><div class="request-meta">${x.number?`<span class="code-name">${esc(x.number)}</span>`:''}<span class="source-label">${esc(x.source||'Demo')}</span><span class="request-region">${esc(x.request_region||x.resources?.find(r=>r.region)?.region||'Region unavailable')}</span><span class="pill ${['CLOSED','SUCCEEDED','CANCELED'].includes(x.status)?'closed':''}">${esc(displayStatus(x.status))}</span></div><h3><button class="resource-button" data-request="${esc(x.id)}">${esc(x.title)}</button></h3><p>${esc(x.description.slice(0,130))}${x.description.length>130?'…':''}</p></div><button class="row-action" data-request="${esc(x.id)}">View request →</button></article>`:`<article class="request-card"><div><span class="pill">${esc(x.container_name||'Quota policy')}</span><h3><button class="resource-button" data-quota="${esc(x.id)}">${esc(x.name)}</button></h3><p>${esc(x.description||'View policy statements and edit allocation rules.')}</p></div><button class="row-action" data-quota="${esc(x.id)}">Review policy →</button></article>`).join('');
}
function openDrawer(kicker, html) {
  drawerEpoch++; $('#drawer-kicker').textContent=kicker; $('#drawer-body').innerHTML=html;
  if(!$('#drawer').open) $('#drawer').showModal();
  $('#drawer').scrollTop=0; return drawerEpoch;
}
function closeDrawer(){drawerEpoch++;$('#drawer').close();}
function rowFor(id){return state.rows.find(r=>r.id===id);}
function limitScope(r){return r.scope==='GLOBAL'?'Global · all regions':r.scope==='AD'?`Availability domain · ${r.ad||'not returned by OCI'}`:`Region · ${r.region}`;}
function increaseScope(r){return r.scope==='AD'?`<small>Scope</small><strong>Availability domain</strong><span class="scope-label">${esc(r.ad||'not returned by OCI')}</span>`:`<small>Scope</small><strong class="region-cell">${esc(limitScope(r))}</strong>`;}
function resourceIntro(r, showScope=false){const adScope=showScope&&r.scope==='AD';return `<h2 id="drawer-title">${esc(r.description)}</h2><p class="detail-name">${esc(r.name)}</p><p>${esc(r.service_label||r.service)} · ${esc(adScope?'Availability domain':showScope?limitScope(r):r.region)}${showScope||!r.ad?'':` · ${esc(r.ad)}`}</p>${adScope?`<p class="scope-label">${esc(r.ad||'not returned by OCI')}</p>`:''}`;}
async function detail(id) {
  const row=rowFor(id); if(!row)return;
  const epoch=openDrawer('RESOURCE DETAILS',`${resourceIntro(row)}<div class="detail-grid"><div><small>Service limit</small><strong>${fmt(row.value)}</strong></div><div><small>Scope</small><strong>${esc(row.scope)}</strong></div></div><label class="field"><span>Usage in compartment</span><select id="compartment">${optionList(state.compartments)}</select></label><div id="availability"><p>Loading usage…</p></div><button class="button" id="detail-increase" ${!row.increase?'disabled':''}>Request increase ↗</button><p class="form-footer">Usage and available allowance come from OCI. Unknown values are shown as a dash.</p>`);
  $('#detail-increase').onclick=()=>increase(id);
  let availabilityEpoch=0;
  async function usage(){
    const current=++availabilityEpoch;
    $('#availability').innerHTML='<p>Loading usage…</p>';
    try{const d=await api(`availability?row_id=${encodeURIComponent(id)}&compartment=${encodeURIComponent($('#compartment').value)}`);if(epoch!==drawerEpoch||current!==availabilityEpoch)return;
      $('#availability').innerHTML=d.unsupported?'<div class="callout">OCI does not expose availability for this resource.</div>':`<div class="detail-grid"><div><small>Used</small><strong>${fmt(d.fractional_usage??d.used)}</strong></div><div><small>Available</small><strong>${fmt(d.fractional_availability??d.available)}</strong></div><div><small>Effective quota</small><strong>${fmt(d.effective_quota_value)}</strong></div><div><small>Checked</small><strong>Just now</strong></div></div>`;
    }catch(e){if(epoch===drawerEpoch&&current===availabilityEpoch)$('#availability').innerHTML=errorMarkup(e);}
  }
  $('#compartment').onchange=usage;usage();
}
async function increase(id) {
  const row=rowFor(id);if(!row||!row.increase)return;
  const operationId=crypto.randomUUID();let questionsReady=state.mode==='demo';
  const epoch=openDrawer('REQUEST A LIMIT INCREASE',`${resourceIntro(row,true)}<div class="callout">${state.mode==='demo'?'This is a demo request. Nothing will be sent to Oracle.':'Your resource and scope are already selected. Review the target and send directly to Oracle.'}</div><form id="increase-form"><div class="detail-grid"><div><small>Current service limit</small><strong>${fmt(row.value)}</strong></div><div>${increaseScope(row)}</div></div><label class="field"><span>Requested total limit</span><input id="target" type="number" min="${Math.floor(row.value)+1}" step="1" required placeholder="e.g. ${Math.max(1,Math.ceil(row.value*1.5))}"><small>Enter the new total, not the amount to add.</small></label><label class="field"><span>Why do you need more capacity?</span><textarea id="justification" required minlength="10" maxlength="10000" placeholder="Tell Oracle what you’re building, the capacity you need, and when you need it."></textarea></label><div id="increase-questions">${state.mode==='demo'?'':'<p>Checking OCI request requirements…</p>'}</div><div id="duplicates"></div><div id="form-error"></div><button id="send-request" type="submit" class="button" ${questionsReady?'':'disabled'}>${state.mode==='demo'?'Create demo request':'Create increase request'} ↗</button><p class="form-footer">${state.mode==='demo'?'Demo changes last for this connection.':`Submitting creates a real limit increase request using profile ${esc(state.profile)}. Oracle determines approval.`}</p></form>`);
  $('#increase-form').onsubmit=async e=>{
    e.preventDefault();if(!questionsReady)return;
    const target=Number($('#target').value), justification=$('#justification').value;
    const answers=[...document.querySelectorAll('[data-question-id]')].map(input=>({id:input.dataset.questionId,response:input.value.trim()})).filter(answer=>answer.response);
    $('#send-request').disabled=true;$('#send-request').textContent='Submitting…';$('#form-error').innerHTML='';
    try{const result=await api('requests',{method:'POST',body:JSON.stringify({row_id:id,target,justification,answers,operation_id:operationId})});if(epoch!==drawerEpoch)return;
      toast(`${result.number||'Request'} created`);setView('requests');await showRequest(result.id);
    }catch(err){if(epoch!==drawerEpoch)return;$('#form-error').innerHTML=errorMarkup(err)+ '<p class="form-footer">If the outcome is uncertain, refresh requests before starting another submission.</p>';$('#send-request').disabled=false;$('#send-request').textContent='Retry submission';}
  };
  if(state.mode!=='demo') {
    try { const questions=await api(`request-questions?row_id=${encodeURIComponent(id)}`);if(epoch!==drawerEpoch)return;
      const questionFields=questions.map(question=>{const options=Object.entries(question.options||{});const type=question.question_type==='NUMBER'?'number':'text';const control=options.length?`<select data-question-id="${esc(question.id)}" ${question.is_required?'required':''}>${optionList(options.map(([id,name])=>({id,name})),'',question.is_required?'Select an answer':'No answer')}</select>`:`<input data-question-id="${esc(question.id)}" type="${type}" ${question.is_required?'required':''}>`;return `<label class="field"><span>${esc(question.question_text)}${question.is_required?' · required':''}</span>${control}</label>`;}).join('');
      $('#increase-questions').innerHTML=questions.length?`<h3>Additional OCI request details</h3>${questionFields}`:'<p class="form-footer">No additional OCI details are required for this limit.</p>';
      questionsReady=true;$('#send-request').disabled=false;
    }catch(e){if(epoch===drawerEpoch)$('#increase-questions').innerHTML=errorMarkup(e);}
  }
  try{const existing=await api('requests');if(epoch!==drawerEpoch)return;
    const matches=existing.filter(t=>t.status==='ACTIVE'&&(t.resources||[]).some(r=>r.item?.name===row.name && r.region===row.region));
    if(matches.length)$('#duplicates').innerHTML=`<div class="callout warning">${matches.length} open request(s) already reference this resource and region: ${matches.map(t=>esc(t.number)).join(', ')}. Consider updating an existing request.</div>`;
  }catch(e){if(epoch===drawerEpoch)$('#duplicates').innerHTML='<p class="form-footer">Existing requests could not be checked. Verify that this increase is not already requested.</p>';}
}
async function showRequest(id) {
  const epoch=openDrawer('LIMIT INCREASE REQUEST','<h2 id="drawer-title">Loading request…</h2>');
  try{const ticket=await api(`request?key=${encodeURIComponent(id)}`);if(epoch!==drawerEpoch)return;
    $('#drawer-body').innerHTML=`<span class="pill ${ticket.status==='CLOSED'?'closed':''}">${esc(displayStatus(ticket.status))}</span><h2 id="drawer-title">${esc(ticket.title)}</h2>${ticket.ocid?`<label class="field"><span>Request OCID</span><textarea class="ocid-value" readonly rows="3">${esc(ticket.ocid)}</textarea></label>`:ticket.number?`<p class="detail-name">${esc(ticket.number)}</p>`:''}<h3>Description</h3><div class="pre">${esc(ticket.description)}</div>${ticket.resources?.length?`<h3>Requested resources</h3>${ticket.resources.map(r=>`<div class="callout">${esc(r.item?.name||'Resource')} · ${esc(r.region)}<br>${fmt(r.item?.current_limit)} → ${fmt(r.item?.requested_limit)}${r.ocid?`<details class="item-id"><summary>Resource-item OCID</summary><code>${esc(r.ocid)}</code></details>`:''}</div>`).join('')}`:''}<h3>Activity</h3><div id="comments">${ticket.comments?.length?ticket.comments.map(c=>`<div class="comment"><small>${esc(c.author)}</small><p>${esc(c.text)}</p></div>`).join(''):'<p>Use comments to add context or follow up. Full activity details, when returned by OCI, are available below.</p>'}</div>${ticket.detail?`<details><summary class="muted">OCI request details</summary><pre class="pre">${esc(JSON.stringify(ticket.detail,null,2))}</pre></details>`:''}${ticket.writable===false?`<div class="callout">${esc(ticket.readonly_reason||'This request is read-only for your account.')}${ticket.source==='Limits Increase API'?`<p><a href="https://cloud.oracle.com/support/limit-increases?region=${encodeURIComponent(ticket.request_region||ticket.home_region||state.default_region)}" target="_blank" rel="noopener noreferrer">Open limit requests in OCI Console ↗</a></p>`:''}</div>`:'<form id="comment-form"><label class="field"><span>Add a comment</span><textarea id="comment" required maxlength="10000" placeholder="Add context or follow up with Oracle Support…"></textarea></label><div id="comment-error"></div><button class="button" id="send-comment">Post comment</button></form>'}`;
    if(ticket.withdrawable && ticket.etag){
      $('#drawer-body').insertAdjacentHTML('beforeend',`<section class="withdraw-section"><button id="review-withdraw" class="button danger">Withdraw request…</button><div id="withdraw-review" hidden><h3>Withdraw this request?</h3><p>This withdraws all resource items in <strong>${esc(ticket.title)}</strong>${state.mode==='demo'?' in this demo':` using profile ${esc(state.profile)}`}. ${state.mode==='demo'?'Demo changes stay in this workspace.':'Oracle will stop processing the request.'}</p><p class="detail-name">${esc(ticket.ocid||ticket.number)}</p><div id="withdraw-error"></div><button id="confirm-withdraw" class="button danger">${state.mode==='demo'?'Withdraw demo request':'Withdraw request and all items'}</button><button id="keep-request" class="button secondary">Keep request</button></div></section>`);
      const operationId=crypto.randomUUID();
      $('#review-withdraw').onclick=()=>{$('#withdraw-review').hidden=false;$('#review-withdraw').hidden=true;};
      $('#keep-request').onclick=()=>{$('#withdraw-review').hidden=true;$('#review-withdraw').hidden=false;};
      $('#confirm-withdraw').onclick=async()=>{
        $('#confirm-withdraw').disabled=true;$('#keep-request').disabled=true;
        try{const result=await api(`request/withdraw?key=${encodeURIComponent(id)}`,{method:'POST',body:JSON.stringify({etag:ticket.etag,operation_id:operationId})});
          if(epoch!==drawerEpoch)return;
          tickets=tickets.map(t=>t.id===id?{...t,...result}:t);render();toast('Withdrawal submitted');await showRequest(id);loadList();
        }catch(e){if(epoch!==drawerEpoch)return;$('#withdraw-error').innerHTML=errorMarkup(e);$('#confirm-withdraw').disabled=false;$('#keep-request').disabled=false;}
      };
    }
    if($('#comment-form')){const operationId=crypto.randomUUID();$('#comment-form').onsubmit=async e=>{
      e.preventDefault();$('#send-comment').disabled=true;
      try{await api(`request/comment?key=${encodeURIComponent(id)}`,{method:'POST',body:JSON.stringify({message:$('#comment').value,operation_id:operationId})});if(epoch!==drawerEpoch)return;toast('Comment posted');showRequest(id);}
      catch(err){if(epoch!==drawerEpoch)return;$('#comment-error').innerHTML=errorMarkup(err);$('#send-comment').disabled=false;}
    };}
  }catch(e){if(epoch===drawerEpoch)$('#drawer-body').innerHTML='<h2 id="drawer-title">Could not load request</h2>'+errorMarkup(e);}
}
async function showQuota(id) {
  const epoch=openDrawer('QUOTA POLICY','<h2 id="drawer-title">Loading policy…</h2>');
  try{let policy=await api(`quota?key=${encodeURIComponent(id)}`);if(epoch!==drawerEpoch)return;
    const statementCount=(policy.statements||[]).length, editable=statementCount<=QUOTA_EDITOR_MAX_STATEMENTS;
    $('#drawer-body').innerHTML=`<h2 id="drawer-title">${esc(policy.name)}</h2><p>${esc(policy.description)}</p>${editable?`<div class="callout">Edit the policy statements below. You’ll review the change before it is applied.${state.mode==='demo'?' Demo changes stay in this workspace.':''}</div><form id="quota-form"><label class="field"><span>Quota statements · one per line</span><textarea id="statements" class="policy-editor" required>${esc((policy.statements||[]).join('\n'))}</textarea><small>Statement order matters. Keep unrelated rules intact.</small></label><div id="quota-preview"></div><div id="quota-error"></div><button class="button" id="save-quota" ${!policy.etag?'disabled':''}>Review changes</button></form>`:`<div class="callout warning">This policy has ${fmt(statementCount)} statements. Editing is disabled because this UI supports updates of up to ${QUOTA_EDITOR_MAX_STATEMENTS} statements. Use OCI Console or automation for larger policies.</div><h3>Quota statements · view only</h3><pre class="pre">${esc((policy.statements||[]).join('\n'))}</pre>`}`;
    if(!editable)return;
    let reviewed=null;
    $('#statements').oninput=()=>{reviewed=null;$('#quota-preview').innerHTML='';$('#save-quota').textContent='Review changes';};
    $('#quota-form').onsubmit=async e=>{
      e.preventDefault();const statements=$('#statements').value.split('\n').map(s=>s.trim()).filter(Boolean);
      if(!statements.length)return;
      if(!reviewed){reviewed=statements;$('#quota-preview').innerHTML=`<h3>Before</h3><pre class="pre">${esc(policy.statements.join('\n'))}</pre><h3>After</h3><pre class="pre">${esc(statements.join('\n'))}</pre><p>Apply to ${esc(state.profile)} · ${esc(policy.name)}</p>`;$('#save-quota').textContent=state.mode==='demo'?'Apply demo change':'Apply quota change';return;}
      $('#save-quota').disabled=true;
      try{policy=await api(`quota?key=${encodeURIComponent(id)}`,{method:'PUT',body:JSON.stringify({statements:reviewed,etag:policy.etag})});if(epoch!==drawerEpoch)return;toast('Quota policy saved. Recheck resource availability for its effective value.');closeDrawer();loadList();}
      catch(err){if(epoch!==drawerEpoch)return;$('#quota-error').innerHTML=errorMarkup(err);$('#save-quota').disabled=false;}
    };
  }catch(e){if(epoch===drawerEpoch)$('#drawer-body').innerHTML='<h2 id="drawer-title">Could not load policy</h2>'+errorMarkup(e);}
}
$('#connect').onclick=connect;
$('#refresh').onclick=()=>view==='explorer'?refreshScan():loadList();
$('#configure-services').onclick=configureServices;
$('#cancel-scan').onclick=async()=>{pollEpoch++;clearTimeout(timer);try{await api('scan/cancel',{method:'POST'});await poll();}catch(e){notice(e.message);}};
$('#start-demo').onclick=()=>{$('#profile').value='__demo__';connect();};
$('#choose-profile').onclick=()=>{$('#profile').focus();toast('Select an OCI profile above, then Connect. Profiles come from your local OCI config.');};
$('#close-drawer').onclick=closeDrawer;
$('#drawer').addEventListener('cancel',()=>drawerEpoch++);
$('#search').oninput=()=>{page=0;render();};
for(const id of ['region','service','eligibility']) $('#'+id).onchange=()=>{page=0;render();};
$('#request-region').onchange=()=>{page=0;render();};
document.querySelectorAll('.nav').forEach(n=>n.onclick=()=>setView(n.dataset.view));
$('#content').onclick=e=>{const b=e.target.closest('button');if(!b)return;if(b.dataset.detail)detail(b.dataset.detail);if(b.dataset.increase)increase(b.dataset.increase);if(b.dataset.request)showRequest(b.dataset.request);if(b.dataset.quota)showQuota(b.dataset.quota);};
document.addEventListener('keydown',e=>{if(e.key==='/'&&!['INPUT','TEXTAREA','SELECT'].includes(document.activeElement.tagName)&&!$('#drawer').open){e.preventDefault();$('#search').focus();}});
(async()=>{try{const data=await api('session');csrf=data.csrf;$('#profile').innerHTML='<option value="__demo__">Demo workspace</option>'+data.profiles.map(p=>`<option value="${esc(p)}">${esc(p)}</option>`).join('');if(data.profile_error)notice(data.profile_error); const existing=await api('state'); if(existing.context){context=existing.context;state=existing;$('#profile').value=state.mode==='demo'?'__demo__':state.profile;await poll();}else{$('#profile').value='__demo__';await connect();}}catch(e){notice(e.message);}})();

function preferenceKey(profile) {return `oci-limits.services.v1.${profile}`;}
function regionPreferenceKey(profile) {return `oci-limits.all-regions.v1.${profile}`;}
function loadRegionPreference(profile) {
  try{return JSON.parse(localStorage.getItem(regionPreferenceKey(profile))||'false')===true;}catch{return false;}
}
function loadServicePreference(profile) {
  try {const raw=localStorage.getItem(preferenceKey(profile)); if(raw===null)return undefined;
    const value=JSON.parse(raw);return value===null||Array.isArray(value)&&value.every(x=>typeof x==='string')?value:undefined;
  } catch {return undefined;}
}
async function replaceScan(selection, scanAllRegions=state.scan_all_regions??false) {
  if(scanChanging)throw new Error('A selection update is already in progress.');
  const epoch=++pollEpoch, current=context;
  clearTimeout(timer); scanChanging=true;
  // Invalidate old polls and remove every previously searchable row before the request.
  state={...state,rows:[],completed:[],selected_services:selection,scan_all_regions:scanAllRegions,status:'loading',scan_id:null};
  page=0;updateFilters();render();
  try {
    const result=await api('scan',{method:'POST',body:JSON.stringify({selected_services:selection,scan_all_regions:scanAllRegions})});
    if(epoch!==pollEpoch || current!==context)return false;
    state={...state,scan_id:result.scan_id,selected_services:result.selected_services,selected_regions:result.selected_regions,scan_all_regions:result.scan_all_regions};
    return true;
  } catch(e) {
    if(epoch===pollEpoch){state.status='error';notice(e.message);}
    throw e;
  } finally {scanChanging=false;render();}
}
async function refreshScan() {
  if(!context || ['connecting','discovering','disconnected','error'].includes(state.status)) return connect();
  try {if(await replaceScan(state.selected_services??null))await poll();}
  catch(e){notice(e.message);}
}
function configureServices() {
  if(!state.services?.length){notice('Connect a profile to discover its service catalog first.');return;}
  const all=state.services, selected=new Set(state.selected_services??all.map(s=>s.id));
  const epoch=openDrawer('LOADING PREFERENCES',`<h2 id="drawer-title">Services and regions to load</h2><p>Skip services you don’t use before their limit data is fetched. Your choices are remembered for <strong>${esc(state.profile)}</strong> in this browser.</p><label class="field"><span>Region coverage</span><label class="service-choice"><input id="scan-all-regions" type="checkbox" ${state.scan_all_regions?'checked':''}><span>Scan all subscribed regions<small>By default, scans only the tenancy home region. Enable this to load limits in other subscribed regions.</small></span></label></label><div class="service-presets"><button class="row-action" id="select-all-services">Select all</button><button class="row-action" id="select-no-services">Select none</button><button class="row-action" id="select-common-services">Common infrastructure</button></div><label class="field"><span>Find services</span><input id="service-search" type="search" placeholder="Search service name or group…"></label><div id="service-selection-count"></div><div id="service-groups"></div><div id="service-error"></div><div class="service-apply"><button class="button" id="apply-services">Load selected services</button><p>Groups are organizational shortcuts. Unselected services are skipped in every selected region. Existing requests and quota policies stay accessible.</p></div>`);
  function redraw(){
    const query=$('#service-search').value.toLowerCase().trim();
    const visible=all.filter(s=>`${s.id} ${s.name} ${s.group}`.toLowerCase().includes(query));
    const groups=[...new Set(visible.map(s=>s.group))].sort();
    $('#service-selection-count').textContent=`${selected.size} selected · ${all.length-selected.size} ignored`;
    $('#apply-services').textContent=`Load ${selected.size} services`;
    $('#service-groups').innerHTML=groups.map((group,index)=>{
      const items=visible.filter(s=>s.group===group), count=items.filter(s=>selected.has(s.id)).length;
      return `<section class="service-group"><label class="group-label"><input type="checkbox" data-group-index="${index}" ${count===items.length?'checked':''}><strong>${esc(group)}</strong><span>${count}/${items.length}</span></label>${items.map(s=>`<label class="service-choice"><input type="checkbox" data-service-id="${esc(s.id)}" ${selected.has(s.id)?'checked':''}><span>${esc(s.name)}<small>${esc(s.id)}</small></span></label>`).join('')}</section>`;
    }).join('') || '<p class="muted">No matching services.</p>';
    document.querySelectorAll('[data-group-index]').forEach(input=>{
      const items=visible.filter(s=>s.group===groups[Number(input.dataset.groupIndex)]), count=items.filter(s=>selected.has(s.id)).length;
      input.indeterminate=count>0 && count<items.length;
      input.onchange=()=>{items.forEach(s=>input.checked?selected.add(s.id):selected.delete(s.id));redraw();};
    });
    document.querySelectorAll('[data-service-id]').forEach(input=>input.onchange=()=>{input.checked?selected.add(input.dataset.serviceId):selected.delete(input.dataset.serviceId);redraw();});
  }
  $('#service-search').oninput=redraw;
  $('#select-all-services').onclick=()=>{all.forEach(s=>selected.add(s.id));redraw();};
  $('#select-no-services').onclick=()=>{selected.clear();redraw();};
  $('#select-common-services').onclick=()=>{selected.clear();all.filter(s=>s.common).forEach(s=>selected.add(s.id));redraw();};
  $('#apply-services').onclick=async()=>{
    const selection=selected.size===all.length?null:[...selected], scanAllRegions=$('#scan-all-regions').checked;$('#apply-services').disabled=true;
    try{const applied=await replaceScan(selection,scanAllRegions);if(!applied)return;if(epoch!==drawerEpoch){await poll();return;}
      try{const preferenceProfile=state.mode==='demo'?'__demo__':state.profile;localStorage.setItem(preferenceKey(preferenceProfile),JSON.stringify(state.selected_services));localStorage.setItem(regionPreferenceKey(preferenceProfile),JSON.stringify(state.scan_all_regions));}catch{toast('Selection applied; browser storage is unavailable so it cannot be remembered.');}
      closeDrawer();await poll();
    }catch(e){if(epoch===drawerEpoch){$('#service-error').innerHTML=errorMarkup(e);$('#apply-services').disabled=false;}}
  };
  redraw();
}
function logValue(value) {
  try{return JSON.stringify(JSON.parse(value),null,2);}catch{return String(value);}
}
function renderLogs() {
  const opened=new Set([...document.querySelectorAll('details[data-log-id][open]')].map(e=>e.dataset.logId));
  $('#log-entries').innerHTML=logEntries.length?logEntries.map(e=>{
    const fields=e.fields||{}, brief=[fields.method,fields.api||fields.operation,fields.http_status?`HTTP ${fields.http_status}`:'',fields.items!==undefined?`${fields.items} items`:''].filter(Boolean).join(' · ');
    return `<article class="log-entry log-${esc(e.level.toLowerCase())}"><div><span class="log-level">${esc(e.level)}</span><time>${esc(new Date(e.time).toLocaleTimeString())}</time><span class="log-id">#${e.id}</span></div><p>${esc(e.message)}</p>${brief?`<div class="log-brief">${esc(brief)}</div>`:''}${Object.keys(fields).length?`<details data-log-id="${e.id}" ${opened.has(String(e.id))?'open':''}><summary>Details · ${esc(fields.profile||fields.operation||'Application')}</summary><dl>${Object.entries(fields).map(([k,v])=>`<dt>${esc(k)}</dt><dd><pre>${esc(logValue(v))}</pre></dd>`).join('')}</dl></details>`:''}</article>`;
  }).join(''):'<div class="empty"><p>No log entries yet at the current level.</p></div>';
}
async function pollLogs(epoch) {
  try{const data=await api(`logs?after=${logCursor}${logGeneration===null?'':`&epoch=${logGeneration}`}`);
    if(epoch!==logsEpoch||!$('#logs-drawer').open)return;
    if(data.reset)logEntries=[];
    const byId=new Map([...logEntries,...data.entries].map(e=>[e.id,e]));
    logEntries=[...byId.values()].sort((a,b)=>b.id-a.id).slice(0,data.capacity);
    logCursor=data.cursor;logGeneration=data.epoch;$('#log-level').value=data.level;
    $('#log-status').textContent=`Live · ${logEntries.length} retained entries · up to ${data.capacity} · credentials and request bodies excluded`;
    if(data.reset || data.entries.length)renderLogs();
  }catch(e){if(epoch!==logsEpoch)return;$('#log-status').textContent=e.message;}
  if(epoch===logsEpoch && $('#logs-drawer').open)logsTimer=setTimeout(()=>pollLogs(epoch),1000);
}
function openLogs(){
  clearTimeout(logsTimer);logsEpoch++;logCursor=0;logGeneration=null;logEntries=[];renderLogs();
  if(!$('#logs-drawer').open)$('#logs-drawer').showModal();pollLogs(logsEpoch);
}
function closeLogs(){logsEpoch++;clearTimeout(logsTimer);$('#logs-drawer').close();}
$('#open-logs').onclick=openLogs;
$('#close-logs').onclick=closeLogs;
$('#logs-drawer').addEventListener('cancel',()=>{logsEpoch++;clearTimeout(logsTimer);});
document.addEventListener('click',e=>{if(e.target.closest('.show-logs'))openLogs();});
$('#clear-logs').onclick=async()=>{
  const epoch=++logsEpoch;clearTimeout(logsTimer);$('#clear-logs').disabled=true;
  try{const data=await api('logs',{method:'DELETE'});if(epoch!==logsEpoch)return;logEntries=[];logCursor=data.cursor;logGeneration=data.epoch;renderLogs();}
  catch(e){$('#log-status').textContent=e.message;}
  finally{$('#clear-logs').disabled=false;if(epoch===logsEpoch)pollLogs(epoch);}
};
$('#log-level').onchange=async()=>{
  try{await api('logs/settings',{method:'PUT',body:JSON.stringify({level:$('#log-level').value})});}
  catch(e){$('#log-status').textContent=e.message;}
};
