// Pure state-machine regression: no browser or network is used.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const test = require('node:test');
const source = fs.readFileSync('src/oci_limits/static/app.js','utf8');
function setup() {
  const elements = new Map();
  const sandbox = {setTimeout:()=>1,clearTimeout:()=>{},console,
    document:{querySelector:s=>{if(!elements.has(s))elements.set(s,{value:'',classList:{}});return elements.get(s);}}};
  vm.createContext(sandbox);
  // Keep production function declarations and initial state, omit page bootstrap/listeners.
  const first = source.slice(0,source.indexOf("$('#connect').onclick"));
  const scan = source.slice(source.indexOf('async function replaceScan'),source.indexOf('function configureServices'));
  vm.runInContext(first+'\n'+scan+`\nrender=()=>{};updateFilters=()=>{};notice=()=>{};
    context='test';state={rows:[{service:'compute',name:'old'}],regions:[],completed:[],selected_services:null,status:'ready'};`,sandbox);
  return code=>vm.runInContext(code,sandbox);
}
test('old poll cannot restore previous rows or selection after replacement',async()=>{
  const run=setup();
  run(`let resolveOld, resolveScan; api=(path)=>new Promise(resolve=>{if(path==='state')resolveOld=resolve;else resolveScan=resolve;});
    const oldPoll=poll();const replacement=replaceScan(['vcn']);`);
  assert.equal(run('state.rows.length'),0);
  run(`resolveOld({context:'test',rows:[{service:'compute',name:'old'}],selected_services:null,status:'ready'});`);
  await run('oldPoll');
  assert.equal(run('state.rows.length'),0);
  assert.equal(run("state.selected_services.join(',')"),'vcn');
  run(`resolveScan({scan_id:'new',selected_services:['vcn'],selected_regions:['us-ashburn-1'],scan_all_regions:false});`);
  await run('replacement');
  assert.equal(run('state.scan_id'),'new');
  assert.equal(run('state.rows.length'),0);
});
test('refresh fetches the full saved selection and clears prior results',async()=>{
  const run=setup();
  run(`let submitted;state.selected_services=['vcn']; api=async(path,opts)=>{
    if(path==='scan'){submitted=JSON.parse(opts.body);return {scan_id:'new',selected_services:['vcn'],selected_regions:['us-ashburn-1'],scan_all_regions:false};}
    return {context:'test',scan_id:'new',rows:[{service:'vcn',name:'fresh'}],selected_services:['vcn'],status:'ready'};
  };`);
  await run('refreshScan()');
  assert.equal(run("submitted.selected_services.join(',')"),'vcn');
  assert.equal(run('submitted.scan_all_regions'),false);
  assert.equal(run('state.rows[0].name'),'fresh');
  assert.equal(run('state.rows.length'),1);
});
test('request region picker includes subscribed and request-specific regions',()=>{
  const run=setup();
  run(`state={regions:['us-ashburn-1','us-phoenix-1']};tickets=[{request_region:'me-riyadh-1',resources:[]}];
    $('#request-region').value='me-riyadh-1';updateRequestRegions();`);
  const options=run("$('#request-region').innerHTML");
  assert.match(options,/All regions/);
  assert.match(options,/us-ashburn-1/);
  assert.match(options,/us-phoenix-1/);
  assert.match(options,/me-riyadh-1/);
  assert.match(options,/me-riyadh-1[^>]*selected/);
});

test('late support listing cannot replace another view or workspace',async()=>{
  const run=setup();
  run(`let resolveSupport; view='support';state.mode='demo';supportCatalog={};supportTickets=[];
    api=()=>new Promise(resolve=>{resolveSupport=resolve;});
    document.querySelectorAll=()=>[];closeDrawer=()=>{};
    const pendingSupport=loadList();setView('explorer');
    resolveSupport({items:[{id:'stale'}],catalog:{Compute:['stale']}});`);
  await run('pendingSupport');
  assert.equal(run('supportTickets.length'),0);
  assert.equal(run('Object.keys(supportCatalog).length'),0);
  run(`view='support';const pendingWorkspace=loadList();listEpoch++;supportTickets=[];
    resolveSupport({items:[{id:'old-workspace'}],catalog:{}});`);
  await run('pendingWorkspace');
  assert.equal(run('supportTickets.length'),0);
});

