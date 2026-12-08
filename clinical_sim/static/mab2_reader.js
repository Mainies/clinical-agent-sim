'use strict';
const $ = id => document.getElementById(id);
const data = JSON.parse($('data').textContent);
const suite = () => data[0];
const arms = {direct:'Direct', mcp:'MCP', 'mcp-flat':'MCP flat'};
for(const [key,m] of Object.entries(suite().manifests)){
 if(!arms[key]) arms[key]=key==='baseline'?'Baseline':key.toUpperCase();
}
const esc = value => String(value ?? 'Unknown').replaceAll('&','&amp;').replaceAll('<','&lt;')
  .replaceAll('>','&gt;').replaceAll('"','&quot;');
const raw = value => '<pre>'+esc(typeof value==='string'?value:JSON.stringify(value,null,2))+'</pre>';
const detail = (title,body,open=false) => '<details '+(open?'open':'')+'><summary>'+title+'</summary>'+body+'</details>';
const key = (s,r) => [s.release,r.id,...Object.values(r.arms).map(a=>a.digest)].join('|');
let reviews=Object.create(null),dirty=false,current,visible=[];
const family = r => r.id.split('_')[0];
const results = r => Object.values(r.arms);
const repeated = a => a.turns.some(t=>t.calls.some(c=>c.repeat));
const patient = a => a.patientFlags.length>0;
const limited = a => a.turns.some(t=>t.usage.stop==='length');
const settings = m => [m.interface,m.prompt,m.thinking==null?'':m.thinking?'thinking on':'thinking off',m.context&&m.context+' context',m.output&&m.output+' output'].filter(Boolean).map(esc).join(' · ');
const differing = r => new Set(results(r).map(a=>a.score)).size>1;
const options = values => values.map(v=>'<option>'+esc(v)+'</option>').join('');
$('suite').innerHTML='<option>MedAgentBench v2</option>';
$('task').innerHTML+=options([...new Set(suite().rows.map(family))]);
$('filter').innerHTML='<option value="">All outcomes</option><option value="different">Scores differ</option>'+
  '<option value="patient">Patient lookup flags</option><option value="length">Length stop</option><option value="repeat">Repeated proposals</option>'+options([...new Set(suite().rows.flatMap(r=>results(r).map(a=>a.outcome)))]);
