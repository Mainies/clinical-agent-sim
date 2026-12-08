function form(s,r){
 const k=key(s,r), values=reviews[k]||{};
 return '<section><h2>Your review</h2><p>Reviewer entries are manual. Export before closing.</p>'+
 (r.reference ? Object.keys(r.arms) : []).map(n=>`<h3>${arms[n]}</h3>`+
 (n==='script'?['Did the retrieved records match the intended scope?','Could a clinician answer the question from these records?']:r.reference.checks)
 .map((text,i)=>{
  const id=n+i;
  return `<label><select data-mark="${id}">${['Unreviewed','Yes','Partial','No','Unclear','N/A'].map(v=>`<option ${values[id]===v?'selected':''}>${v}</option>`).join('')}</select> ${esc(text)}</label>`;
 }).join('')).join('')+
 `<label>Reviewer <input data-mark="reviewer" value="${esc(values.reviewer||'')}"></label><label>Notes and discrepancies<textarea data-mark="notes">${esc(values.notes||'')}</textarea></label></section>`;
}
$('main').oninput=e=>{
 const field=e.target.dataset.mark;
 if(!field)return;
 const k=key(suite(),current);
 (reviews[k]??={question:current.question,chart:current.chart})[field]=e.target.value;
 dirty=true;$('notice').textContent='Unsaved changes · Export before closing';
};
window.onbeforeunload=e=>{if(dirty){e.preventDefault();e.returnValue=true;}};
$('save').onclick=()=>{
 const a=document.createElement('a');
 a.href=URL.createObjectURL(new Blob([JSON.stringify({version:1,reviews},null,2)],{type:'application/json'}));
 a.download='private-chart-reviews.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),60000);
 dirty=false;$('notice').textContent='Export requested · Check your downloaded file';
};
$('load').onclick=()=>$('file').click();
$('file').onchange=async e=>{
 try{
  const file=JSON.parse(await e.target.files[0].text());
  const keys=new Set(data.flatMap(s=>s.rows.map(r=>key(s,r))));
  if(file.version!==1||!file.reviews||Object.entries(file.reviews).some(([k,v])=>!keys.has(k)||!v||Object.values(v).some(x=>typeof x!=='string')))throw Error();
  if(Object.keys(reviews).length&&!confirm('Replace current reviews with this file?'))return;
  reviews=Object.assign(Object.create(null),file.reviews);dirty=false;filter();$('notice').textContent='Reviews loaded';
 }catch{$('notice').textContent='Could not load reviews for this report.';}
 finally{e.target.value='';}
};
filter();
