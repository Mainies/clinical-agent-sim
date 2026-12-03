const assert = require('node:assert/strict');
const {test} = require('node:test');
const f = require('../clinical_sim/static/app.js');

test('zero, false, comparator and units are preserved', () => {
  assert.equal(f.value({valueQuantity:{value:0,unit:'mg/L',comparator:'<'}}), '<0 mg/L');
  assert.equal(f.value({valueBoolean:false}), 'false');
});
test('root result and components are both visible', () => {
  const text=f.value({valueString:'Detected',component:[{code:{text:'Resistance'},valueString:'Present'}]});
  assert.match(text,/Detected/); assert.match(text,/Resistance: Present/);
});
test('range values are not described as missing', () => {
  assert.match(f.value({valueRange:{low:{value:2,unit:'mg/L'},high:{value:4,unit:'mg/L'}}}),/2 mg\/L.*4 mg\/L/);
});
test('unsupported populated values are explicitly identified', () => {
  assert.match(f.value({valueSampledData:{data:'1 2 3'}}),/recorded.*valueSampledData/i);
});
test('structured prescription dose route schedule and PRN survive display', () => {
  const text=f.recordLines({resourceType:'MedicationRequest',status:'active',intent:'order',dosageInstruction:[{
    doseAndRate:[{doseQuantity:{value:500,unit:'mg'}}],route:{text:'Oral'},
    timing:{repeat:{frequency:2,period:1,periodUnit:'d'}},asNeededBoolean:false
  }]}).join('\n');
  for(const term of ['500 mg','Oral','2','1 d','As needed: no','order']) assert.ok(text.includes(term),term);
});
test('administration status and actual dose rate and interval are visible', () => {
  const text=f.recordLines({resourceType:'MedicationAdministration',status:'not-done',statusReason:[{text:'Patient declined'}],
    effectivePeriod:{start:'2020-01-01T01:00:00Z',end:'2020-01-01T02:00:00Z'},
    dosage:{dose:{value:0,unit:'mg'},route:{text:'Intravenous'},rateQuantity:{value:10,unit:'mL/h'}}}).join('\n');
  for(const term of ['not-done','Patient declined','0 mg','10 mL/h','Intravenous','02:00:00']) assert.ok(text.includes(term),term);
});
test('allergy verification criticality manifestations and severity are shown', () => {
  const text=f.recordLines({resourceType:'AllergyIntolerance',verificationStatus:{text:'Confirmed'},criticality:'high',
    reaction:[{manifestation:[{text:'Anaphylaxis'}],severity:'severe'}]}).join('\n');
  for(const term of ['Confirmed','high','Anaphylaxis','severe']) assert.ok(text.includes(term),term);
});
test('corrected preliminary and entered-in-error results retain status', () => {
  for(const status of ['corrected','preliminary','entered-in-error']) assert.ok(f.resultStatus({status}).includes(status));
});
test('report conclusion is retained alongside an attachment', () => {
  const text=f.reportText({status:'amended',conclusion:'Updated conclusion'},'Original attachment');
  for(const term of ['amended','Updated conclusion','Original attachment']) assert.ok(text.includes(term),term);
});
test('new resource citations resolve while wrong historical versions do not', () => {
  const condition={resourceType:'Condition',id:'c',meta:{versionId:'2'}};
  assert.equal(f.citationTarget('Condition/c',[condition]),condition);
  assert.equal(f.citationTarget('Condition/c/_history/2',[condition]),condition);
  assert.equal(f.citationTarget('Condition/c/_history/1',[condition]),undefined);
  const observation={resourceType:'Observation',id:'o',meta:{versionId:'2'}};
  assert.equal(f.citationTarget('Observation/o/_history/1',[observation]),undefined);
});

test('relative admission times preserve zero, negative ED time, and separate documentation time', () => {
  const prefix='https://clinical-agent-sim.invalid/fhir/StructureDefinition/';
  const result=f.relativeTime({extension:[{url:prefix+'observed-hour',valueDecimal:-2},{url:prefix+'available-hour',valueDecimal:0}]});
  assert.match(result,/Observed: admission -2 h/); assert.match(result,/Recorded: admission \+0 h/);
  assert.equal(f.relativeTime({}),'');
});

