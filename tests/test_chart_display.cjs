const assert = require('node:assert/strict');
const {test} = require('node:test');
const f = require('../clinical_sim/static/app.js');

test('medication definition drives shared and global labels only for matching versions', () => {
  const med = {resourceType:'Medication', id:'m', code:{text:'StudyAlpha'}, meta:{versionId:'7'}};
  const dose = {resourceType:'MedicationAdministration', id:'d', medicationReference:{reference:'Medication/m'},
    status:'completed', meta:{versionId:'2'}};
  const row = {ref:f.resourceRef(dose), title:'StudyAlpha', version:'2', fields:[],
    medication_source:{ref:f.resourceRef(med), version:'7'}};
  const chart = {resources:[med,dose], operations:{medication_events:[row]}};
  const index = f.chartIndex(chart);
  const events = f.viewEntries(index,'medication_events');
  assert.deepEqual(f.filterRows(events,'medication_events','StudyAlpha').map(e=>e.ref), [row.ref]);
  assert.ok(f.searchChart(index,'StudyAlpha').some(e=>e.ref===row.ref));
  row.medication_source.version = '6';
  row.title = 'Stale name';
  const stale = f.chartIndex(chart);
  assert.equal(f.viewEntries(stale,'medication_events').length,0);
  assert.equal(f.searchChart(stale,'Stale name').length,0);
  assert.deepEqual(f.searchChart(stale,'StudyAlpha').map(e=>e.ref), ['Medication/m']);
});

test('order search and source details retain disagreement without adopting a newer target', () => {
  const med = {resourceType:'Medication', id:'m', code:{text:'StudyAlpha'}, meta:{versionId:'2'}};
  const order = {resourceType:'MedicationRequest', id:'o', meta:{versionId:'1'},
    medicationReference:{reference:'Medication/m',display:'Alternate'}};
  const row = {ref:f.resourceRef(order), title:'StudyAlpha', version:'1',
    fields:[{label:'Differing reference display',value:'Alternate'}],
    medication_source:{ref:f.resourceRef(med), version:'2'}};
  const chart = {resources:[med,order], operations:{medication_review:[row]}};
  const index = f.chartIndex(chart);
  const hits = f.searchChart(index,'Alternate');
  assert.deepEqual(hits.map(e=>e.ref), [row.ref]);
  assert.match(hits[0].detail,/Differing reference display: Alternate/);
  assert.deepEqual(f.filterRows(f.viewEntries(index,'medication_review'),'medication_review','Alternate')
    .map(e=>e.ref), [row.ref]);
  med.meta.versionId = '3';
  med.code.text = 'New Alpha';
  const stale = f.chartIndex(chart);
  assert.deepEqual(f.searchChart(stale,'New Alpha').map(e=>e.ref), ['Medication/m']);
  assert.equal(f.searchChart(stale,'StudyAlpha').length,0);
  assert.equal(f.viewEntries(stale,'medication_review').length,0);
});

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

test('local Markdown renders tables and emphasis while keeping links and markup inert', () => {
  const md = require('../clinical_sim/static/markdown-it.min.js')({html:false,linkify:false,breaks:true})
    .disable(['link','image','autolink','reference']);
  const rendered = md.render('| Evidence | Result |\n|---|---|\n| **Order** | [MedicationRequest/example] |\n\n<script>alert(1)</script> ![x](https://example.org/pic) [link](https://example.org)');
  assert.match(rendered, /<table>/);
  assert.match(rendered, /<strong>Order<\/strong>/);
  assert.match(rendered, /\[MedicationRequest\/example\]/);
  assert.doesNotMatch(rendered, /<(script|img|a)\b/);
});

test('chart search follows the published section map and opens exact source references', () => {
  const chart = {
    resources: [
      {resourceType:'Observation', id:'a', code:{text:'Serum sodium'}, valueQuantity:{value:135,unit:'mmol/L'},
        extension:[{url:'private-metadata',valueString:'unsearchable'}]},
      {resourceType:'DocumentReference', id:'b', description:'Consult'},
      {resourceType:'Medication', id:'c', code:{text:'Fixture medicine'}},
      {resourceType:'MedicationAdministration', id:'d', medicationReference:{reference:'Medication/c'},
        status:'not-done', note:[{text:'Dose declined'}]}
    ],
    sections:{'Observation/a':'findings'},
    decoded_attachments:[{resource:'DocumentReference/b',text:'A very long note. '.repeat(20)+'Repeat\n  sodium tomorrow.'}]
  };
  const index = f.chartIndex(chart);
  assert.equal(index[0].section, 'findings');
  assert.deepEqual(f.searchChart(index,'sodium').map(h=>h.ref), ['Observation/a','DocumentReference/b']);
  assert.match(f.searchChart(index,' REPEAT sodium ')[0].snippet,/….*Repeat sodium tomorrow/);
  assert.equal(f.searchChart(index,'135 mmol/L')[0].ref, 'Observation/a');
  assert.equal(f.searchChart(index,'unsearchable').length, 0);
  assert.equal(f.searchChart(index,'dose declined')[0].label, 'Fixture medicine');
  assert.match(f.searchChart(index,'dose declined')[0].detail,/not-done/);
  assert.equal(f.searchChart(f.chartIndex({resources:[]}), 'sodium').length, 0);
});

