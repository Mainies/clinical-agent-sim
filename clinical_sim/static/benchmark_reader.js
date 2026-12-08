'use strict';
const $=id=>document.getElementById(id);
const data=JSON.parse($('data').textContent);
const md=markdownit({html:false,linkify:false}).disable(['image','link','autolink']);
const esc=v=>String(v??'—').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const pretty=v=>typeof v==='string'?v:JSON.stringify(v,null,2);
const raw=v=>`<pre>${esc(pretty(v))}</pre>`;
const detail=(title,body,open=false)=>`<details ${open?'open':''}><summary>${title}</summary>${body}</details>`;
const table=(heads,rows)=>`<div class="scroll"><table><thead><tr>${heads.map(h=>'<th>'+esc(h)+'</th>').join('')}</tr></thead><tbody>${rows.map(r=>'<tr>'+r.map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('')}</tbody></table></div>`;
const names={presentation:'ED presentation',medication_administration:'Medication administration',documentation:'Clinical notes'};
const arms={baseline:'Baseline',shared:'Shared views available',script:'Scripted navigation'};
const title=r=>names[r.task]||r.task;
const flagged=r=>Object.values(r.arms).some(a=>a.navigation===false||a.status!=='completed');
const key=(s,r)=>[s.release,r.id,r.repeat,...Object.values(r.arms).map(a=>a.digest)].join('|');
let reviews=Object.create(null), dirty=false, current, visible=[];
const suite=()=>data[Number($('suite').value)];
const option=(v,t)=>`<option value="${esc(v)}">${esc(t)}</option>`;
$('suite').innerHTML=data.map((s,i)=>option(i,s.kind==='paired'?'Model comparison · '+s.rows[0].arms.baseline.model:'MIMIC · Scripted checks')).join('');
$('task').innerHTML+=Object.entries(names).map(([k,v])=>option(k,v)).join('');
function summary(s){
 const rows=s.rows, paired=s.kind==='paired';
 const counts=[...new Set(rows.map(r=>r.task))].map(t=>{
  const part=rows.filter(r=>r.task===t);
  return [names[t],part.length,part.filter(r=>!r.reference.inventory.length).length,part.filter(r=>r.reference.anchors.length).length];
 });
 let body=table(['Task','Questions','Empty inventory','With targets'],counts);
 if(paired){
  body+='<p>Each pair asks the same question against the same snapshot. Both interfaces can search, read and page through FHIR. The shared arm also offers clinical views. Check the trace to see whether the model used one.</p>';
  body+=table(['Recorded metric','Baseline','Shared'],[
   ['Completed','completed'],['Used clinical view','view_attempts'],['Tool attempts','actions'],['HTTP requests','http'],['Input tokens','input_tokens']
  ].map(([label,k])=>[label,...['baseline','shared'].map(n=>{
    const a=rows.map(r=>r.arms[n]).filter(Boolean);
    if(k==='completed')return a.filter(x=>x.status==='completed').length+' / '+rows.length;
    if(k==='actions')return a.reduce((v,x)=>v+x.steps.length,0);
    if(a.some(x=>x.metrics[k]==null))return 'Unknown';
    return a.reduce((v,x)=>v+(k==='view_attempts'?Number(x.metrics[k]>0):x.metrics[k]),0).toLocaleString();
  })]));
 }else{
  const v=s.validation;
  body+=`<p>${v.case_count} charts · ${v.source_rows_exact.toLocaleString()} projected rows reconciled, including demographics · ${v.validation_severities.warning.toLocaleString()} validator warnings. Base R4 validation checks structure. Shifted dates, local codes and missing narratives can raise warnings.</p>
  <p>The script requests every page of the named view. For populated views the check requires every inventory record to be represented at least once. For empty views it requires an explicit empty result. Where applicable it also checks delivery of source text. No model interprets these questions.</p>`;
 }
 return detail('How this evaluation works · Results by task',body);
}
function evidence(r){
 const ref=r.reference, ids=[...ref.inventory].sort((a,b)=>Number(ref.anchors.includes(b))-Number(ref.anchors.includes(a)));
 const labels=Object.keys(r.arms);
 function delivered(id,n){
  const e=r.arms[n].evidence;
  if(!e)return 'Unknown';
  if(!ref.anchors.includes(id))return r.arms[n].seen.includes(id)?'Retrieved':'Unseen';
  return [e.in_answer_request.includes(id)?'In final request':e.represented.includes(id)?'Earlier only':'Unseen',...(n==='script'?[]:[e.cited.includes(id)?'cited':'uncited'])].join(' · ');
 }
 const meds=r.task==='medication_administration';
 function row(id){
  const f=ref.source_fields[id]||{}, v=f.source_row||{};
  const source=detail(esc(id.split('/').at(-1).slice(0,8))+'…',raw(id)+raw(f));
  let cells;
  if(meds){
   const a=v.administration_hour,b=v.documentation_hour;
   const minutes=Number.isFinite(a)&&Number.isFinite(b)?Math.round((b-a)*60000)/1000:null;
   const delayed=minutes===null?'Unknown':(b-a>=1-1e-10?'Yes':'No');
   cells=[esc(v.medication),esc(v.event_txt),esc(a),esc(b),esc(minutes),delayed];
  }else if(r.task==='presentation'){
   const fields={chiefcomplaint:'Complaint',acuity:'Acuity',arrival_hour:'Arrival proxy (h)',event_clock:'Study clock',temperature:'Temperature',heartrate:'Heart rate',resprate:'Respiratory rate',o2sat:'Oxygen saturation',sbp:'Systolic BP',dbp:'Diastolic BP',pain:'Pain'};
   cells=[Object.entries(fields).filter(([k])=>k in v).map(([k,l])=>`<b>${l}</b> ${esc(v[k])}`).join('<br>')||'See source fields'];
  }else cells=[esc(f.date)+' · '+esc(f.status)+'<br>'+esc(f.description||f.code?.text||f.type?.text||'')+(f.inline_text||[]).map(t=>`<p>${esc(t.excerpt)}</p><small>Text hash ${esc(t.sha256.slice(0,12))}</small>`).join('')];
  return [source,...cells,...labels.map(n=>delivered(id,n))];
 }
 const heads=['Source',...(meds?['Drug','Recorded event','Event h','Stored h','Delay min','≥60 min?']:['Recorded evidence']),...labels.map(n=>arms[n])];
 const targets=ids.filter(id=>ref.anchors.includes(id)),others=ids.filter(id=>!ref.anchors.includes(id));
 return `<h2>Check against the chart</h2><p>${targets.length} target records among ${ids.length} records in scope. ${meds?'Times are hours from admission. Delay is documentation minus event, calculated here. The hour threshold belongs to this task.':'Expand a source ID for the recorded fields.'}</p>
 ${targets.length?table(heads,targets.map(row)):ids.length?'No designated targets in this inventory.':'The scoped inventory is empty. This cannot establish clinical absence.'}
 ${others.length?detail('Other records in scope ('+others.length+')',table(heads,others.map(row))):''}
 <small>Targets come from the chart-derived review key. A record in the final request may be represented by only some fields. A citation alone cannot establish correctness. A dash means unavailable.</small>`;
}
function describe(t){
 let args;
 try{args=typeof t.args==='string'?JSON.parse(t.args):t.args;}catch{return t.name;}
 if(!args)return t.name;
 if(t.name==='clinical_view')return 'Open '+(names[args.view]||args.view)+' · offset '+(args.offset||0);
 if(t.name==='fhir_search')return 'Search '+(args.resource_type||'chart');
 if(t.name==='fhir_read')return 'Read '+(args.reference||args.resource_type||'record');
 if(t.name==='fhir_next_page')return 'Fetch next page';
 return t.name.replaceAll('_',' ');
}
function targetLabel(id){
 const f=current.reference.source_fields[id]||{},v=f.source_row||{};
 const label=v.medication?[v.medication,v.event_txt,'hour '+(v.administration_hour??'unknown')].join(' · '):
  v.chiefcomplaint||f.description||f.date||'Target record';
 return '<li>'+esc(label)+' <small>'+esc(id)+'</small></li>';
}
function argumentsView(value){
 let args;
 try{args=typeof value==='string'?JSON.parse(value):value;}catch{return raw(value);}
 if(!args||typeof args!=='object')return raw(value);
 return table(['Parameter','Value'],Object.entries(args).map(([k,v])=>[esc(k),esc(pretty(v))]));
}
function run(n,a){
 const e=a.evidence;
 const steps=a.steps.map(t=>detail(esc(t.number+'. '+describe(t))+' · '+esc(t.outcome||'unresolved')+
   `<small>${t.represented??0} represented · ${t.targets.length} targets · ${t.http??'—'} HTTP · ${t.withheld?'withheld':a.last.includes(t.number)?'in final answered request':'outside final answered request'}</small>`,
   (t.targets.length?'<b>Target records in this observation</b><ul>'+t.targets.map(targetLabel).join('')+'</ul>':'')+argumentsView(t.args)+detail('Exact rendered tool output',raw(t.text)))).join('');
 return `<article><h2>${arms[n]}</h2><small>${esc(a.model)} · ${esc(a.status)} · ${a.steps.length} actions · ${esc(a.stop)}</small>
 ${a.metrics?`<small>${a.metrics.http} HTTP requests · ${a.metrics.input_tokens?.toLocaleString()??'—'} input tokens · ${a.metrics.view_attempts} view attempts</small>`:''}
 ${n==='script'?`<p><b>${a.navigation?'Navigation verified':'Navigation unverified'}</b></p><p>${e?e.inventory_count?e.inventory_represented+' of '+e.inventory_count+' inventory records reached the script.':e.empty_view_delivered?'The script received an explicit empty view.':'No empty view was confirmed.':'No completed evidence check.'} There is no clinical answer to grade.</p>`:
 `<h3>Recorded answer</h3><div class="answer">${md.render(a.answer||'No answer recorded.')}</div>`}
 ${detail('Trace · '+a.steps.length+' tool attempts',detail('Opening messages',a.opening.map(raw).join(''))+steps+detail('Evidence receipt',raw(e)),n==='script')}
 <small>Run ${esc(a.run)}</small></article>`;
}
function quality(r){
 if(!r.quality)return '';
 const c=r.importCheck;
 return detail('Why records appeared or were excluded',`<p>${c.resources} resources round-tripped. ${c.calendar_search_checks} native date checks compared paginated results at admission and 48 hours with the frozen chart. ${c.scope_rejections} out-of-scope probes were rejected.</p>`+
 table(['Stream','Status','Considered','Published','Source accounting'],Object.entries(r.quality).map(([name,v])=>[
 esc(name.replaceAll('_',' ')),esc(v.status.replaceAll('_',' ')),esc(v.considered),esc(v.published),
 Object.entries(v.buckets||{}).map(([k,n])=>esc(k.replaceAll('_',' '))+' '+n).join(', ')+
 (v.published?detail('Blank fields',Object.entries(v.missing_among_published).map(([k,n])=>esc(k)+' '+n).join('<br>')):'')
 ]))+'<p>Private reviewer information. Counts begin after linkage and item filtering. Unloaded streams have no denominator. Excluded rows are unavailable to the candidate.</p>');
}
function show(r){
 current=r;
 const s=suite(),i=visible.indexOf(r);
 document.querySelectorAll('#list button').forEach((b,j)=>b.setAttribute('aria-current',String(i===j)));
 if(!r){$('main').textContent='No matching questions. Change the filters.';return;}
 const verified=s.rows.filter(x=>x.arms.script?.navigation).length;
 $('main').innerHTML=`<div class="line"><strong>${s.kind==='paired'?'Recorded model comparison':verified+' / '+s.rows.length+' scripted checks verified'} · Development</strong><button id="prev" ${i===0?'disabled':''}>Previous</button><button id="next" ${i===visible.length-1?'disabled':''}>Next</button></div>
 ${summary(s)}<h1>${esc(r.chart)} · ${esc(title(r))}</h1>
 ${r.comparable===false?'<p class="flag">Pair marked non-comparable.</p>':''}
 <p class="question">${esc(r.question)}</p>
 <div class="grid">${Object.entries(r.arms).map(([n,a])=>run(n,a)).join('')}</div>
 <section>${evidence(r)}${quality(r)}${detail('Review criteria','<ul>'+r.reference.checks.map(t=>'<li>'+esc(t)+'</li>').join('')+'</ul>')}
 ${detail('Trace and release identifiers',raw({question:r.id,release:s.release,bundle:r.bundle,traces:Object.fromEntries(Object.entries(r.arms).map(([n,a])=>[n,a.digest]))}))}</section>
 ${form(s,r)}`;
 $('prev').onclick=()=>show(visible[i-1]);
 $('next').onclick=()=>show(visible[i+1]);
 window.scrollTo(0,0);
}
function filter(){
 const s=suite(),f=$('filter').value,q=$('find').value.toLowerCase();
 visible=s.rows.filter(r=>(!$('task').value||r.task===$('task').value)&&
 [r.id,r.chart,r.question].join(' ').toLowerCase().includes(q)&&
 (!f||({flag:flagged(r),empty:!r.reference.inventory.length,positive:r.reference.anchors.length>0,
 unreviewed:!Object.entries(reviews[key(s,r)]||{}).some(([k,v])=>/\d$/.test(k)&&v!=='Unreviewed')})[f]))
 .sort((a,b)=>Number(flagged(b))-Number(flagged(a))||a.chart.localeCompare(b.chart)||a.id.localeCompare(b.id));
 $('count').textContent=visible.length+' of '+s.rows.length+' questions';
 $('list').innerHTML=visible.map(r=>`<button>${esc(r.chart)}<small>${esc(title(r))} · ${r.reference.inventory.length} records</small>${flagged(r)?'<small class="flag">Run or navigation failure</small>':''}</button>`).join('');
 Array.from($('list').children).forEach((b,i)=>b.onclick=()=>show(visible[i]));
 show(visible.includes(current)?current:visible.find(r=>r.id===location.hash.slice(1))||
      visible[0]);
}
$('suite').onchange=()=>{for(const id of ['task','filter','find'])$(id).value='';filter();};
for(const id of ['task','filter','find'])$(id).oninput=filter;
