const assert=require('node:assert/strict');
require('../../review-previous-data.js');
require('../../model.js');
const event={id:'t:command',turn:'t',session:'s',time:'2026-12-01T00:00:00Z',type:'commandExecution',input:{command:'pytest -q'},output:'1 passed',exit_code:0,files:[],providedChecks:[]};
const dataset={project:'regression',sessions:[{id:'s'}],events:[event]};
const model=VerificationModel.build(dataset);
assert.equal(model.checks.length,1,'empty providedChecks must not suppress parsing');
assert.equal(VerificationModel.build({...dataset,events:[{...event,input:{command:'python -c "print(\'pytest\')"'}}]}).checks.length,0,'mentioning pytest is not running pytest');
const empty=ReviewData.build(model,{catalog:[],runs:{},claims:[]});
assert.equal(empty.runs.length,1,'empty pytest data must not suppress ordinary checks');
const raw={catalog:[['tests/test_x.py::test_a',1,{},null]],runs:{r:['t',event.time,[[0,'collector_observed','pass']],0,event.time,{passed:1},event.id]},claims:[]};
const rich=ReviewData.build(model,raw);
assert.equal(rich.runs.length,1,'same source event must not be counted twice');
const colonModel={...model,events:[{...event,id:'arbitrary:id',turn:'explicit:turn'}]};
const colon=ReviewData.build(colonModel,{...raw,runs:{r:['explicit:turn',event.time,[],19,event.time,{passed:19},'arbitrary:id']}});
assert.equal(colon.runs[0].items.length,0,'summary has no invented case identities');
assert.equal(colon.runs[0].missing,19);
console.log('Frontend evidence regressions passed');

require('../../map-depth-flow.js');
const stats=new Map([
  ['tests/test_a.py',{file:{side:'test',atlasGroup:'test-island'}}],
  ['a.py',{file:{side:'product',atlasGroup:'product-island'}}],
  ['b.py',{file:{side:'product',atlasGroup:'product-island'}}]
]);
const flowItem={file:'tests/test_a.py',targets:{'a.py':[1,'a'],'b.py':[2,'b']},level:1};
const executionFlow=MapDepthFlow.prepare([{item:flowItem}],stats);
assert.equal(executionFlow.routes[0].weight,1,'one execution is divided over its targets');
const sourceFlow=MapDepthFlow.prepare([{item:{...flowItem,unit:'source'}}],stats);
assert.equal(sourceFlow.routes[0].weight,2,'source mode counts distinct file relationships');