test('observation order uses comparable event clocks and preserves source order for ties', () => {
  const prefix='https://clinical-agent-sim.invalid/fhir/StructureDefinition/';
  const hour = (value, name='observed-hour') => ({encounter:{reference:'Encounter/a'},extension:[{url:prefix+name,valueDecimal:value}]});
  const early = hour(-1), late = hour(0), tie = hour(0), documented = hour(5,'available-hour');
  const records = [early,documented,late,tie];
  assert.deepEqual(f.observationOrder(records),[late,tie,early,documented]);
  assert.equal(records[0],early);
  assert.equal(f.observationOrder([early,{...late,encounter:{reference:'Encounter/b'}}]),null);
  assert.equal(f.observationOrder([{...early,encounter:undefined}]),null);
  const first={effectiveDateTime:'2026-01-03T11:00:00+11:00'}, second={effectiveInstant:'2026-01-03T01:00:00Z'};
  assert.deepEqual(f.observationOrder([first,second]),[second,first]);
  assert.equal(f.observationOrder([first,early]),null);
  assert.equal(f.observationOrder([documented,{issued:'2026-01-04T00:00:00Z'}]),null);
});

test('display keeps one-sided ranges, comparisons and recorded flags explicit', () => {
  const r={referenceRange:[{high:{value:5,comparator:'<',unit:'mg/L'}}],note:[{text:'Source flag: H'}]};
  assert.equal(f.referenceDetails(r),'Upper <5 mg/L\nSource flag: H');
});

test('patient filtering is confined to displayed labels and citation provenance stays qualified', () => {
  const patients=[{id:'internal',label:'Patient 080'},{id:'b',label:'Patient 081'}];
  assert.deepEqual(f.patientMatches(patients,'080'),[patients[0]]);
  assert.deepEqual(f.patientMatches(patients,'PATIENT'),patients);
  assert.deepEqual(f.patientMatches(patients,'internal'),[]);
  assert.equal(f.citationLabel('chart_only'),'Chart only');
  assert.equal(f.citationLabel('carried'),'From earlier chart evidence');
  assert.equal(f.citationLabel('wrong_version'),'Different chart version');
  assert.equal(f.citationLabel(undefined),'Evidence access unknown');
});

test('shared rows enrich search without creating duplicate sources or crossing versions', () => {
  const resources = [
    {resourceType:'Encounter',id:'visit',meta:{versionId:'2'}},
    {resourceType:'Observation',id:'triage',meta:{versionId:'3'},valueString:'Original text'},
  ];
  const presentation = [
    {ref:'Encounter/visit',version:'2',title:'Encounter reason',fields:[{label:'Reason',value:'Synthetic complaint'}]},
    {ref:'Observation/triage',version:'2',title:'Stale title',fields:[]},
    {ref:'Observation/missing',title:'Missing title',fields:[]},
  ];
  const index = f.chartIndex({resources,views:{presentation}});
  assert.deepEqual(f.viewEntries(index,'presentation').map(e => e.ref), ['Encounter/visit']);
  assert.deepEqual(f.searchChart(index,'synthetic complaint').map(e => e.ref), ['Encounter/visit']);
  assert.equal(f.searchChart(index,'title').length,0);
  assert.equal(f.searchChart(index,'original text')[0].ref,'Observation/triage');
});

