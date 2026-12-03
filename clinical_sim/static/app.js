/* Deterministic chart presentation. No clinical inference or unit conversion. */
const ChartFormat = (() => {
  function concept(c) { return c?.text || c?.coding?.map(x => x.display || x.code).filter(Boolean).join(' · ') || ''; }
  function period(p) { return [p?.start, p?.end].filter(Boolean).join(' → '); }
  function relativeTime(r) {
    const prefix = 'https://clinical-agent-sim.invalid/fhir/StructureDefinition/';
    const get = name => r.extension?.find(e => e.url === prefix + name)?.valueDecimal;
    const observed = get('observed-hour'), available = get('available-hour');
    const hour = value => `${value >= 0 ? '+' : ''}${Number(value.toFixed(3))} h`;
    return [observed !== undefined && `Observed: admission ${hour(observed)}`,
      available !== undefined && `Recorded: admission ${hour(available)}`].filter(Boolean).join('\n');
  }
  function quantity(q) {
    if (!q) return '';
    return `${q.comparator || ''}${q.value ?? '[value missing]'} ${q.unit || q.code || ''}`.trim();
  }
  function range(r) { return `${r.low ? quantity(r.low) : '[lower bound missing]'} – ${r.high ? quantity(r.high) : '[upper bound missing]'}`; }
  function ratio(r) { return `${quantity(r.numerator) || '[numerator missing]'} / ${quantity(r.denominator) || '[denominator missing]'}`; }
  function value(r) {
    let primary = '';
    if (r.valueQuantity) primary = quantity(r.valueQuantity);
    else if (r.valueCodeableConcept) primary = concept(r.valueCodeableConcept);
    else if (r.valueRange) primary = range(r.valueRange);
    else if (r.valueRatio) primary = ratio(r.valueRatio);
    else if (r.valuePeriod) primary = period(r.valuePeriod);
    else {
      for (const key of ['valueString', 'valueBoolean', 'valueInteger', 'valueDateTime', 'valueTime']) {
        if (r[key] !== undefined) { primary = String(r[key]); break; }
      }
    }
    const sourceUnit = r.extension?.find(e => e.url === 'https://clinical-agent-sim.invalid/fhir/StructureDefinition/source-unit')?.valueString;
    if (primary && sourceUnit && !r.valueQuantity) primary += ` ${sourceUnit}`;
    const populated = Object.keys(r).filter(k => k.startsWith('value') && r[k] !== undefined);
    if (!primary && populated.length) primary = `Value recorded as ${populated.join(', ')}; inspect FHIR for full details`;
    const components = (r.component || []).map(x => `${concept(x.code) || 'Component'}: ${value(x)}${x.interpretation?.length ? ' [' + x.interpretation.map(concept).join(', ') + ']' : ''}`);
    return [primary, ...components].filter(Boolean).join('\n') || concept(r.dataAbsentReason) || 'Not reported';
  }
  function timing(t) {
    if (!t) return '';
    const lines = [concept(t.code), ...(t.event || [])];
    if (t.repeat) {
      const r = t.repeat;
      if (r.frequency !== undefined || r.period !== undefined) {
        lines.push(`Frequency: ${r.frequency ?? '[not reported]'}${r.frequencyMax !== undefined ? '–' + r.frequencyMax : ''} / ${r.period ?? '[not reported]'}${r.periodMax !== undefined ? '–' + r.periodMax : ''} ${r.periodUnit || ''}`);
      }
      // Preserve other schedule fields without guessing an English instruction.
      const other = Object.fromEntries(Object.entries(r).filter(([k]) => !['frequency','frequencyMax','period','periodMax','periodUnit'].includes(k)));
      if (Object.keys(other).length) lines.push(JSON.stringify(other));
    }
    return lines.filter(Boolean).join('; ');
  }
  function dosage(d) {
    const lines = [d.text, concept(d.route) && `Route: ${concept(d.route)}`, concept(d.site) && `Site: ${concept(d.site)}`,
      concept(d.method) && `Method: ${concept(d.method)}`, timing(d.timing)];
    if (d.asNeededBoolean !== undefined) lines.push(`As needed: ${d.asNeededBoolean ? 'yes' : 'no'}`);
    if (d.asNeededCodeableConcept) lines.push(`As needed: ${concept(d.asNeededCodeableConcept)}`);
    for (const x of d.doseAndRate || []) {
      if (x.type) lines.push(`Dose/rate type: ${concept(x.type)}`);
      if (x.doseQuantity) lines.push(`Dose: ${quantity(x.doseQuantity)}`);
      if (x.doseRange) lines.push(`Dose: ${range(x.doseRange)}`);
      if (x.rateQuantity) lines.push(`Rate: ${quantity(x.rateQuantity)}`);
      if (x.rateRatio) lines.push(`Rate: ${ratio(x.rateRatio)}`);
      if (x.rateRange) lines.push(`Rate: ${range(x.rateRange)}`);
    }
    if (d.dose) lines.push(`Dose: ${quantity(d.dose)}`);
    if (d.rateQuantity) lines.push(`Rate: ${quantity(d.rateQuantity)}`);
    if (d.rateRatio) lines.push(`Rate: ${ratio(d.rateRatio)}`);
    for (const key of ['maxDosePerPeriod','maxDosePerAdministration','maxDosePerLifetime']) {
      if (d[key]) lines.push(`${key}: ${key === 'maxDosePerPeriod' ? ratio(d[key]) : quantity(d[key])}`);
    }
    for (const c of d.additionalInstruction || []) lines.push(concept(c));
    if (d.patientInstruction) lines.push(d.patientInstruction);
    return lines.filter(Boolean);
  }
  function recordLines(r) {
    const lines = [r.resourceType, r.status && `Status: ${r.status}`, r.intent && `Intent: ${r.intent}`,
      concept(r.clinicalStatus) && `Clinical status: ${concept(r.clinicalStatus)}`,
      concept(r.verificationStatus) && `Verification: ${concept(r.verificationStatus)}`,
      r.criticality && `Criticality: ${r.criticality}`, period(r.period), r.onsetDateTime && `Onset: ${r.onsetDateTime}`,
      r.abatementDateTime && `Abatement: ${r.abatementDateTime}`, r.authoredOn && `Authored: ${r.authoredOn}`,
      (r.effectiveDateTime || period(r.effectivePeriod)) && `Effective: ${r.effectiveDateTime || period(r.effectivePeriod)}`,
      ...[].concat(r.statusReason || []).map(x => `Status reason: ${concept(x)}`),
      ...(r.dosageInstruction || []).flatMap(dosage), ...(r.dosage ? dosage(r.dosage) : []),
      relativeTime(r),
      ...(r.extension || []).filter(e => e.url === 'https://clinical-agent-sim.invalid/fhir/StructureDefinition/time-assurance').map(e => e.valueString),
      ...(r.note || []).map(x => x.text)].filter(Boolean);
    for (const reaction of r.reaction || []) {
      lines.push(`Reaction: ${(reaction.manifestation || []).map(concept).join(', ') || '[not reported]'}`);
      if (reaction.severity) lines.push(`Reaction severity: ${reaction.severity}`);
      if (reaction.description) lines.push(reaction.description);
      if (reaction.onset) lines.push(`Reaction onset: ${reaction.onset}`);
    }
    return lines;
  }
  function resultStatus(r) { return `Status: ${r.status || 'not reported'}`; }
  function reportText(r, decodedText) {
    return [resultStatus(r), r.effectiveDateTime && `Effective: ${r.effectiveDateTime}`,
      r.issued && `Issued: ${r.issued}`, r.conclusion && `Conclusion: ${r.conclusion}`,
      ...(r.conclusionCode || []).map(c => `Conclusion code: ${concept(c)}`),
      decodedText || (r.presentedForm?.length ? 'Attachment is not available as inline UTF-8 text. Inspect FHIR for attachment metadata.' : '')]
      .filter(Boolean).join('\n');
  }
  function citationTarget(ref, resources) {
    const match = ref.match(/^([A-Z][A-Za-z]+\/[A-Za-z0-9.-]+)(?:\/_history\/([A-Za-z0-9.-]+))?$/);
    return match ? resources.find(r => `${r.resourceType}/${r.id}` === match[1] && (!match[2] || r.meta?.versionId === match[2])) : undefined;
  }
  function patientDetails(resources, attachments = []) {
    const patient = resources.find(r => r.resourceType === 'Patient') || {};
    const demographic = resources.find(r => r.resourceType === 'DocumentReference' && r.description === 'Demographics');
    const prefix = 'https://clinical-agent-sim.invalid/fhir/StructureDefinition/';
    const sourceResource = patient.extension?.some(e => e.url === prefix + 'source-pointer' && ['/strict_24h_evidence/case','/demographics'].includes(e.valueString)) ? patient : demographic;
    const ext = name => sourceResource?.extension?.find(e => e.url === prefix + name)?.valueString;
    // Read only the known public conversion projection; never infer demographics from clinical prose.
    let source = {};
    if (['/strict_24h_evidence/case','/demographics'].includes(ext('source-pointer'))) {
      try { const parsed = JSON.parse(ext('source-row')); if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) source = parsed; } catch { /* original remains available under source details */ }
    }
    const text = attachments.filter(a => a.resource === `DocumentReference/${demographic?.id}`).map(a => a.text).join('\n');
    const recorded = Object.fromEntries(text.split('\n').map(line => {
      const match = line.match(/^(Age|Sex|Setting|Occupation|Residence):\s*(.+)$/);
      return match ? [match[1], match[2]] : ['', ''];
    }).filter(([key]) => key));
    const gender = {male:'Male', female:'Female', other:'Other', unknown:'Not recorded'}[patient.gender] || source.sex || recorded.Sex || 'Not recorded';
    const age = source.age_top_coded === true ? 'Masked in source data' :
      typeof source.approximate_age === 'number' && Number.isFinite(source.approximate_age) && source.approximate_age >= 0 ? `${source.approximate_age} years (approximate)` : source.age !== undefined && source.age !== null ? `${source.age} ${source.age_unit || '(unit not supplied)'}` : recorded.Age || '';
    const rows = [[source.sex !== undefined ? 'Sex' : 'Gender', gender], ...(age ? [[source.approximate_age !== undefined ? 'Age at admission' : 'Reported age', age]] : []), ['Date of birth', patient.birthDate || 'Not recorded']];
    for (const key of ['Occupation','Residence','Setting']) if (recorded[key]) rows.push([key, recorded[key]]);
    for (const [label,key] of [['Occupation','occupation'],['Residence','lived_in'],['Setting','setting']]) if (source[key]) rows.push([label,source[key]]);
    const identifiers = (patient.identifier || []).filter(x => x.value).map(x => [concept(x.type) || 'Patient identifier', x.value]);
    const contact = (patient.telecom || []).filter(x => x.value).map(x => [x.system === 'phone' ? 'Phone' : x.system === 'email' ? 'Email' : x.system || 'Contact', x.value]);
    for (const address of patient.address || []) {
      const value = address.text || [...(address.line || []), address.city, address.state, address.postalCode, address.country].filter(Boolean).join(', ');
      if (value) contact.push(['Address', value]);
    }
    return {patient, demographic, rows, identifiers, contact, banner:[gender !== 'Not recorded' && gender, age].filter(Boolean).join(' · '), text};
  }
  function admissionDetails(r) {
    const cutoff = r.extension?.find(e => e.url === 'https://clinical-agent-sim.invalid/fhir/StructureDefinition/cutoff-hour')?.valueDecimal;
    const rows = [['Admission type', (r.type || []).map(concept).filter(Boolean).join(' · ') || 'Not recorded'],
      ['Admitted', r.period?.start || 'Date not recorded'], ['Discharged', r.period?.end || 'Not recorded']];
    if (r.status && r.status !== 'unknown') rows.push(['Visit status', r.status]);
    if (Number.isFinite(cutoff)) rows.push(['Chart available through', `${cutoff} hours after admission`]);
    if (r.serviceProvider?.display) rows.push(['Organisation', r.serviceProvider.display]);
    for (const location of r.location || []) if (location.location?.display) rows.push(['Location', location.location.display]);
    return rows;
  }
  function isClinicalFinding(r) {
    return r.resourceType === 'Observation' && r.category?.some(category => category.coding?.some(c =>
      c.system === 'http://terminology.hl7.org/CodeSystem/observation-category' && ['survey','exam','social-history'].includes(c.code)));
  }
  return {concept, period, value, recordLines, resultStatus, reportText, citationTarget, relativeTime, patientDetails, admissionDetails, isClinicalFinding};
})();
if (typeof module !== 'undefined') module.exports = ChartFormat;

