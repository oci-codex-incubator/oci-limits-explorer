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