test('documentation preserves directory order and opens the corresponding original text', () => {
  const resources = [
    {resourceType:'DocumentReference',id:'note'},
    {resourceType:'DiagnosticReport',id:'report',conclusion:'Original conclusion'},
    {resourceType:'DocumentReference',id:'other'},
  ];
  const documentation = [
    {ref:'DiagnosticReport/report',title:'Report',fields:[]},
    {ref:'DocumentReference/note',title:'History',fields:[]},
  ];
  const index = f.chartIndex({resources,views:{documentation},
    decoded_attachments:[{resource:'DocumentReference/note',text:'Original narrative'}]});
  assert.deepEqual(f.documents(index).map(e => e.ref),
    ['DiagnosticReport/report','DocumentReference/note','DocumentReference/other']);
  assert.match(f.documents(index)[0].detail,/Original conclusion/);
  assert.match(f.documents(index)[1].detail,/Original narrative/);
});

test('administration preserves explicit action, unknown status and separate event and documentation clocks', () => {
  const resources = ['MedicationRequest','MedicationStatement','MedicationAdministration'].map(resourceType =>
    ({resourceType,id:'same',medicationCodeableConcept:{text:'Fixture medication'}}));
  const medication_administration = [{ref:'MedicationAdministration/same',title:'Fixture medication',status:'unknown',
    fields:[{label:'Event',value:'Not given'},{label:'Event offset',value:'0 h from admission'},
      {label:'Documentation offset',value:'3 h from admission'}]}];
  const index = f.chartIndex({resources,views:{medication_administration}});
  const groups = f.medicationGroups(index);
  assert.deepEqual(groups.map(g => g.entries.map(e => e.ref)), [
    ['MedicationAdministration/same'], ['MedicationRequest/same'], ['MedicationStatement/same'], []
  ]);
  const hits = f.searchChart(index,'not given');
  assert.equal(hits.length,1);
  assert.match(hits[0].detail,/Status: unknown\nEvent: Not given\nEvent offset: 0 h from admission\nDocumentation offset: 3 h from admission/);
  assert.deepEqual(f.medicationGroups([]).flatMap(g => g.entries),[]);
});

test('assistant activity distinguishes directory access, partial pages and empty results', () => {
  const event = {name:'clinical_view',arguments:{view:'documentation'},
    result:{view:{rows:[{}],total:4,next_offset:1}}};
  assert.deepEqual(f.viewActivity(event),{label:'Document directory',detail:'1 of 4 rows · more available'});
  event.result.view = {rows:[],total:0,next_offset:null};
  assert.equal(f.viewActivity(event).detail,'0 of 0 rows');
  assert.equal(f.viewActivity({name:'fhir_read'}),null);
  assert.equal(f.citationLabel('directory_only'),'Document listing only, content not retrieved');
  assert.equal(f.citationLabel('view_only'),'Chart excerpt, open original');
});

test('recent documents preserve supplied chronology and fallback sources, with directory-only filtering', () => {
  const resources = ['early','late','undated'].map(id => ({resourceType:'DocumentReference',id,meta:{versionId:'2'}}));
  const recent_documents = [
    {ref:'DocumentReference/late',title:'Ward review',fields:[{label:'Author',value:'Night registrar'}],version:'2'},
    {ref:'DocumentReference/early',title:'Admission',fields:[],version:'2'},
    {ref:'DocumentReference/undated',title:'Stale label',fields:[],version:'1'}
  ];
  const index = f.chartIndex({resources,operations:{recent_documents},
    decoded_attachments:[{resource:'DocumentReference/late',text:'Body-only phrase'}]});
  const docs = f.documents(index);
  assert.deepEqual(docs.map(e => e.r.id),['late','early','undated']);
  assert.equal(f.filterRows(docs,'recent_documents',' REGISTRAR ')[0].r.id,'late');
  assert.equal(f.filterRows(docs,'recent_documents','Stale label').length,0);
  assert.equal(f.filterRows(docs,'recent_documents','Body-only phrase').length,0);
  assert.equal(f.searchChart(index,'Body-only phrase')[0].r.id,'late');
});

test('review filters keep distinct order routes and never present linked counts as original source fields', () => {
  const resources = ['iv','oral'].map(id => ({resourceType:'MedicationRequest',id,medicationCodeableConcept:{text:'Example'}}));
  const medication_review = resources.map(r => ({ref:'MedicationRequest/'+r.id,title:'Example',fields:[
    {label:'Route',value:r.id},{label:'Linked events',value:r.id === 'oral' ? 'No linked administration' : '1 completed'}]}));
  const index = f.chartIndex({resources,operations:{medication_review}});
  const rows = f.viewEntries(index,'medication_review');
  assert.deepEqual(f.filterRows(rows,'medication_review','no linked').map(e => e.r.id),['oral']);
  assert.equal(f.filterRows(rows,'medication_review','example').length,2);
  assert.doesNotMatch(rows[1].detail,/No linked administration/);
});