// The browser controller shares the tested formatters above.
if (typeof document !== 'undefined' && window.location.protocol === 'file:') {
  const panel = document.createElement('main'); panel.className = 'launch-page';
  const heading = document.createElement('h1'); heading.textContent = 'Open the clinical workspace';
  const description = document.createElement('p'); description.textContent = 'This HTML file needs the local application server to load patient charts.';
  const link = document.createElement('a'); link.href = 'http://127.0.0.1:8093/'; link.textContent = 'Open MIMIC EHR';
  panel.append(heading, description, link); document.body.replaceChildren(panel);
} else if (typeof document !== "undefined") {
const $ = (id) => document.getElementById(id);
const state = {chart: null, status: null, tab: 'overview', active: null, cursor: 0, answer: '', timer: null, chartRequest: 0, loadedCase: null, switching: false};
const node = (tag, className, text) => { const e = document.createElement(tag); if (className) e.className = className; if (text !== undefined) e.textContent = text; return e; };

async function api(path, body) {
  const options = body === undefined ? {} : {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Clinical-Workspace': '1'}, body: JSON.stringify(body)};
  const response = await fetch(path, {...options, cache: 'no-store'});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
  return data;
}
function error(message) { $('global-error').textContent = message; $('global-error').hidden = !message; }
function resourceRef(r) { return `${r.resourceType}/${r.id}`; }
function decoded(r) { return state.chart.decoded_attachments.filter(x => x.resource === resourceRef(r)).map(x => x.text).join('\n\n'); }
function bodyOnly(text) { return text.includes('\n') ? text.slice(text.indexOf('\n') + 1) : text; }
const {concept, period, value, recordLines, resultStatus, reportText, citationTarget, relativeTime, patientDetails, admissionDetails, isClinicalFinding} = ChartFormat;
function title(r) { return r.description || concept(r.code) || concept(r.type?.[0] || r.type) || r.resourceType; }
function noteText(r) {
  const text = decoded(r);
  if (!text) return 'Note text is unavailable. Open the source record for attachment details.';
  return r.description && text.startsWith(r.description + ':\n') ? bodyOnly(text) : text;
}
function referenceButton(ref) {
  const target = state.chart.resources.find(r => resourceRef(r) === ref.reference);
  const button = node('button', 'text-button', target ? title(target) : ref.display || ref.reference);
  button.disabled = !target;
  button.addEventListener('click', () => openResource(ref.reference));
  return button;
}
function recordCard(r) {
  const wrap = node('section', 'chart-section'), heading = node('div', 'section-heading');
  const med = r.medicationReference ? state.chart.resources.find(x => resourceRef(x) === r.medicationReference.reference) : null;
  const displayTitle = r.resourceType === 'Encounter' ? ($('encounter-tab-label').textContent === 'Admission' ? 'Hospital admission' : 'Visit') : concept(r.medicationCodeableConcept) || concept(med?.code) || title(r);
  heading.append(node('h3', '', displayTitle), rawButton(r));
  wrap.append(heading);
  // Storage types and placeholder FHIR statuses belong in the source record.
  // Keep all meaningful clinical statuses and recorded treatment details visible.
  const timingAssurance = r.extension?.find(e => e.url === 'https://clinical-agent-sim.invalid/fhir/StructureDefinition/time-assurance')?.valueString;
  const lines = recordLines(r).filter(line => line !== r.resourceType && line !== 'Status: unknown' && line !== timingAssurance);
  if (r.resourceType === 'Encounter' && !r.period?.start && !r.period?.end) lines.push('Admission / visit dates not recorded.');
  if (r.resourceType === 'Patient') lines.push(r.gender || '', r.birthDate ? `Date of birth: ${r.birthDate}` : '');
  wrap.append(node('p', 'note-text', lines.filter(Boolean).join('\n')));
  return wrap;
}
function rawButton(r) {
  const button = node('button', 'text-button', 'Source record');
  button.addEventListener('click', () => openResource(resourceRef(r)));
  return button;
}
function openResource(ref) {
  const r = state.chart?.resources.find(r => resourceRef(r) === ref);
  if (!r) { error('That citation does not match a resource displayed in this chart.'); return; }
  $('resource-title').textContent = ref;
  $('resource-json').textContent = JSON.stringify(r, null, 2);
  const preview = $('projection');
  preview.open = false;
  $('projection-text').textContent = '';
  preview.ontoggle = async () => {
    if (!preview.open || $('projection-text').textContent) return;
    const query = new URLSearchParams({ref});
    if (state.status.selected_case) query.set('case_id', state.status.selected_case);
    try {
      const result = await api('/api/record-preview?' + query);
      if ($('resource-title').textContent === ref) $('projection-text').textContent = result.text;
    } catch { if ($('resource-title').textContent === ref) $('projection-text').textContent = 'Preview unavailable'; }
  };
  $('resource-dialog').showModal();
}
function section(r, showTitle = true) {
  const wrap = node('section', 'chart-section');
  const heading = node('div', 'section-heading');
  if (showTitle) heading.append(node('h3', '', title(r)));
  heading.append(rawButton(r));
  wrap.append(heading, node('p', 'note-text', noteText(r)));
  return wrap;
}
function documentCard(r) {
  const details = node('details', 'doc-card');
  const summary = node('summary', '', title(r));
  const metadata = [r.date && `Recorded: ${r.date}`, ...(r.author || []).map(a => a.display)].filter(Boolean);
  if (metadata.length) summary.append(node('span', 'document-meta', metadata.join(' · ')));
  details.append(summary, node('p', 'note-text', noteText(r)), rawButton(r));
  return details;
}
function fieldList(rows) {
  const list = node('dl', 'patient-fields');
  for (const [label, value] of rows) list.append(node('dt', '', label), node('dd', '', value));
  return list;
}
function detailSection(label, rows) {
  const section = node('section', 'overview-group');
  section.append(node('h3', 'group-title', label));
  const body = node('div', 'patient-overview-details'); body.append(fieldList(rows)); section.append(body);
  return section;
}
function patientSourceDetails(info) {
  const details = node('details', 'patient-source-details');
  details.append(node('summary', '', 'Source details'));
  if (info.patient.id) { const line = node('p', 'small'); line.append('Patient record · ', rawButton(info.patient)); details.append(line); }
  if (info.demographic) { const line = node('p', 'small'); line.append('Original demographics · ', rawButton(info.demographic)); details.append(line); }
  if (info.text) details.append(node('p', 'note-text', info.text));
  return details;
}
function renderChart() {
  if (!state.chart) return;
  const container = $('chart-content'); container.replaceChildren();
  const labels = {overview:'Overview',patient:'Patient details',encounters:$('encounter-tab-label').textContent,findings:'Clinical findings',problems:'Problems & allergies',medications:'Medications',results:'Results',imaging:'Reports',notes:'Documentation',other:'Other records'};
  $('chart-heading').textContent = labels[state.tab] || 'Chart';
  container.classList.toggle('overview-grid', ['overview','patient','encounters'].includes(state.tab));
  const docs = state.chart.resources.filter(r => r.resourceType === 'DocumentReference' && !['Demographics','Chart scope and provenance'].includes(r.description));
  const order = ['Chief complaint', 'Demographics', 'History', 'Examination', 'Laboratory results', 'Imaging', 'Other clinical data'];
  docs.sort((a,b) => order.indexOf(a.description) - order.indexOf(b.description));
  if (state.tab === 'overview') {
    const addGroup = (label, elements, empty) => {
      const group = node('section', 'overview-group');
      group.append(node('h3', 'group-title', label));
      if (elements.length) for (const element of elements) group.append(element);
      else group.append(node('p', 'empty-inline', empty));
      container.append(group);
    };
    const info = patientDetails(state.chart.resources, state.chart.decoded_attachments);
    const details = detailSection('Patient details', info.rows.slice(0, 3));
    const more = node('button', 'text-button patient-details-link', 'View patient details');
    more.addEventListener('click', () => { state.tab = 'patient'; renderChart(); });
    details.append(more); container.append(details);
    addGroup(`Documentation (${docs.length})`, docs.map(documentCard), 'No original notes available in this chart.');
  } else if (state.tab === 'patient') {
    const info = patientDetails(state.chart.resources, state.chart.decoded_attachments);
    container.append(detailSection('Demographics', [['Chart identifier', $('patient-name').textContent], ...info.identifiers, ...info.rows]));
    if (info.contact.length) container.append(detailSection('Contact details', info.contact));
    container.append(patientSourceDetails(info));
  } else if (state.tab === 'encounters') {
    for (const r of state.chart.resources.filter(r => r.resourceType === 'Encounter')) {
      const section = detailSection($('encounter-tab-label').textContent === 'Admission' ? 'Hospital admission' : 'Visit', admissionDetails(r));
      const source = node('details', 'patient-source-details'); source.append(node('summary', '', 'Source details'), rawButton(r));
      section.append(source); container.append(section);
    }
    if (!container.children.length) container.append(node('p', 'empty-inline', 'No visit details available.'));
  } else if (state.tab === 'findings') {
    const records = state.chart.resources.filter(r => isClinicalFinding(r));
    for (const r of records) {
      const wrap = node('section','chart-section'), heading = node('div','section-heading');
      heading.append(node('h3','',concept(r.code)),rawButton(r)); wrap.append(heading);
      if (r.component?.length) wrap.append(fieldList(r.component.map(c => [concept(c.code),value(c)])));
      else wrap.append(node('p','note-text',value(r)));
      if (relativeTime(r)) wrap.append(node('p','small muted',relativeTime(r)));
      container.append(wrap);
    }
    if (!records.length) container.append(node('p','empty-inline','No clinical findings recorded in this section.'));
  } else if (state.tab === 'problems') {
    const records = state.chart.resources.filter(r => ['Condition','AllergyIntolerance'].includes(r.resourceType));
    for (const r of records) container.append(recordCard(r));
    if (!records.length) container.append(node('p','empty-inline','No records in this section. See clinical notes for further information.'));
  } else if (state.tab === 'notes') {
    for (const r of docs) container.append(documentCard(r));
    if (!docs.length) container.append(node('p', 'empty-inline', 'No original notes available in this chart.'));
  } else if (state.tab === 'results') {
    container.append(node('p', 'small muted', 'Laboratory results and vital signs. Select an item to view its source record.'));
    const wrapper = node('div', 'table-wrap'), table = node('table'), head = node('thead'), header = node('tr');
    ['Test / status', 'Result', 'Reference range / flag', 'Timing'].forEach(label => header.append(node('th', '', label))); head.append(header); table.append(head);
    const body = node('tbody');
    for (const r of state.chart.resources.filter(r => r.resourceType === 'Observation' && !isClinicalFinding(r))) {
      const row = node('tr'), nameCell = node('td'), name = node('button', 'lab-name', concept(r.code) || 'Observation');
      name.addEventListener('click', () => openResource(resourceRef(r))); nameCell.append(name);
      if (r.status && r.status !== 'unknown') nameCell.append(node('p', ['entered-in-error','cancelled','preliminary'].includes(r.status) ? 'result-status attention' : 'result-status', resultStatus(r)));
      const refs = [...(r.referenceRange || []).map(x => x.text || [x.low && `${x.low.value} ${x.low.unit || ''}`, x.high && `${x.high.value} ${x.high.unit || ''}`].filter(Boolean).join(' – ')), ...(r.interpretation || []).map(concept)].filter(Boolean);
      row.append(nameCell, node('td', '', value(r)), node('td', 'reference', refs.join(' · ') || 'Not reported'), node('td', '', [relativeTime(r), r.effectiveDateTime || period(r.effectivePeriod), r.issued && `Issued: ${r.issued}`].filter(Boolean).join('\n') || 'Not reported')); body.append(row);
    }
    table.append(body); wrapper.append(table); container.append(wrapper);
  } else if (state.tab === 'imaging') {
    const reports = state.chart.resources.filter(r => r.resourceType === 'DiagnosticReport');
    for (const r of reports) {
      const wrap = node('section', 'chart-section'), heading = node('div', 'section-heading');
      heading.append(node('h3', '', concept(r.code) || 'Diagnostic report'), rawButton(r));
      wrap.append(heading, node('p', 'note-text', reportText(r, decoded(r))));
      for (const ref of r.result || []) wrap.append(referenceButton(ref));
      container.append(wrap);
    }
    if (!reports.length) container.append(node('p', 'muted', 'No reports available.'));
  } else if (state.tab === 'medications') {
    const meds = state.chart.resources.filter(r => ['MedicationRequest', 'MedicationAdministration', 'Medication', 'MedicationStatement'].includes(r.resourceType));
    for (const [label,types] of [['Medication history',['MedicationStatement']],['Prescriptions',['MedicationRequest']],['Administration records',['MedicationAdministration']],['Medication definitions',['Medication']]]) {
      const records = meds.filter(r => types.includes(r.resourceType));
      if (records.length) { container.append(node('h3','group-title',label)); for (const r of records) container.append(recordCard(r)); }
    }
    for (const r of docs.filter(r => r.description === 'Medication history')) container.append(section(r));
    if (!meds.length) container.append(node('p', 'muted', 'No medication list available. See clinical notes.'));
  } else {
    const mainTypes = ['Patient', 'Encounter', 'Condition', 'AllergyIntolerance', 'DocumentReference', 'Observation', 'DiagnosticReport', 'MedicationRequest', 'MedicationAdministration', 'Medication', 'MedicationStatement'];
    for (const r of state.chart.resources.filter(r => !mainTypes.includes(r.resourceType))) container.append(recordCard(r));
    if (!container.children.length) container.append(node('p', 'muted', 'No additional records.'));
  }
  document.querySelectorAll('[data-tab]').forEach(button => {
    const active = button.dataset.tab === state.tab;
    button.classList.toggle('active', active);
    if (active) button.setAttribute('aria-current', 'page'); else button.removeAttribute('aria-current');
  });
}
async function loadChart() {
  const request = ++state.chartRequest;
  const selected = state.status?.selected_case || null;
  state.chart = null;
  state.loadedCase = null;
  $('connection-state').textContent = 'Connecting to chart';
  $('patient-info').textContent = 'Loading details…';
  $('patient-name').textContent = 'Loading patient…';
  $('patient-details').disabled = true;
  $('encounter-info').textContent = 'Not loaded';
  $('allergy-info').textContent = 'Not loaded';
  $('resource-count').textContent = '— records';
  $('note-count').textContent = '';
  $('lab-count').textContent = '';
  $('snapshot-scope').hidden = true;
  $('answer-panel').hidden = true;
  $('chart-content').replaceChildren(node('p', 'muted', 'Loading chart…'));
  updateControls();
  try {
    const chart = await api('/api/chart' + (selected ? `?case_id=${encodeURIComponent(selected)}` : ''));
    if (request !== state.chartRequest) return;
    state.chart = chart;
    state.loadedCase = selected;
    $('connection-state').textContent = 'Connected'; $('connection-state').classList.remove('offline');
    const docs = state.chart.resources.filter(r => r.resourceType === 'DocumentReference');
    const patient = state.chart.resources.find(r => r.resourceType === 'Patient');
    $('patient-details').disabled = !patient;
    const name = patient?.name?.find(n => n.use === 'official') || patient?.name?.[0];
    $('patient-name').textContent = state.status?.cases?.find(c => c.id === selected)?.label || name?.text || [...(name?.given || []),name?.family].filter(Boolean).join(' ') || 'Case patient';
    $('patient-info').textContent = patientDetails(chart.resources, chart.decoded_attachments).banner || (patient?.birthDate ? `Born ${patient.birthDate}` : 'Demographics not recorded');
    const scope = state.chart.snapshot_info || {};
    const encounters = state.chart.resources.filter(r => r.resourceType === 'Encounter');
    const cutoff = encounters[0]?.extension?.find(e => e.url === 'https://clinical-agent-sim.invalid/fhir/StructureDefinition/cutoff-hour')?.valueDecimal;
    const hasCutoff = Number.isFinite(cutoff);
    $('encounter-label').textContent = hasCutoff ? 'Admission' : 'Visit';
    $('encounter-tab-label').textContent = hasCutoff ? 'Admission' : 'Visits';
    $('encounter-info').textContent = hasCutoff ? `Admission +${cutoff} hours` : encounters.length === 1 ? (encounters[0].period?.start?.slice(0,10) || 'Date not recorded') : encounters.length ? `${encounters.length} encounters` : 'Date not available';
    $('encounter-detail').textContent = hasCutoff ? 'Chart through this time' : 'Recorded visit date';
    const allergies = state.chart.resources.filter(r => r.resourceType === 'AllergyIntolerance');
    $('allergy-info').textContent = allergies.length ? allergies.map(r => [concept(r.code) || 'Allergy record',concept(r.clinicalStatus),concept(r.verificationStatus)].filter(Boolean).join(' — ')).join(' · ') : 'Not available';
    $('allergy-detail').textContent = allergies.length ? 'Recorded allergies' : 'Review clinical notes';
    $('snapshot-scope').hidden = !scope.temporal_policy;
    $('snapshot-scope').textContent = [scope.temporal_policy, scope.task_policy].filter(Boolean).join(' ');
    $('resource-count').textContent = `${state.chart.resources.length + (patient ? 0 : 1)} records`;
    $('note-count').textContent = docs.filter(r => !['Demographics','Chart scope and provenance'].includes(r.description)).length;
    $('lab-count').textContent = state.chart.resources.filter(r => r.resourceType === 'Observation' && !isClinicalFinding(r)).length;
    renderChart(); error('');
  } catch (e) {
    if (request !== state.chartRequest) return;
    state.chart = null; $('connection-state').textContent = 'Chart unavailable'; $('connection-state').classList.add('offline');
    $('patient-info').textContent = 'Chart not verified';
    $('patient-name').textContent = 'Chart unavailable';
    $('patient-details').disabled = true;
    $('encounter-info').textContent = 'Not loaded';
    $('allergy-info').textContent = 'Not loaded';
    $('chart-content').replaceChildren(node('p', 'muted', 'Chart could not be loaded completely. Resolve the reported issue and refresh.'));
    error(e.message);
  }
  updateControls();
}
function updateControls() {
  const configured = state.status?.model.configured || false;
  $('key-panel').hidden = configured; $('key-ready').hidden = !configured;
  $('run-button').disabled = !configured || !state.chart || !!state.active || speech.phase !== 'idle';
  $('run-button').textContent = state.active ? 'Working…' : 'Send question';
  $('check-button').disabled = !state.chart || !!state.active;
  $('forget-key').disabled = !!state.active;
  $('task').disabled = !!state.active; $('question').disabled = !!state.active;
  $('case-select').disabled = !!state.active || state.switching;
  $('record-question').disabled = !speechSupported || !configured || !state.chart || !!state.active || ['permission','transcribing'].includes(speech.phase);
  $('record-question').textContent = speech.phase === 'recording' ? 'Stop and transcribe' : 'Record question';
  $('cancel-recording').hidden = speech.phase === 'idle';
  $('use-transcript').disabled = !!state.active || !state.chart;
  $('read-answer').disabled = !state.answer || !ClinicalSpeech.localVoice(window.speechSynthesis);
  $('run-progress').hidden = !state.active;
  $('run-help').textContent = configured ? 'Sends your question and retrieved chart records to ' + new URL(state.status.model.base_url).hostname + '.' : 'Connect the assistant to ask a question.';
}
async function loadStatus() {
  state.status = await api('/api/status');
  const {limits, model, renderer = 'raw_fhir'} = state.status;
  $('projection').hidden = !state.status.renderer;
  $('model-name').textContent = model.model;
  $('action-limit').textContent = limits.actions + ' retrieval actions';
  $('answer-limit').textContent = limits.final_tokens.toLocaleString() + '-token final answer';
  $('context-limit').textContent = 'Context allowance ' + limits.context + ' · ' + renderer + ' · ' + limits.wall_seconds + ' s.';
  const cohort = state.status.cases || [];
  $('cohort-picker').hidden = !cohort.length;
  $('case-select').replaceChildren(...cohort.map(c => {const option = node('option', '', c.label); option.value = c.id; return option;}));
  $('case-select').value = state.status.selected_case || '';
  for (const option of $('task').options) option.disabled = !state.status.questions[option.value];
  if (!$('question').value) {
    $('task').value = state.status.default_task || 'differential';
    $('question').value = state.status.questions[$('task').value];
  }
  if (state.status.active_run && !state.active) watchRun(state.status.active_run);
  else if (!state.active && state.status.runs.length && !$('run-id').textContent) watchRun(state.status.runs[0].id);
  updateControls();
}
function details(title, value, className = '') {
  const element = node('details', className), summary = node('summary', '', title), pre = node('pre');
  element.append(summary, pre);
  element.addEventListener('toggle', () => { if (element.open && !pre.textContent) pre.textContent = typeof value === 'string' ? value : JSON.stringify(value, null, 2); });
  return element;
}
function addEvent(event) {
  const activity = $('activity');
  if (event.kind === 'started') {
    activity.replaceChildren();
    activity.append(node('div', 'event-meta', event.mode === 'agent' ? event.model.model + ' · fresh chart-retrieval session' : 'Scripted API check · no model call'));
  } else if (event.kind === 'tool_result') {
    const resources = event.result.fhir?.entry?.filter(x => x.resource).length;
    const title = `${event.name}${event.arguments?.resource_type ? ' · ' + event.arguments.resource_type : ''}`;
    const entry = details(event.action ? 'Attempt ' + event.action + ' · ' + title : title,
      {arguments: event.arguments, evidence: event.resources, response: event.result}, 'activity-event');
    const description = event.result.tool_error ? event.result.tool_error : `HTTP ${event.result.http_status}${resources !== undefined ? ' · ' + resources + ' records' : ''}`;
    entry.append(node('div', 'event-meta', description)); activity.append(entry);
  } else if (event.kind === 'tool_failure') {
    activity.append(node('div', 'event-meta', 'Read ' + event.action + ' failed. No observation was prepared.'));
  } else if (event.kind === 'observation') {
    let content = event.observation.content;
    try { content = JSON.parse(content); } catch { /* limitation notice */ }
    activity.append(details(event.withheld ? 'Withheld · limitation notice' : 'Prepared for the next turn', content, 'activity-event'));
  } else if (event.kind === 'context_growth') {
    activity.append(node('div', 'event-meta', 'Context capacity expanded to ' + event.capacity.toLocaleString() + '.'));
  } else if (event.kind === 'context_response_withheld') {
    activity.append(node('div', 'event-meta', 'A response exceeded the context budget and was not delivered to the model.'));
  } else if (event.kind === 'model_request' || event.kind === 'model_response') {
    if (event.kind === 'model_response' && event.observation_actions?.length) {
      activity.append(node('div', 'event-meta', 'Model call ' + event.call +
        ' returned · included messages from attempts ' + event.observation_actions.join(', ')));
    }
    $('model-exchanges').append(details(`${event.kind === 'model_request' ? 'Request' : 'Response'} ${event.call}${event.final ? ' · final answer' : ''}`, event.payload || event.response));
    $('run-status').textContent = event.kind === 'model_request' ? `Model call ${event.call}` : 'Retrieving evidence';
  }
}
function showAnswer(result) {
  $('answer-panel').hidden = false;
  const isCheck = result.mode === 'connection_check';
  $('answer-title').textContent = result.error ? 'Run stopped' : isCheck ? 'Connection check' : 'Answer';
  state.answer = result.answer || result.error || 'No answer returned.';
  $('answer').replaceChildren();
  // Render untrusted output as text; link only citations matching loaded resources.
  const pattern = /\[([A-Z][A-Za-z]+\/[A-Za-z0-9.-]+(?:\/_history\/[A-Za-z0-9.-]+)?)\]/g;
  let end = 0;
  for (const match of state.answer.matchAll(pattern)) {
    $('answer').append(document.createTextNode(state.answer.slice(end, match.index)));
    const known = citationTarget(match[1], state.chart?.resources || []);
    if (known) {
      const button = node('button', 'citation', `${match[1].split('/')[0]} · ${match[1].split('/')[1].slice(0,8)}`);
      button.title = match[1]; button.addEventListener('click', () => openResource(resourceRef(known))); $('answer').append(button);
    } else $('answer').append(document.createTextNode(match[0]));
    end = match.index + match[0].length;
  }
  $('answer').append(document.createTextNode(state.answer.slice(end)));
  $('answer-note').textContent = isCheck ? 'Connection check only; no clinical answer generated.' : result.tool_budget_exhausted ? 'Search limit reached. Some chart records may not have been reviewed.' : '';
  $('answer-note').hidden = !$('answer-note').textContent;
  $('run-status').textContent = result.status.replaceAll('_', ' ');
}
function watchRun(id) {
  clearTimeout(state.timer); state.active = id; state.cursor = 0;
  $('activity').replaceChildren(node('div', 'event-meta', 'Starting…'));
  $('model-exchanges').replaceChildren(); $('answer-panel').hidden = true;
  $('run-id').textContent = `Run ${id}`; $('run-status').textContent = 'Running'; updateControls();
  poll();
}
async function poll() {
  const id = state.active;
  if (!id) return;
  try {
    const data = await api(`/api/runs/${id}?after=${state.cursor}`);
    if (state.active !== id) return;
    data.events.forEach(addEvent); state.cursor = data.cursor;
    if (data.result) {
      showAnswer(data.result); state.active = null; updateControls();
    } else state.timer = setTimeout(poll, 1000);
  } catch (e) {
    error(e.message); $('run-status').textContent = 'Connection lost — retrying'; state.timer = setTimeout(poll, 3000);
  }
}
async function startRun(mode) {
  if (speech.phase !== 'idle') return;
  window.speechSynthesis?.cancel();
  error('');
  try { const data = await api('/api/runs', {mode, question: $('question').value, case_id: state.loadedCase}); watchRun(data.run_id); }
  catch (e) { error(e.message); }
}
$('key-form').addEventListener('submit', async (event) => {
  event.preventDefault(); const key = $('api-key').value; $('api-key').value = ''; $('key-error').hidden = true;
  try { const model = await api('/api/model', {api_key: key}); state.status.model = model; updateControls(); }
  catch (e) { $('key-error').textContent = e.message; $('key-error').hidden = false; }
});
$('forget-key').addEventListener('click', async () => { try { state.status.model = await api('/api/model/forget', {}); updateControls(); } catch(e) { error(e.message); } });
$('task').addEventListener('change', () => { $('question').value = state.status.questions[$('task').value]; });
$('question-form').addEventListener('submit', e => { e.preventDefault(); startRun('agent'); });
$('check-button').addEventListener('click', () => startRun('connection_check'));
$('refresh').addEventListener('click', loadChart);
async function switchCase(selected) {
  if (state.active || state.switching) return;
  resetSpeech();
  state.switching = true; state.chart = null; state.loadedCase = null; ++state.chartRequest;
  clearTimeout(state.timer); state.answer = ''; $('answer-panel').hidden = true;
  $('activity').replaceChildren(); $('model-exchanges').replaceChildren(); $('run-id').textContent = ''; $('run-status').textContent = 'Ready';
  $('chart-content').replaceChildren(node('p','muted','Loading selected chart…')); updateControls();
  try {
    await api('/api/case', {case_id:selected});
    state.tab = 'overview';
    await loadStatus(); await loadChart();
  } catch(e) {
    error(e.message);
    await loadStatus(); await loadChart();
  } finally { state.switching = false; updateControls(); }
}
$('case-select').addEventListener('change', () => switchCase($('case-select').value));
function setAssistantOpen(open) {
  if (!open) resetSpeech();
  $('assistant-panel').hidden = !open;
  $('toggle-assistant').setAttribute('aria-expanded', String(open));
  if (open) $('close-assistant').focus();
  else $('toggle-assistant').focus();
}
$('toggle-assistant').addEventListener('click', () => setAssistantOpen($('assistant-panel').hidden));
$('close-assistant').addEventListener('click', () => setAssistantOpen(false));
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && !$('assistant-panel').hidden && !$('resource-dialog').open && !$('chart-details-dialog').open) setAssistantOpen(false);
});
$('patient-details').addEventListener('click', () => { if (state.chart) { state.tab = 'patient'; renderChart(); } });
$('chart-details').addEventListener('click', () => {
  const provenance = $('chart-provenance'); provenance.replaceChildren();
  for (const r of state.chart?.resources || []) if (r.resourceType === 'DocumentReference' && r.description === 'Chart scope and provenance') provenance.append(documentCard(r));
  $('chart-details-dialog').showModal();
});
$('close-chart-details').addEventListener('click', () => $('chart-details-dialog').close());
$('close-resource').addEventListener('click', () => $('resource-dialog').close());
$('copy-answer').addEventListener('click', async () => { try { await navigator.clipboard.writeText(state.answer); $('copy-answer').textContent = 'Copied'; setTimeout(() => $('copy-answer').textContent = 'Copy', 1500); } catch { error('Copy unavailable. Select the answer text to copy it.'); } });
document.querySelectorAll('[data-tab]').forEach(button => button.addEventListener('click', () => { state.tab = button.dataset.tab; renderChart(); }));
const speechSupported = !!(navigator.mediaDevices?.getUserMedia && window.MediaRecorder);
const speech = new ClinicalSpeech.Recorder({mediaDevices:navigator.mediaDevices,MediaRecorder:window.MediaRecorder,
  upload:ClinicalSpeech.upload,
  onState:(_,message) => { $('voice-status').textContent = message; updateControls(); },
  onTranscript:text => { $('transcript').value=text; $('transcript-panel').hidden=false; $('transcript').focus(); }
});
function resetSpeech() {
  speech.cancel(); $('transcript').value=''; $('transcript-panel').hidden=true;
  window.speechSynthesis?.cancel(); $('read-answer').textContent='Read aloud';
}
$('record-question').addEventListener('click', () => {
  if (speech.phase === 'recording') speech.stop();
  else { $('transcript-panel').hidden=true; $('transcript').value=''; window.speechSynthesis?.cancel(); speech.start(); }
});
$('cancel-recording').addEventListener('click', () => speech.cancel());
$('discard-transcript').addEventListener('click', resetSpeech);
$('use-transcript').addEventListener('click', () => {
  const text=$('transcript').value.trim();
  if (!text || state.active || !state.chart) return;
  $('question').value=text; $('transcript-panel').hidden=true; $('transcript').value='';
  $('voice-status').textContent='Question ready. Edit if needed, then select Send question.';
  $('question').focus();
});
$('read-answer').addEventListener('click', () => {
  const synth=window.speechSynthesis;
  if (synth.speaking) { synth.cancel(); $('read-answer').textContent='Read aloud'; return; }
  const voice=ClinicalSpeech.localVoice(synth); if (!voice || !state.answer) return;
  const utterance=new SpeechSynthesisUtterance(state.answer); utterance.voice=voice;
  utterance.onend=utterance.onerror=() => { $('read-answer').textContent='Read aloud'; };
  synth.speak(utterance); $('read-answer').textContent='Stop reading';
});
window.speechSynthesis?.addEventListener('voiceschanged',updateControls);
window.addEventListener('pagehide',resetSpeech);
if (!speechSupported) $('voice-status').textContent='Microphone recording is unavailable in this browser. Type your question instead.';
loadStatus().then(loadChart).catch(e => error(e.message));

}