test('late support details cannot reopen a closed drawer',async()=>{
  const run=setup();
  run(`let resolveTicket;openDrawer=()=>++drawerEpoch;
    api=()=>new Promise(resolve=>{resolveTicket=resolve;});
    $('#drawer-body').innerHTML='New workspace';
    const pendingTicket=showSupportTicket('synthetic');drawerEpoch++;
    resolveTicket({title:'Stale ticket'});`);
  await run('pendingTicket');
  assert.equal(run("$('#drawer-body').innerHTML"),'New workspace');
});

test('support cards escape untrusted text and apply status and search filters',()=>{
  const run=setup();
  run(`state.mode='demo';listLoading=false;listPending=false;
    $('#support-status').value='';$('#search').value='';
    supportTickets=[{id:'demo-tech-1',number:'DEMO-1',title:'<img src=x onerror=alert(1)>',
      description:'Synthetic incident',service:'Compute',severity:'HIGH',status:'ACTIVE',region:'us-ashburn-1',writable:true}];
    renderSupportList();`);
  assert.match(run("$('#content').innerHTML"),/&lt;img/);
  assert.doesNotMatch(run("$('#content').innerHTML"),/<img/);
  run(`$('#support-status').value='CLOSED';renderSupportList();`);
  assert.match(run("$('#content').innerHTML"),/No matching demo tickets/);
  run(`$('#support-status').value='';$('#search').value='Database';renderSupportList();`);
  assert.match(run("$('#content').innerHTML"),/No matching demo tickets/);
});

test('live support loads tickets without the synthetic catalog',async()=>{
  const run=setup();
  run(`view='support';state.mode='live';state.profile='selected-profile';
    let requested;api=async path=>{requested=path;return {items:[{id:'synthetic-live'}],catalog:{}};};`);
  await run('loadList()');
  assert.equal(run('requested'),'support/tickets');
  assert.equal(run('supportTickets[0].id'),'synthetic-live');
  assert.equal(run('Object.keys(supportCatalog).length'),0);
});

test('support timestamps handle OCI epoch seconds, milliseconds, and missing values',()=>{
  const run=setup();
  assert.equal(run('supportTime(1793280000)'),run('supportTime(1793280000000)'));
  assert.equal(run('supportTime(null)'),'Unknown');
  assert.equal(run("supportTime('not-a-date')"),'Unknown');
});

test('support details render the escaped read-only reason and sanitized comment HTML',async()=>{
  const run=setup();
  run(`state.mode='live';state.profile='synthetic';openDrawer=()=>++drawerEpoch;
    api=async()=>({status:'ACTIVE',title:'Test',number:'TEST-1',service:'Compute',
      category:'Connectivity',severity:'HIGH',region:'us-phoenix-1',updated:null,
      description:'Test description',writable:false,
      readonly_reason:'Oracle says <no permission>',
      comments:[{author:'Support',time:null,text:'<p>Formatted</p>',html:'<p><strong>Formatted</strong></p>'}]});`);
  await run("showSupportTicket('synthetic')");
  const markup=run("$('#drawer-body').innerHTML");
  assert.match(markup,/Oracle says &lt;no permission&gt;/);
  assert.doesNotMatch(markup,/\$\{esc/);
  assert.match(markup,/<p><strong>Formatted<\/strong><\/p>/);
  assert.doesNotMatch(markup,/&lt;p&gt;Formatted/);
  assert.match(markup,/Compute/);
  assert.match(markup,/Connectivity/);
  assert.match(markup,/us-phoenix-1/);
});

test('support details show a readable fallback without a read-only reason',async()=>{
  const run=setup();
  run(`state.mode='live';openDrawer=()=>++drawerEpoch;
    api=async()=>({status:'ACTIVE',title:'Test',comments:[],writable:false});`);
  await run("showSupportTicket('synthetic')");
  const markup=run("$('#drawer-body').innerHTML");
  assert.match(markup,/This ticket is read-only\. Oracle has not confirmed write permission/);
  assert.doesNotMatch(markup,/\$\{/);
});

test('support details explain metadata omitted by OCI and allow a writable ticket comment',async()=>{
  const run=setup();
  run(`state.mode='live';openDrawer=()=>++drawerEpoch;
    api=async()=>({status:'ACTIVE',title:'Test',comments:[],writable:true,
      service:'Unknown',category:'Unknown',region:'Unknown'});`);
  await run("showSupportTicket('synthetic')");
  const markup=run("$('#drawer-body').innerHTML");
  assert.equal((markup.match(/Not returned by OCI/g)||[]).length,3);
  assert.match(markup,/id="support-comment-form"/);
  assert.doesNotMatch(markup,/This ticket is read-only/);
});