test('lab trends keep source order from the operation and report partial retrieval in activity', () => {
  const resources = ['old','new'].map(id => ({resourceType:'Observation',id}));
  const lab_trends = ['new','old'].map(id => ({ref:'Observation/'+id,title:'Test',fields:[{label:'Result',value:'<5 mg/L'}]}));
  const index = f.chartIndex({resources,operations:{lab_trends}});
  const rows = f.filterRows(f.viewEntries(index,'lab_trends'),'lab_trends','<5 mg/L');
  assert.deepEqual(rows.map(e => e.r.id),['new','old']);
  assert.deepEqual(f.viewActivity({name:'chart_review',arguments:{view:'lab_trends'},
    result:{view:{rows:[{}],total:2,next_offset:1}}}),{label:'Laboratory trends',detail:'1 of 2 rows · more available'});
});

test('qualified and multiple ranges stay in the source and explicit flags remain visible', () => {
  const bound = {high:{value:25,unit:'mg/L'}};
  for (const referenceRange of [[bound,bound],[{...bound,age:{low:{value:18}}}]]) {
    const text = f.referenceDetails({referenceRange,interpretation:[{text:'High'}]});
    assert.match(text,/source FHIR record/);
    assert.match(text,/High/);
    assert.doesNotMatch(text,/25 mg/);
  }
});

test('review filtering matches either spelling of the micro sign', () => {
  const entries = [{shared:{lab_trends:{title:'Test',fields:[{label:'Result',value:'1 µmol/L'}]}}}];
  assert.deepEqual(f.filterRows(entries,'lab_trends','μmol/l'),entries);
});

test('visible result context stays bound to its resource version and preserves qualified text', () => {
  const r = {resourceType:'Observation',id:'x',meta:{versionId:'2'},valueString:'<5'};
  const context = {version:'2',units:['mg/L'],stored_clock:'2026-01-02T08:00:00+00:00',clock_basis:'deidentified-wall-clock'};
  const chart = {resources:[r],record_context:{'Observation/x':context}};
  const [entry] = f.chartIndex(chart);
  assert.equal(f.value(r,entry.context),'<5 mg/L');
  assert.match(entry.detail,/Stored \(documentation proxy\): 2026-01-02T08:00:00\+00:00/);
  assert.match(entry.detail,/Offset is synthetic/);
  assert.match(f.value(r,{units:['mg/L','g/L']}),/conflicting source units/);
  context.version = '1';
  assert.doesNotMatch(f.chartIndex(chart)[0].detail,/mg\/L|Stored/);
  const order = {resourceType:'MedicationRequest',id:'stop',doNotPerform:true,status:'active'};
  assert.match(f.chartIndex({resources:[order]})[0].detail,/Do not perform this order/);
  assert.doesNotMatch(f.recordLines({...order,doNotPerform:false}).join(' '),/Do not perform this order/);
});

test('target encounter owns the cutoff and prior presentation never fills a gap', () => {
  const url = 'https://clinical-agent-sim.invalid/fhir/StructureDefinition/cutoff-hour';
  const visit = (id,valueDecimal) => ({resourceType:'Encounter',id,extension:[{url,valueDecimal}]});
  const chart = {resources:[visit('old',72),visit('new',24)],snapshot_info:{encounter_reference:'Encounter/new'},
    views:{presentation:[{ref:'Encounter/old',title:'Prior visit',fields:[]}]}};
  const scope = f.encounterScope(chart);
  assert.equal(scope.cutoff,24);
  const index = f.chartIndex(chart);
  const groups = f.presentationGroups(index,scope);
  assert.deepEqual(groups.shown,[]);
  assert.equal(groups.remaining[0].ref,'Encounter/old');
  chart.snapshot_info.encounter_reference = 'Encounter/missing';
  assert.equal(f.encounterScope(chart).cutoff,undefined);
  delete chart.snapshot_info;
  assert.equal(f.encounterScope(chart).visit,undefined);
  assert.equal(f.presentationGroups(index,f.encounterScope(chart)).shown[0].ref,'Encounter/old');
  assert.equal(f.scopeNotice({coverage_policy:'Partial',clock_policy:'Shifted',private:'secret'}),'Shifted Partial');
});