function contrasts(){
 if(!suite().contrasts)return '';
 const lines=Object.entries(suite().contrasts).map(([label,v])=>
  '<tr><td>'+esc(label.replaceAll('_',' '))+'</td><td>'+esc(v.left)+' → '+esc(v.right)+'</td>'+
  [v.paired,v.gained||0,v.lost||0,v.excluded,v.delta_percentage_points].map(x=>'<td>'+esc(x)+'</td>').join('')+'</tr>');
 return detail('Paired task changes','<table><tr><th>Change</th><th>Conditions</th><th>Paired</th><th>Gained</th><th>Lost</th><th>Excluded</th><th>Δ points</th></tr>'+lines.join('')+'</table>');
}
function usageTable(){
 const lines=Object.entries(suite().manifests).map(([n,m])=>{
  const u=m.usage;
  const cell=(v,key)=>'<td>'+esc(v[key])+'<small>'+v.known+' of '+u.episodes+' recorded</small></td>';
  return '<tr><td>'+arms[n]+'</td>'+cell(u.generated,'median')+cell(u.seconds,'median')+
    cell(u.peak,'maximum')+'<td>'+u.with_reasoning+'</td></tr>';
 });
 return detail('Token use and model latency','<table><tr><th>Condition</th><th>Median output per task</th><th>Median model seconds per task</th><th>Largest input</th><th>Tasks with recorded reasoning field</th></tr>'+lines.join('')+'</table><p>Includes failed attempts with returned usage. Timing sums returned model calls. Earlier logs may lack reasoning markers. Missing token counts remain unknown.</p>',true);
}
function totals(){
 const lines=Object.keys(suite().manifests).map(n=>{
  const a=suite().rows.map(r=>r.arms[n]).filter(Boolean);
  const counts=[true,false,null].map(v=>a.filter(x=>x.score===v).length);
  return '<tr><td>'+arms[n]+'<small>'+settings(suite().manifests[n])+'</small></td>'+counts.map(x=>'<td>'+x+'</td>').join('')+
    '<td>'+a.filter(repeated).length+'</td><td>'+a.filter(patient).length+'</td><td>'+a.filter(limited).length+'</td></tr>';
 });
 return '<section><h2>Recorded results</h2><table><tr><th>Interface</th><th>Pass</th><th>Fail</th><th>Unscored</th><th>With repeats</th><th>Patient flags</th><th>Length stops</th></tr>'+
  lines.join('')+'</table><p>Failures include rejected calls and exhausted steps. Repeats count tasks with identical proposed arguments. Patient flags identify repeated, empty, ambiguous or unreadable lookups and changes or mismatches in proposed references. They cannot establish patient identity. Length stops count tasks with a recorded length stop. Missing episodes are excluded.</p>'+
  usageTable()+contrasts()+suite().warnings.map(w=>'<p class="flag">'+esc(w)+'</p>').join('')+
  detail('How to interpret the trace','<p>The local adaptation accepts one call per turn. A rejected batch executes none of its calls. Orders are simulated. A matching reply shows what the tool returned. The recorded score comes from the original run. The reader never reruns the grader. These logs omit private reference answers and unstructured assistant text.</p>')+'</section>';
}
function turn(t,arm){
 const names=t.calls.map(c=>esc(c.name)).join(' + ')||'No structured call';
 const batch=t.calls.length>1;
 let body=batch?'<p class="flag">The whole batch was rejected before dispatch.</p>':'';
 if(!t.calls.length)body+='<p>No structured call was saved. Any free text was discarded by the runner.</p>';
 for(const c of t.calls){
  body+='<h3>'+esc(c.name)+'</h3>';
  if(c.repeat)body+='<p class="flag">Same tool and arguments as '+esc(c.repeat)+'</p>';
  for(const event of c.patient)body+='<p><b>'+esc(event.label)+'</b> '+esc(JSON.stringify(event.value))+'</p>';
  body+=raw(c.arguments);
  if(c.issues)body+='<p class="flag">Local schema check · '+esc(c.issues)+'</p>';
  body+=detail('Saved argument schema',raw(suite().manifests[arm].schemas[c.name]));
  if(c.returned)body+=detail('Recorded tool reply',raw(c.output),true);
  else if(!batch)body+='<p>No matching tool reply was recorded.</p>';
 }
 const tokens=t.usage.tokens||{};
 const usage='<small>'+esc(t.usage.stop)+' · input '+esc(tokens.prompt_tokens)+' · output '+esc(tokens.completion_tokens)+'</small>';
 return detail('Turn '+t.number+' · '+names+usage,body+detail('Token usage and stop reason',raw(t.usage)),batch||!t.calls.length||t.calls.some(c=>c.issues||c.repeat||c.patient.length));
}
function panel(n,a){
 if(!a)return '<article><h2>'+arms[n]+'</h2>No saved episode</article>';
 const meta=suite().manifests[n];
 const score=a.score===null?'Unscored':a.score?'Pass':'Fail';
 return '<article><h2>'+arms[n]+'</h2><small>'+settings(meta)+'<br>'+esc(meta.model)+' · '+a.turns.length+' turns · '+a.reads+' tool-stage HTTP events</small>'+
  '<small>Recorded status · '+esc(a.status)+' · stage · '+esc(a.stage)+'</small>'+
  '<h3 class="'+(a.score===true?'ok':'flag')+'">'+score+(score===a.outcome?'':' · '+esc(a.outcome))+'</h3>'+
  a.patientFlags.map(x=>'<small class="flag">'+esc(x)+'</small>').join('')+
  (a.error?'<p>'+'Recorded error · '+esc(a.error)+'</p>':'')+
  (a.answer.length?'<h3>Recorded finish value</h3>'+a.answer.map(raw).join(''):'<p>No recorded finish submission.</p>')+
  detail('System prompt',a.system.map(raw).join(''))+a.turns.map(t=>turn(t,n)).join('')+
  detail('Run provenance',raw({suite:meta.suite,stepLimit:meta.steps,upstream:meta.upstream,thinking:meta.thinking,historyField:meta.history_field,promptHash:meta.prompt_hash,manifest:meta.digest,episode:a.digest,status:a.status}))+'</article>';
}
function show(r){
 current=r;
 const i=visible.indexOf(r);
 Array.from($('list').children).forEach((b,j)=>b.setAttribute('aria-current',String(i===j)));
 if(!r){$('main').textContent='No matching tasks.';return;}
 $('main').innerHTML='<div class="line"><strong>MedAgentBench v2 · Offline trace inspection</strong><button id="prev" '+(i===0?'disabled':'')+'>Previous</button><button id="next" '+(i===visible.length-1?'disabled':'')+'>Next</button></div>'+
  totals()+'<h1>'+esc(r.id)+'</h1><p class="question" style="white-space:pre-wrap">'+esc(r.question)+'</p>'+
  '<div class="grid'+(Object.keys(suite().manifests).length===3?' comparison':'')+'">'+Object.keys(suite().manifests).map(n=>panel(n,r.arms[n])).join('')+'</div>'+form(suite(),r);
 $('prev').onclick=()=>show(visible[i-1]);
 $('next').onclick=()=>show(visible[i+1]);
 window.scrollTo(0,0);
}
function filter(){
 const f=$('filter').value,q=$('find').value.toLowerCase();
 visible=suite().rows.filter(r=>(!$('task').value||family(r)===$('task').value)&&
  (r.id+' '+r.question).toLowerCase().includes(q)&&
  (!f||(f==='different'?differing(r):f==='patient'?results(r).some(patient):f==='length'?results(r).some(limited):f==='repeat'?results(r).some(repeated):results(r).some(a=>a.outcome===f))));
 $('count').textContent=visible.length+' of '+suite().rows.length+' tasks';
 $('list').innerHTML=visible.map(r=>'<button>'+esc(r.id)+Object.entries(r.arms).map(([n,a])=>
  '<small>'+arms[n]+' · '+esc(a.outcome)+'</small>').join('')+'</button>').join('');
 Array.from($('list').children).forEach((b,i)=>b.onclick=()=>show(visible[i]));
 show(visible.includes(current)?current:visible.find(differing)||visible[0]);
}
for(const id of ['task','filter','find'])$(id).oninput=filter;
