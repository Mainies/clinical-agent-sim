const test = require('node:test');
const assert = require('node:assert/strict');
const history = require('../clinical_sim/static/series.js');

test('component selection retains the full code system and the explicit UTC interval', () => {
  const component = {code:{coding:['http://codes','https://codes'].map(system => ({
    system, code:'temp', display:'Body temperature'
  }))}};
  const records = [{resourceType:'Observation', component:[component,component]}];
  const options = history.choices(records);
  assert.equal(options.length, 2);
  assert.notEqual(options[0].text,options[1].text);
  const query = history.queryFor(options[0], {
    start:'2026-12-15T01:11',end:'2026-12-15T03:27:41',status:'final',order:'asc'
  },10);
  assert.deepEqual(query,{system:options[0].system,code:'temp',order:'asc',status:'final',
    limit:10,offset:10,start:'2026-12-15T01:11:00Z',end:'2026-12-15T03:27:41Z'});
});

test('separate component result, timing and source codes without losing uncertainty', () => {
  const row = {ref:'Observation/x',version:'2',title:'Panel',fields:[
    {label:'Observation offset',value:'3 h from admission'},
    {label:'Observation.component[0]',value:'Creatinine'},
    {label:'Observation.component[0].code',value:'urn:local|CR'},
    {label:'Observation.component[0] result',value:'<10 µmol/L'}]};
  const findings = history.findings(row);
  assert.deepEqual(findings.values,['Creatinine · <10 µmol/L']);
  assert.deepEqual(findings.timing,['Observation offset · 3 h from admission']);
  assert.deepEqual(findings.codes,['Creatinine · urn:local|CR']);
  const source = {resourceType:'Observation',id:'x',meta:{versionId:'2'}};
  assert.ok(history.sameVersion(row,source));
  assert.ok(!history.sameVersion(row,{...source,meta:{versionId:'1'}}));
  assert.ok(!history.sameVersion(row,undefined));
  const warnings = history.notices({query:{end:'2026-12-15T01:11:00Z'},time_uncertain_count:2,
    status_uncertain_count:1,tie_after:true});
  assert.equal(warnings.length,3);
  assert.match(warnings[0],/excluded/);
});