test('calendar ordering preserves microseconds and equal instants across offsets', () => {
  const early = {effectiveDateTime:'2100-01-01T10:00:00.000001+00:00'};
  const late = {effectiveDateTime:'2100-01-01T10:00:00.000002+00:00'};
  const tie = {effectiveDateTime:'2100-01-01T11:00:00.0000020+01:00'};
  assert.deepEqual(f.observationOrder([early,late,tie]),[late,tie,early]);
});

test('medication overview preserves separate orders, preview search and linked event history', () => {
  const order = id => ({resourceType:'MedicationRequest',id});
  const event = id => ({resourceType:'MedicationAdministration',id});
  const row = (r,fields=[]) => ({ref:f.resourceRef(r),title:'Same name',fields});
  const oral = order('oral'), iv = order('iv'), doses = Array.from({length:21},(_,i)=>event('e'+i));
  const medication_events = doses.map((r,i)=>({...row(r),status:i === 0 ? 'on-hold' : 'completed',order_ref:f.resourceRef(iv)}));
  const medication_review = [
    {...row(oral),linked_count:0,preview:null},
    {...row(iv),linked_count:21,preview:medication_events[0]}
  ];
  const index = f.chartIndex({resources:[iv,oral,...doses.toReversed()],operations:{medication_review,medication_events}});
  const {groups,linked} = f.medicationDirectory(index);
  assert.deepEqual(groups.map(g => g.type),['medication_review','medication_events']);
  assert.deepEqual(groups[0].entries.map(e => e.r.id),['oral','iv']);
  assert.deepEqual(f.filterRows(groups[0].entries,'medication_review','on-hold').map(e=>e.r.id),['iv']);
  assert.equal(linked.has(f.resourceRef(oral)),false);
  const history = linked.get(f.resourceRef(iv));
  const first = f.pageRows(history,0), middle = f.pageRows(history,first.next), last = f.pageRows(history,middle.next);
  assert.deepEqual([...first.rows,...middle.rows,...last.rows].map(e => e.r.id),doses.map(r => r.id));
  assert.equal(first.previous,null);
  assert.equal(last.next,null);
  assert.deepEqual(f.pageRows(history,last.previous),middle);
  assert.equal(f.pageRows(history.slice(0,1),20).start,0);
});

test('a chart without orders keeps unlinked overview order and separate chronological events', () => {
  const resources = ['a','b','c'].map(id=>({resourceType:'MedicationAdministration',id}));
  const medication_events = resources.map(r=>({ref:f.resourceRef(r),title:r.id === 'c' ? 'Other' : 'Same',fields:[],order_ref:null}));
  const medication_review = [medication_events[0],medication_events[2],medication_events[1]];
  const {groups,linked} = f.medicationDirectory(f.chartIndex({resources,operations:{medication_review,medication_events}}));
  assert.deepEqual(groups.map(g=>g.type),['unlinked','medication_events']);
  assert.deepEqual(groups[0].entries.map(e=>e.r.id),['a','c','b']);
  assert.deepEqual(groups[1].entries.map(e=>e.r.id),['a','b','c']);
  assert.equal(linked.size,0);
});

test('missing or stale event rows leave original administration records available', () => {
  const resources = ['a','b'].map(id=>({resourceType:'MedicationAdministration',id,meta:{versionId:'2'}}));
  const rows = resources.map((r,i)=>({ref:f.resourceRef(r),title:'Same',fields:[],order_ref:null,version:i?'1':'2'}));
  const {groups} = f.medicationDirectory(f.chartIndex({resources,operations:{medication_review:rows,medication_events:rows}}));
  assert.equal(groups.find(g => g.type === 'medication_events').entries.length,1);
  assert.equal(groups.find(g => g.type === 'MedicationAdministration').entries.length,2);
});

test('an obsolete preview cannot match a filter on the current order', () => {
  const resources = [{resourceType:'MedicationRequest',id:'order'},
    {resourceType:'MedicationAdministration',id:'dose',meta:{versionId:'2'}}];
  const event = {ref:f.resourceRef(resources[1]),order_ref:f.resourceRef(resources[0]),
    title:'Dose',fields:[],version:'2',status:'completed'};
  const order = {ref:event.order_ref,title:'Order',fields:[],linked_count:1,
    preview:{...event,version:'1',status:'on-hold'}};
  const index = f.chartIndex({resources,operations:{medication_review:[order],medication_events:[event]}});
  const rows = f.viewEntries(index,'medication_review');
  assert.equal(rows[0].shared.medication_review.preview,null);
  assert.equal(f.filterRows(rows,'medication_review','on-hold').length,0);
  assert.equal(f.medicationDirectory(index).linked.get(order.ref).length,1);
});