function demographicsFixture(row) {
  const prefix='https://clinical-agent-sim.invalid/fhir/StructureDefinition/';
  return [{resourceType:'Patient',id:'patient',gender:'female'},
    {resourceType:'DocumentReference',id:'demographics',description:'Demographics',extension:[
      {url:prefix+'source-pointer',valueString:'/strict_24h_evidence/case'},
      {url:prefix+'source-row',valueString:JSON.stringify(row)}]}];
}
test('patient details preserve approximate admission age without inventing birth date or MRN', () => {
  const details=f.patientDetails(demographicsFixture({approximate_age:0,age_top_coded:false,admission_type:'URGENT'}));
  assert.deepEqual(details.rows,[['Gender','Female'],['Age at admission','0 years (approximate)'],['Date of birth','Not recorded']]);
  assert.deepEqual(details.identifiers,[]);
  assert.ok(!JSON.stringify(details.rows).includes('URGENT'));
});
test('top-coded age is never presented as a measured age', () => {
  const details=f.patientDetails(demographicsFixture({approximate_age:91,age_top_coded:true}));
  assert.match(details.banner,/Masked/);
  assert.ok(!details.banner.includes('91'));
  assert.ok(!JSON.stringify(details.rows).includes('91'));
});
test('patient demographics use structured source fields without a generated document', () => {
  const legacy=demographicsFixture({approximate_age:40,age_top_coded:false});
  const patient={...legacy[0],extension:legacy[1].extension};
  assert.equal(f.patientDetails([patient]).banner,'Female · 40 years (approximate)');
  assert.equal(f.patientDetails([patient]).demographic,undefined);
});

test('malformed or unrelated source extensions cannot supply a patient age', () => {
  const resources=demographicsFixture({approximate_age:40});
  resources[1].extension[0].valueString='/some-other-row';
  assert.equal(f.patientDetails(resources).banner,'Female');
  resources[1].extension[0].valueString='/strict_24h_evidence/case';
  resources[1].extension[1].valueString='{';
  assert.equal(f.patientDetails(resources).banner,'Female');
});
test('native FHIR patient and existing narrative demographics retain available information', () => {
  const patient={resourceType:'Patient',id:'p',gender:'male',birthDate:'1980-01-01',identifier:[{type:{text:'MRN'},value:'SYNTHETIC'}],telecom:[{system:'phone',value:'555-0100'}]};
  const details=f.patientDetails([patient]);
  assert.deepEqual(details.identifiers,[['MRN','SYNTHETIC']]);
  assert.deepEqual(details.contact,[['Phone','555-0100']]);
  assert.ok(!details.rows.some(([label])=>label.includes('age')));
  const narrative=f.patientDetails([{resourceType:'DocumentReference',id:'d',description:'Demographics'}],[{resource:'DocumentReference/d',text:'Demographics:\nAge: 4 months\nSex: Female\nOccupation: Example'}]);
  assert.ok(narrative.rows.some(([label,value])=>label==='Reported age' && value==='4 months'));
  assert.ok(narrative.rows.some(([label,value])=>label==='Occupation' && value==='Example'));
});
test('admission timing comes from the record and does not imply current admission status', () => {
  const rows=f.admissionDetails({resourceType:'Encounter',status:'unknown',type:[{text:'URGENT'}],extension:[{url:'https://clinical-agent-sim.invalid/fhir/StructureDefinition/cutoff-hour',valueDecimal:12}]});
  assert.ok(rows.some(([label,value])=>label==='Chart available through' && value==='12 hours after admission'));
  assert.ok(!rows.some(([label])=>label==='Visit status'));
  assert.ok(rows.some(([label,value])=>label==='Admitted' && value==='Date not recorded'));
});

test('NEJM source demographics do not assume age units or clinical document provenance', () => {
  const prefix='https://clinical-agent-sim.invalid/fhir/StructureDefinition/';
  const patient={resourceType:'Patient',id:'p',extension:[
    {url:prefix+'source-pointer',valueString:'/demographics'},
    {url:prefix+'source-row',valueString:JSON.stringify({age:42,sex:'F',occupation:'Source occupation'})}]};
  const info=f.patientDetails([patient]);
  assert.ok(info.rows.some(([key,value]) => key==='Sex' && value==='F'));
  assert.ok(info.rows.some(([key,value]) => key==='Reported age' && value==='42 (unit not supplied)'));
  assert.ok(info.rows.some(([key,value]) => key==='Occupation' && value==='Source occupation'));
  assert.ok(!info.banner.includes('years'));
});


test('verbatim text laboratory values keep their supplied units visible', () => {
  assert.equal(f.value({valueString:'<5',extension:[{url:'https://clinical-agent-sim.invalid/fhir/StructureDefinition/source-unit',valueString:'mg/L'}]}),'<5 mg/L');
});


test('clinical sections depend on FHIR categories, not dataset-specific codes', () => {
  const r={resourceType:'Observation',category:[{coding:[{system:'http://terminology.hl7.org/CodeSystem/observation-category',code:'survey'}]}]};
  assert.ok(f.isClinicalFinding(r));
  r.category[0].coding[0].code='vital-signs';
  assert.ok(!f.isClinicalFinding(r));
  r.category[0].coding[0].code='laboratory';
  assert.ok(!f.isClinicalFinding(r));
  assert.ok(!f.isClinicalFinding({resourceType:'DocumentReference'}));
});
