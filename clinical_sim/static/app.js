/* Deterministic chart presentation. No clinical inference or unit conversion. */
const ChartFormat = (() => {
  const ext = 'https://clinical-agent-sim.invalid/fhir/StructureDefinition/';
  function concept(c) { return c?.text || c?.coding?.map(x => x.display || x.code).filter(Boolean).join(' · ') || ''; }
  function period(p) { return [p?.start, p?.end].filter(Boolean).join(' → '); }
  function relativeTime(r) {
    const prefix = 'https://clinical-agent-sim.invalid/fhir/StructureDefinition/';
    const get = name => r.extension?.find(e => e.url === prefix + name)?.valueDecimal;
    const observed = get('observed-hour'), available = get('available-hour');
    const hour = value => `${value >= 0 ? '+' : ''}${Number(value.toFixed(3))} h`;
    const administration = r.resourceType === 'MedicationAdministration';
    return [observed !== undefined && `${administration ? 'Event' : 'Observed'}: admission ${hour(observed)}`,
      available !== undefined && `${administration ? 'Documented' : 'Recorded'}: admission ${hour(available)}`].filter(Boolean).join('\n');
  }
  function quantity(q) {
    if (!q) return '';
    return `${q.comparator || ''}${q.value ?? '[value missing]'} ${q.unit || q.code || ''}`.trim();
  }
  function range(r) { return `${r.low ? quantity(r.low) : '[lower bound missing]'} – ${r.high ? quantity(r.high) : '[upper bound missing]'}`; }
  function ratio(r) { return `${quantity(r.numerator) || '[numerator missing]'} / ${quantity(r.denominator) || '[denominator missing]'}`; }
  function value(r, context = {}) {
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
    const units = context.units || (r.extension || []).filter(e => e.url === ext+'source-unit').map(e => e.valueString).filter(Boolean);
    if (primary && units.length && !r.valueQuantity) {
      primary += units.length === 1 ? ' '+units[0] : ' (conflicting source units: '+units.join(', ')+')';
    }
    const populated = Object.keys(r).filter(k => k.startsWith('value') && r[k] !== undefined);
    if (!primary && populated.length) primary = `Value recorded as ${populated.join(', ')}; inspect FHIR for full details`;
    const components = (r.component || []).map(x => `${concept(x.code) || 'Component'}: ${value(x)}${x.interpretation?.length ? ' [' + x.interpretation.map(concept).join(', ') + ']' : ''}`);
    return [primary, ...components].filter(Boolean).join('\n') || concept(r.dataAbsentReason) || (r.hasMember?.length ? 'Panel' : 'Not reported');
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
  function clockLines(context) {
    return [context.clock_basis === 'deidentified-wall-clock' && 'Deidentified wall clock. Offset is synthetic.',
      context.stored_clock && `Stored (documentation proxy): ${context.stored_clock}`].filter(Boolean);
  }
  function recordLines(r, {includeOffsets = true, context = {}} = {}) {
    const prohibited = r.doNotPerform ?? context.do_not_perform;
    const lines = [r.resourceType, prohibited === true && 'Do not perform this order',
      prohibited === false && 'Do not perform flag: false',
      r.status && `Status: ${r.status}`, r.intent && `Intent: ${r.intent}`,
      concept(r.clinicalStatus) && `Clinical status: ${concept(r.clinicalStatus)}`,
      concept(r.verificationStatus) && `Verification: ${concept(r.verificationStatus)}`,
      r.criticality && `Criticality: ${r.criticality}`, period(r.period), r.onsetDateTime && `Onset: ${r.onsetDateTime}`,
      r.abatementDateTime && `Abatement: ${r.abatementDateTime}`, r.authoredOn && `Authored: ${r.authoredOn}`,
      (r.effectiveDateTime || period(r.effectivePeriod)) && `Effective: ${r.effectiveDateTime || period(r.effectivePeriod)}`,
      ...[].concat(r.statusReason || []).map(x => `Status reason: ${concept(x)}`),
      ...(r.dosageInstruction || []).flatMap(dosage), ...(r.dosage ? dosage(r.dosage) : []),
      includeOffsets && relativeTime(r),
      ...clockLines(context),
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
  function admissionDetails(r, context = {}) {
    const cutoff = r.extension?.find(e => e.url === 'https://clinical-agent-sim.invalid/fhir/StructureDefinition/cutoff-hour')?.valueDecimal;
    const rows = [['Admission type', (r.type || []).map(concept).filter(Boolean).join(' · ') || 'Not recorded'],
      ['Admitted', r.period?.start || 'Date not recorded'], ['Discharged', r.period?.end || 'Not recorded']];
    if (r.status && r.status !== 'unknown') rows.push(['Visit status', r.status]);
    if (context.clock_basis === 'deidentified-wall-clock') rows.push(['Clock basis','Deidentified wall clock. Offset is synthetic.']);
    if (Number.isFinite(cutoff)) rows.push(['Chart available through', `${cutoff} hours after admission`]);
    if (r.serviceProvider?.display) rows.push(['Organisation', r.serviceProvider.display]);
    for (const location of r.location || []) if (location.location?.display) rows.push(['Location', location.location.display]);
    return rows;
  }
  function isClinicalFinding(r) {
    return r.resourceType === 'Observation' && r.category?.some(category => category.coding?.some(c =>
      c.system === 'http://terminology.hl7.org/CodeSystem/observation-category' && ['survey','exam','social-history'].includes(c.code)));
  }
  // Older running servers may still lack the shared section index.
  function legacySection(r) {
    switch (r.resourceType) {
      case 'Patient': return 'patient';
      case 'Encounter': return 'encounters';
      case 'Observation': return isClinicalFinding(r) ? 'findings' : 'results';
      case 'Condition': case 'AllergyIntolerance': return 'problems';
      case 'Medication': case 'MedicationRequest': case 'MedicationAdministration': case 'MedicationStatement': return 'medications';
      case 'DiagnosticReport': return 'imaging';
      case 'DocumentReference':
        if (r.description === 'Demographics') return 'patient';
        return r.description === 'Chart scope and provenance' ? 'other' : 'notes';
      default: return 'other';
    }
  }

  const sections = {patient:'Patient details', encounters:'Visits', findings:'Clinical findings',
    problems:'Problems & allergies', medications:'Medications', results:'Results',
    imaging:'Reports', notes:'Documentation', other:'Other records'};
  function resourceRef(r) { return `${r.resourceType}/${r.id}`; }
  function title(r) {
    return r.description || concept(r.code) || concept(r.type?.[0] || r.type)
      || r.content?.[0]?.attachment?.title || r.resourceType;
  }
  function referenceDetails(r) {
    const sourceRanges = r.referenceRange || [];
    const qualified = sourceRanges.length > 1 || sourceRanges.some(range =>
      Object.keys(range).some(key => !['low','high','text','id'].includes(key)));
    const ranges = qualified ? ['Multiple or qualified reference ranges. Open the source FHIR record for details.']
      : sourceRanges.map(x => [x.text, x.low && `Lower ${quantity(x.low)}`,
        x.high && `Upper ${quantity(x.high)}`].filter(Boolean).join(', '));
    const flags = (r.interpretation || []).map(concept);
    const notes = (r.note || []).map(n => n.text).filter(text => text?.startsWith('Source flag:'));
    return [...ranges, ...flags, ...notes].filter(Boolean).join('\n');
  }
  function observedTime(r, context = {}) {
    return [relativeTime(r), r.effectiveDateTime || r.effectiveInstant || period(r.effectivePeriod),
      r.issued && `Issued: ${r.issued}`, ...clockLines(context), timeAssurance(r)].filter(Boolean).join('\n');
  }
  function timeAssurance(r) {
    return r.extension?.find(e => e.url === 'https://clinical-agent-sim.invalid/fhir/StructureDefinition/time-assurance')?.valueString;
  }
  // Sort only comparable observation times. Never substitute issue, documentation,
  // or retrieval time, and keep untimed observations together at the end.
  function observationOrder(records) {
    const scales = new Set();
    const rows = records.map(r => {
      const iso = r.effectiveDateTime || r.effectiveInstant || r.effectivePeriod?.start;
      // Date.parse drops sub-millisecond precision. Compare the exact fractional
      // digits separately after normalising the whole second and zone offset.
      const match = iso?.match(/^(.*T\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)$/);
      const second = match && Date.parse(match[1]+match[3]);
      if (Number.isFinite(second)) {
        const basis = r.extension?.find(e => e.url === ext+'clock-basis')?.valueCode;
        scales.add('calendar:'+(basis || 'recorded'));
        return {r, time:second, fraction:(match[2] || '').replace(/0+$/, '')};
      }
      const offsets = [...(r.extension || []), ...(r.effectivePeriod?.extension || [])]
        .filter(e => e.url === ext+'observed-hour' && Number.isFinite(e.valueDecimal)).map(e => e.valueDecimal);
      const hour = offsets[0];
      if (new Set(offsets).size === 1) {
        const visit = r.encounter?.reference;
        scales.add(visit ? 'relative:'+visit : null);
        return {r, time:hour};
      }
      return {r, time:-Infinity};
    });
    if (scales.size !== 1 || scales.has(null)) return null;
    return rows.sort((a,b) => {
      if (a.time !== b.time) return b.time - a.time;
      return a.fraction === b.fraction ? 0 : a.fraction < b.fraction ? 1 : -1;
    }).map(row => row.r);
  }
  function encounterScope(chart) {
    const visits = chart.resources.filter(r => r.resourceType === 'Encounter');
    const target = chart.snapshot_info?.encounter_reference;
    const visit = target ? visits.find(r => resourceRef(r) === target) : visits.length === 1 ? visits[0] : undefined;
    const cutoff = visit?.extension?.find(e => e.url === ext+'cutoff-hour')?.valueDecimal;
    return {visits, target, visit, cutoff};
  }
  function visitReference(r) {
    return r.resourceType === 'Encounter' ? resourceRef(r) : r.encounter?.reference || r.context?.reference;
  }
  function presentationGroups(index, scope) {
    const entries = viewEntries(index,'presentation');
    const shown = scope.target ? entries.filter(e => visitReference(e.r) === scope.target) : entries.slice(0,3);
    const included = new Set(shown);
    return {shown, remaining:entries.filter(e => !included.has(e))};
  }
  function scopeNotice(scope) {
    return [...new Set([scope.temporal_policy, scope.clock_policy, scope.coverage_policy, scope.documentation_policy,
      scope.ed_unit_policy, scope.task_policy].filter(s => typeof s === 'string' && s.trim()))].join(' ');
  }
  // Build from visible fields once per successful chart load. Never index raw JSON,
  // encoded attachments, hidden construction fields, or another patient's chart.
  function chartIndex(chart) {
    const resources = new Map(chart.resources.map(r => [resourceRef(r), r]));
    // A view is another way to inspect a source, never an independent record.
    const views = new Map();
    const viewNames = ['presentation','documentation','medication_administration'];
    for (const name of [...viewNames,'recent_documents','medication_review','medication_events','lab_trends']) {
      const directory = viewNames.includes(name) ? chart.views : chart.operations;
      for (const [position,row] of (directory?.[name] || []).entries()) {
        const source = resources.get(row.ref);
        if (!source || (row.version != null && row.version !== source.meta?.versionId)) continue;
        if (row.medication_source) {
          const {ref, version} = row.medication_source;
          const target = resources.get(ref);
          if (target?.resourceType !== 'Medication' || source.medicationReference?.reference !== ref ||
              (version != null && version !== target.meta?.versionId)) continue;
        }
        if (!views.has(row.ref)) views.set(row.ref,{});
        views.get(row.ref)[name] = {...row, position};
      }
    }
    // The preview must point to the same version-checked event the user can open.
    // Search only that event, so a missing or stale preview cannot create a hit.
    for (const {medication_review:order} of views.values()) {
      if (!order?.preview) continue;
      const event = views.get(order.preview.ref)?.medication_events;
      order.preview = event && event.order_ref === order.ref && event.version === order.preview.version ? event : null;
    }
    const attachments = new Map();
    for (const a of chart.decoded_attachments || []) {
      const texts = attachments.get(a.resource) || [];
      texts.push(a.text);
      attachments.set(a.resource, texts);
    }
    return chart.resources.map(r => {
      const ref = resourceRef(r);
      const metadata = chart.record_context?.[ref];
      const context = metadata && metadata.version === r.meta?.versionId ? metadata : {};
      const section = chart.sections?.[ref] || legacySection(r);
      const shared = views.get(ref) || {};
      const medication = shared.medication_events || shared.medication_administration || shared.medication_review;
      // A rejected projection must never be rebuilt from a different target version.
      // Direct lookup is only for resource types without a shared projection, or legacy charts.
      const hasMedicationProjection = (r.resourceType === 'MedicationAdministration' ||
          r.resourceType === 'MedicationRequest') && (chart.operations || chart.views);
      const med = hasMedicationProjection ? null : resources.get(r.medicationReference?.reference);
      const label = medication?.title || concept(r.medicationCodeableConcept) ||
        (med?.resourceType === 'Medication' && concept(med.code)) || r.medicationReference?.display || title(r);
      // Keep the view's explicit distinction between event and documentation clocks.
      const sourceRows = viewNames.map(name => shared[name]).filter(Boolean);
      if (medication && !sourceRows.includes(medication)) {
        // Directory counts and inferred link absence describe the index, not this source.
        const fields = medication.fields.filter(f => !['Linked events','Order link'].includes(f.label));
        sourceRows.push({...medication,fields});
      }
      const hasOffsets = sourceRows.some(row => row.fields.some(f => f.label.endsWith(' offset')));
      const lines = recordLines(r,{includeOffsets:!hasOffsets,context}).slice(1).filter(line => line !== 'Status: unknown');
      const text = (attachments.get(ref) || []).join('\n\n');
      if (r.resourceType === 'Observation') {
        lines.unshift(value(r,context), referenceDetails(r), r.issued && `Issued: ${r.issued}`, r.effectiveInstant);
      } else if (r.resourceType === 'DocumentReference') {
        lines.push(r.date, ...(r.author || []).map(a => a.display), text);
      } else if (r.resourceType === 'DiagnosticReport') {
        lines.push(reportText(r, text));
      } else if (r.resourceType === 'Patient') {
        const info = patientDetails(chart.resources, chart.decoded_attachments);
        lines.push(...[...info.rows, ...info.identifiers, ...info.contact].map(row => row.join(': ')));
      } else if (r.resourceType === 'Encounter') {
        lines.push(...admissionDetails(r).map(row => row.join(': ')));
      }
      const descriptions = sourceRows.flatMap(row =>
        [row.title !== label && row.title, row.status && `Status: ${row.status}`, ...row.fields.map(f => `${f.label}: ${f.value}`)]);
      const detail = [...new Set([...descriptions,...lines].filter(Boolean))].join('\n');
      return {r, ref, section, label, detail, shared, context};
    });
  }
  function panelLinks(row, byRef) {
    const panel = row?.panel_members;
    if (!panel) return [];
    if (panel.version !== '1') return [{label:'Unsupported panel format. Inspect source.'}];
    return panel.items.map(({ref, unavailable}) => {
      const target = byRef.get(ref);
      if (!target || target.r.resourceType !== 'Observation')
        return {label:unavailable || 'Observation unavailable in this chart'};
      return {ref, label:target.label + ' (' + ref + ')' + (target.r.status ? ' · ' + target.r.status : '')};
    });
  }
  function viewEntries(index, name) {
    return index.filter(e => e.shared[name]).sort((a,b) => a.shared[name].position - b.shared[name].position);
  }
  function documents(index) {
    const docs = viewEntries(index,'documentation');
    // Keep original notes accessible even on servers without the view index.
    const fallback = docs.concat(index.filter(e => e.section === 'notes' && !e.shared.documentation));
    return viewEntries(index,'recent_documents').concat(fallback.filter(e => !e.shared.recent_documents));
  }
  function filterRows(entries, name, query) {
    // Match common clinical case folds used by the gateway, including both micro signs.
    const fold = text => text.toLowerCase().replaceAll('µ','μ').replaceAll('ß','ss').replaceAll('ς','σ');
    const term = fold(query.trim());
    if (!term) return entries;
    return entries.filter(entry => {
      const row = entry.shared[name];
      if (!row) return fold(entry.label).includes(term);
      return [row,row.preview].filter(Boolean)
        .flatMap(item => [item.title, item.status, ...item.fields.flatMap(f => [f.label,f.value])])
        .some(text => text && fold(text).includes(term));
    });
  }
  function medicationGroups(index) {
    const groups = [
      ['MedicationAdministration','Administration records'],
      ['MedicationRequest','Orders'],
      ['MedicationStatement','Medication history'],
      ['Medication','Definitions']
    ];
    return groups.map(([type,label]) => ({
      type, label, entries:index.filter(e => e.r.resourceType === type)
        .sort((a,b) => (a.shared.medication_administration?.position ?? Infinity)
          - (b.shared.medication_administration?.position ?? Infinity))
    }));
  }
  function medicationDirectory(index) {
    const review = viewEntries(index,'medication_review');
    const events = viewEntries(index,'medication_events');
    const linked = new Map();
    const unlinked = review.filter(e => e.r.resourceType === 'MedicationAdministration');
    for (const entry of events) {
      const ref = entry.shared.medication_events.order_ref;
      if (!ref) continue;
      if (!linked.has(ref)) linked.set(ref,[]);
      linked.get(ref).push(entry);
    }
    const groups = medicationGroups(index);
    const orders = review.filter(e => e.r.resourceType === 'MedicationRequest');
    const current = events.length || orders.some(e => 'linked_count' in e.shared.medication_review);
    if (!current) {
      if (review.length) groups.unshift({type:'medication_review',label:'Order review',entries:review});
      return {groups,linked,current:false};
    }
    // Preserve access to raw records if any shared row was absent or failed version checks.
    const tabs = [];
    if (orders.length) tabs.push({type:'medication_review',label:'Orders',entries:orders});
    if (unlinked.length) tabs.push({type:'unlinked',label:'Without linked order',entries:unlinked});
    if (events.length) tabs.push({type:'medication_events',label:'All events',entries:events});
    for (const group of groups) {
      if (group.type === 'MedicationRequest' && group.entries.length === orders.length) continue;
      if (group.type === 'MedicationAdministration' && group.entries.length === events.length) continue;
      if (group.type === 'MedicationRequest') group.label = 'Source orders';
      if (group.entries.length) tabs.push(group);
    }
    return {groups:tabs,linked,current:true};
  }
  function pageRows(rows, offset, size = 10) {
    const start = Math.min(Math.max(0,offset),Math.max(0,Math.floor((rows.length-1)/size)*size));
    const end = Math.min(start+size,rows.length);
    return {rows:rows.slice(start,end), start, end, total:rows.length,
      previous:start ? Math.max(0,start-size) : null, next:end < rows.length ? end : null};
  }
  function searchChart(index, query) {
    const term = query.trim().toLowerCase().replace(/\s+/g, ' ');
    if (!term) return [];
    const hits = [];
    for (const entry of index) {
      const text = entry.detail.replace(/\s+/g, ' ');
      const pos = text.toLowerCase().indexOf(term);
      if (pos < 0 && !entry.label.toLowerCase().includes(term)) continue;
      const from = Math.max(0, pos - 55), to = Math.max(150, pos + term.length + 75);
      hits.push({...entry, snippet:(from ? '…' : '') + text.slice(from,to) + (to < text.length ? '…' : '')});
    }
    return hits;
  }
  function patientMatches(cases, query) {
    const term = query.trim().toLowerCase();
    return cases.filter(c => c.label.toLowerCase().includes(term));
  }
  function citationLabel(status) {
    return ({initial:'Initial chart context', retrieved:'Retrieved this turn', carried:'From earlier chart evidence',
      directory_only:'Document listing only, content not retrieved', view_only:'Chart excerpt, open original',
      earlier_only:'Earlier evidence only, absent from answer context', chart_only:'Chart only', wrong_version:'Different chart version', unresolved:'Unmatched citation',
      unknown:'Evidence access unknown'})[status] || 'Evidence access unknown';
  }
  function viewActivity(event) {
    if (!['clinical_view','chart_review','presentation','observation_search'].includes(event.name)) return null;
    const label = ({presentation:'Presentation', documentation:'Document directory', observation_search:'Observation history',
      medication_administration:'Administration records', recent_documents:'Recent documents',
      medication_review:'Order review', medication_events:'Administration events', lab_trends:'Laboratory trends'})[event.arguments?.view || event.name] || 'Chart view';
    const page = event.result?.view;
    if (!page) return {label, detail:'Unavailable'};
    const count = page.rows.length;
    const more = page.next_offset != null ? ' · more available' : '';
    return {label, detail:`${count} of ${page.total} rows${more}`};
  }
  return {concept, period, value, recordLines, resultStatus, reportText, citationTarget, relativeTime,
    encounterScope, visitReference, presentationGroups, scopeNotice,
    patientDetails, admissionDetails, isClinicalFinding, sections, resourceRef, title, referenceDetails,
    observedTime, observationOrder, timeAssurance, chartIndex, viewEntries, documents, medicationGroups,
    searchChart, filterRows, patientMatches, citationLabel, viewActivity, panelLinks, medicationDirectory, pageRows};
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
const state = {chart: null, index: [], byRef: new Map(), status: null, tab: 'overview', active: null, cursor: 0, answer: '', timer: null, chartRequest: 0, loadedCase: null, switching: false, submitting: false};
const node = (tag, className, text) => { const e = document.createElement(tag); if (className) e.className = className; if (text !== undefined) e.textContent = text; return e; };

async function api(path, body) {
  const options = body === undefined ? {} : {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Clinical-Workspace': '1'}, body: JSON.stringify(body)};
  const response = await fetch(path, {...options, cache: 'no-store'});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
  return data;
}
function error(message) { $('global-error').textContent = message; $('global-error').hidden = !message; }
function decoded(r) { return state.chart.decoded_attachments.filter(x => x.resource === resourceRef(r)).map(x => x.text).join('\n\n'); }
function bodyOnly(text) { return text.includes('\n') ? text.slice(text.indexOf('\n') + 1) : text; }
const {concept, value, recordLines, resultStatus, reportText, citationTarget, relativeTime, patientDetails,
  encounterScope, visitReference, presentationGroups, scopeNotice,
  admissionDetails, sections, resourceRef, title, referenceDetails, observedTime, observationOrder, timeAssurance, chartIndex, searchChart,
  patientMatches, citationLabel, viewActivity, viewEntries, documents, medicationGroups, filterRows} = ChartFormat;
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
  const displayTitle = r.resourceType === 'Encounter' ? ($('encounter-tab-label').textContent === 'Admission' ? 'Hospital admission' : 'Visit') : state.byRef.get(resourceRef(r))?.label || title(r);
  heading.append(node('h3', '', displayTitle), rawButton(r));
  wrap.append(heading);
  // Storage types and placeholder FHIR statuses belong in the source record.
  // Keep all meaningful clinical statuses and recorded treatment details visible.
  const lines = recordLines(r,{context:state.byRef.get(resourceRef(r))?.context}).filter(line => line !== r.resourceType && line !== 'Status: unknown');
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
function appendPanelLinks(container, row) {
  for (const member of ChartFormat.panelLinks(row, state.byRef)) {
    const line = node('div','review-field','Panel member · ');
    if (member.ref) {
      const link = node('button','lab-name',member.label);
      link.addEventListener('click', () => openResource(member.ref));
      line.append(link);
    } else line.append(member.label);
    container.append(line);
  }
}
function openResource(ref) {
  const r = state.chart?.resources.find(r => resourceRef(r) === ref);
  if (!r) { error('That citation does not match a resource displayed in this chart.'); return; }
  const entry = state.byRef.get(ref);
  const heading = entry.label;
  $('resource-title').textContent = heading;
  $('resource-title').dataset.ref = ref;
  $('source-raw').open = false;
  $('source-content').replaceChildren(node('p','small muted',ref),node('p','source-text',entry.detail || 'See the FHIR resource below.'));
  const medication = entry.shared.medication_events || entry.shared.medication_administration || entry.shared.medication_review;
  if (medication?.medication_source) {
    const line = node('p','review-field','Medication definition · ');
    line.append(referenceButton({reference:medication.medication_source.ref}));
    $('source-content').append(line);
  }
  appendPanelLinks($('source-content'), entry.shared.lab_trends);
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
      if ($('resource-title').dataset.ref === ref) $('projection-text').textContent = result.text;
    } catch { if ($('resource-title').dataset.ref === ref) $('projection-text').textContent = 'Preview unavailable'; }
  };
  $('resource-dialog').showModal();
}
function documentCard(entry) {
  const {r,shared} = entry, row = shared.recent_documents || shared.documentation;
  const report = r.resourceType === 'DiagnosticReport';
  const details = node('details', 'doc-card');
  const summary = node('summary', '', row?.title || title(r));
  const detailLabels = ['Attachment','Format','Author','Encounter'];
  const basis = row?.fields.find(f => f.label === 'Sorted by')?.value;
  if (basis !== 'Attachment created') detailLabels.push('Attachment created');
  if (basis !== 'No sortable document time') detailLabels.push('Sorted by');
  const fields = row ? row.fields.filter(f => !shared.recent_documents || !detailLabels.includes(f.label))
    .map(f => `${f.label}: ${f.value}`) : [r.date && `Recorded: ${r.date}`];
  const metadata = [report ? 'Report' : 'Document', row?.status || r.status,
    ...(r.author || []).map(a => a.display), ...fields].filter(Boolean);
  if (metadata.length) summary.append(node('span', 'document-meta', metadata.join(' · ')));
  details.append(summary);
  if (shared.recent_documents) {
    const extra = row.fields.filter(f => detailLabels.includes(f.label));
    if (extra.length) details.append(fieldList(extra.map(f => [f.label,f.value])));
  }
  details.append(node('p', 'note-text', report ? reportText(r, decoded(r)) : noteText(r)));
  for (const ref of r.result || []) details.append(referenceButton(ref));
  details.append(rawButton(r));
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
function goToSection(tab) {
  state.tab = tab;
  $('chart-query').value = '';
  renderChart();
  $('chart-heading').focus({preventScroll:true});
}
function sectionLink(tab, label) {
  const link = node('button', 'text-button patient-details-link', label);
  link.addEventListener('click', () => goToSection(tab));
  return link;
}
function recordLink(entry, text, category) {
  const button = node('button','record-link');
  button.append(node('strong','',entry.r.doNotPerform === true ? 'Do not perform · '+entry.label : entry.label));
  if (category) button.append(node('span','record-category',category));
  if (text) button.append(node('span','record-excerpt',text));
  button.addEventListener('click', () => openResource(entry.ref));
  return button;
}
function viewTitle(entry, name) {
  const text = entry.shared[name]?.title;
  return text && text !== entry.r.medicationReference?.reference ? text : entry.label;
}
function viewCard(entry, name) {
  const row = entry.shared[name];
  const card = node('section','chart-section view-card'), heading = node('div','section-heading');
  heading.append(node('h4','',viewTitle(entry,name)), rawButton(entry.r));
  const fields = row.fields.map(f => [f.label, f.value]);
  if (name === 'presentation') fields.unshift(['Visit',visitReference(entry.r) || 'No visit link recorded']);
  if (row.status) fields.unshift(['Record status',row.status]);
  card.append(heading,fieldList(fields));
  return card;
}
function renderOverview(container, docs) {
  const info = patientDetails(state.chart.resources, state.chart.decoded_attachments);
  const left = node('div','overview-column'), right = node('div','overview-column');
  const details = detailSection('Patient details', info.rows);
  details.append(sectionLink('patient','View patient details'));
  left.append(details);
  const scope = encounterScope(state.chart);
  if (scope.visit) {
    const rows = admissionDetails(scope.visit,state.byRef.get(resourceRef(scope.visit))?.context).filter(([,text]) => !/^(?:Admission type |Date )?not recorded$/i.test(text));
    if (rows.length) {
      const visit = detailSection($('encounter-tab-label').textContent === 'Admission' ? 'Admission' : 'Visit', rows);
      visit.append(sectionLink('encounters','View visit details'));
      left.append(visit);
    }
  }
  const {shown, remaining} = presentationGroups(state.index, scope);
  if (state.chart.views?.presentation) {
    const section = node('section','overview-group');
    const heading = scope.target ? 'Presentation for selected visit' : scope.visits.length > 1 ? 'Presentation across visits' : 'Presentation';
    section.append(node('h3','group-title',heading));
    if (!shown.length) section.append(node('p','empty-inline',scope.target
      ? 'No presentation record is linked to the selected visit.'
      : 'No presenting complaint or triage record identified. Check the visit and original documentation.'));
    for (const entry of shown) section.append(viewCard(entry,'presentation'));
    if (remaining.length) {
      const more = node('details','more-presentations');
      more.append(node('summary','',scope.target ? `Other visits or unlinked records (${remaining.length})` : `Show remaining presentation records (${remaining.length})`));
      for (const entry of remaining) more.append(viewCard(entry,'presentation'));
      section.append(more);
    }
    right.append(section);
  }
  const notes = node('section','overview-group');
  notes.append(node('h3','group-title',`Documentation (${docs.length})`));
  for (const entry of docs.slice(0,5)) notes.append(documentCard(entry));
  if (docs.length > 5) notes.append(sectionLink('notes',`View all documentation (${docs.length})`));
  if (!docs.length) notes.append(node('p','empty-inline','No original notes or reports available in this chart.'));
  if (docs[0]?.shared.recent_documents) right.prepend(notes);
  else right.append(notes);
  const findings = state.index.filter(e => e.section === 'findings' && !e.shared.presentation);
  if (findings.length) {
    const list = node('section','overview-group');
    list.append(node('h3','group-title',shown.length || remaining.length ? 'Other clinical findings' : 'Clinical findings'));
    for (const entry of findings.slice(0,5)) {
      const status = entry.r.status !== 'unknown' && entry.r.status;
      list.append(recordLink(entry, [status, value(entry.r,entry.context)].filter(Boolean).join(' · ')));
    }
    list.append(sectionLink('findings','View all clinical findings'));
    right.append(list);
  }
  if (!findings.length) {
    const available = node('section','overview-group');
    available.append(node('h3','group-title','Available records'));
    for (const key of ['problems','medications','results','imaging','other']) {
      const count = state.index.filter(e => e.section === key).length;
      if (count) available.append(sectionLink(key,`${sections[key]} (${count})`));
    }
    if (available.children.length > 1) right.append(available);
  }
  container.append(left, right);
}
// Ordering, grouping, and medication link evidence come from the shared operation.
// Filtering only hides rows. Never recompute a count or infer a missing dose here.
function pagedList(container, entries, label, draw) {
  const bar = node('div','med-pages'), body = node('div');
  const count = node('span','review-count'), prev = node('button','','Previous'), next = node('button','','Next');
  count.setAttribute('role','status');
  bar.setAttribute('role','group');
  bar.setAttribute('aria-label',label+' pages');
  bar.append(count,prev,next);
  container.append(bar,body);
  function show(offset) {
    const page = ChartFormat.pageRows(entries,offset);
    bar.hidden = page.previous == null && page.next == null;
    const range = page.start+1 === page.end ? page.end : `${page.start+1}–${page.end}`;
    count.textContent = `${range} of ${page.total}`;
    prev.disabled = page.previous == null;
    next.disabled = page.next == null;
    prev.onclick = () => { show(page.previous); (prev.disabled ? next : prev).focus(); };
    next.onclick = () => { show(page.next); (next.disabled ? prev : next).focus(); };
    body.replaceChildren();
    draw(body,page.rows);
  }
  show(0);
}
function filteredList(container, entries, name, label, draw, paginate = false) {
  const bar = node('div','review-filter'), caption = node('label','',label);
  const input = node('input'), count = node('span','review-count'), body = node('div');
  input.type = 'search';
  input.maxLength = 128;
  input.autocomplete = 'off';
  count.setAttribute('role','status');
  caption.append(input);
  bar.append(caption,count);
  container.append(bar,body);
  function update() {
    const visible = filterRows(entries,name,input.value);
    count.textContent = `${visible.length} of ${entries.length} records`;
    body.replaceChildren();
    if (visible.length && paginate) pagedList(body,visible,label,draw);
    else if (visible.length) draw(body,visible);
    else body.append(node('p','empty-inline','No matching records. Clear the filter to see the full list.'));
  }
  input.addEventListener('input',update);
  update();
}
function reviewTable(container, entries, name) {
  const labs = name === 'lab_trends';
  const wrap = node('div','table-wrap'), table = node('table','review-table');
  const head = table.createTHead().insertRow(), body = table.createTBody();
  const sources = new Map(state.index.map(entry => [entry.ref,entry]));
  table.setAttribute('aria-label',labs ? 'Laboratory trends' : 'Orders and administration records');
  for (const text of labs ? ['Test / status','Result','Timing'] : ['Medication / status','Details','Timing and order link']) {
    const cell = node('th','',text);
    cell.scope = 'col';
    head.append(cell);
  }
  let previousSeries;
  for (const entry of entries) {
    const row = entry.shared[name], tr = body.insertRow();
    const title = tr.insertCell(), details = tr.insertCell(), clock = tr.insertCell();
    const order = entry.r.resourceType === 'MedicationRequest';
    const series = row.fields.find(f => f.label === 'Series')?.value;
    if (order || (labs && series !== previousSeries)) tr.className = 'review-start';
    previousSeries = series;
    if (!labs) title.append(node('span','record-kind',order ? 'Order' : 'Administration record'));
    const link = node('button','lab-name',viewTitle(entry,name));
    link.setAttribute('aria-label','Open source record for '+link.textContent+' ('+entry.ref+')');
    link.addEventListener('click',() => openResource(entry.ref));
    title.append(link);
    if (row.status) title.append(node('p','result-status',row.status));
    if (entry.r.doNotPerform === true) title.append(node('strong','result-status attention','Do not perform this order'));
    for (const {label,value} of row.fields) {
      if (label === 'Do not perform' && entry.r.doNotPerform === true) continue;
      if (['Code','Series','Encounter'].includes(label)) {
        // The exact identifier remains inspectable without crowding each measurement.
        let more = title.querySelector('details');
        if (!more) {
          more = node('details','series-details');
          more.append(node('summary','','Identifiers'));
          title.append(more);
        }
        more.append(node('div','',label+' · '+value));
        continue;
      }
      const target = /^(Effective|Issued|Authored|Order link|Timing|Observed|Available|Clock basis|Stored)| offset$/i.test(label) ? clock : details;
      const line = node('div','review-field');
      if (label === 'Order link' && sources.has(value)) {
        const order = node('button','lab-name','Open linked order');
        order.title = value;
        order.addEventListener('click',() => openResource(value));
        line.append(order);
      } else if (label === 'Result') line.append(node('strong','',value));
      else line.append(node('span','review-label',label+' '),document.createTextNode(value));
      target.append(line);
    }
    appendPanelLinks(details, row);
    if (!clock.children.length) clock.textContent = '—';
  }
  wrap.append(table);
  container.append(wrap);
}
function medicationOrders(container, entries, linked) {
  const wrap = node('div','table-wrap med-order-wrap'), table = node('table','review-table med-orders');
  table.setAttribute('aria-label','Medication orders and linked events');
  const head = table.createTHead().insertRow(), body = table.createTBody();
  for (const label of ['Order','Directions','Linked event preview']) {
    const th = node('th','',label);
    th.scope = 'col';
    head.append(th);
  }
  function source(cell,entry,name) {
    const row = entry.shared[name], link = node('button','lab-name',viewTitle(entry,name));
    link.setAttribute('aria-label','Open source record for '+link.textContent+' ('+entry.ref+')');
    link.addEventListener('click',() => openResource(entry.ref));
    cell.append(link);
    if (row.status) cell.append(node('span','med-status',row.status));
  }
  function field(cell,label,value) {
    const line = node('div','review-field');
    line.append(node('span','review-label',label+' '),document.createTextNode(value));
    cell.append(line);
  }
  for (const entry of entries) {
    const row = entry.shared.medication_review, tr = body.insertRow();
    const order = tr.insertCell(), directions = tr.insertCell(), event = tr.insertCell();
    source(order,entry,'medication_review');
    if (entry.r.doNotPerform === true) order.append(node('strong','result-status attention','Do not perform this order'));
    for (const {label,value} of row.fields) {
      if (label === 'Linked events' || (label === 'Do not perform' && entry.r.doNotPerform === true)) continue;
      if (label === 'Encounter') {
        const details = node('details','series-details');
        details.append(node('summary','','Encounter'),node('div','',value));
        order.append(details);
      } else field(['Authored','Ordering','Intent'].includes(label) ? order : directions,label,value);
    }
    if (!directions.children.length) directions.textContent = '—';
    const events = linked.get(entry.ref) || [];
    if (row.linked_count === 0) {
      event.append(node('span','med-absent','No linked event in this chart'));
      continue;
    }
    const preview = state.byRef.get(row.preview?.ref);
    if (preview?.shared.medication_events?.order_ref === entry.ref) {
      source(event,preview,'medication_events');
      const orderEncounter = row.fields.find(f => f.label === 'Encounter')?.value;
      for (const {label,value} of preview.shared.medication_events.fields) {
        if (label === 'Order link' || (label === 'Encounter' && value === orderEncounter)) continue;
        field(event,label,value);
      }
    } else event.append(node('span','med-absent','Preview unavailable'));
    if (events.length !== row.linked_count) {
      event.append(node('p','result-status attention',`Showing ${events.length} of ${row.linked_count} linked records. Check source records.`));
    }
    if (!events.length) continue;
    const history = node('details','med-history');
    const toggle = node('summary','',`Event history (${events.length})`);
    toggle.setAttribute('aria-label',`Event history (${events.length}) for ${row.title} (${entry.ref})`);
    history.append(toggle);
    // Render the history only when requested. Its pages use the shared event ordering.
    history.addEventListener('toggle',() => {
      if (!history.open || history.children.length > 1) return;
      pagedList(history,events,row.title+' events',(target,rows) => reviewTable(target,rows,'medication_events'));
    });
    const expansion = body.insertRow().insertCell();
    expansion.colSpan = 3;
    expansion.className = 'med-history-cell';
    expansion.append(history);
  }
  wrap.append(table);
  container.append(wrap);
}
function renderMedications(container) {
  const {groups,linked,current} = ChartFormat.medicationDirectory(state.index);
  const controls = node('div','medication-groups'), list = node('section','medication-list');
  controls.setAttribute('role','group');
  controls.setAttribute('aria-label','Medication record type');
  container.append(controls,list);
  function select(group) {
    state.medicationType = group.type;
    for (const button of controls.children) button.setAttribute('aria-pressed',String(button.value === group.type));
    list.replaceChildren(node('h3','medication-heading',group.label));
    if (current && group.type === 'medication_review') {
      list.append(node('p','medication-context','Each order shows one linked event where available. Open the history for other events. A missing link cannot establish whether a dose was given.'));
      filteredList(list,group.entries,group.type,'Filter orders and previews',
        (body,rows) => medicationOrders(body,rows,linked),true);
      return;
    }
    if (group.type === 'medication_events' || group.type === 'unlinked') {
      list.append(node('p','medication-context',group.type === 'unlinked'
        ? 'No matching order link was found for these events. One event per recorded name appears first, then repeats. Identical names can refer to different treatments. Open All events for time order.'
        : 'Sorted by recorded time where available. Check the event and status, including held and missed doses.'));
      filteredList(list,group.entries,'medication_events','Filter events',
        (body,rows) => reviewTable(body,rows,'medication_events'),true);
      return;
    }
    if (group.type === 'medication_review') {
      list.append(node('p','medication-context','Only explicit order links count. A missing link does not establish that a dose was withheld. Filtering hides rows but keeps the full chart counts.'));
      filteredList(list,group.entries,group.type,'Filter orders and events',(body,rows) => reviewTable(body,rows,group.type),true);
      return;
    }
    if (!group.entries.length) {
      list.append(node('p','empty-inline','No records of this type are available in this chart.'));
      return;
    }
    const administration = group.type === 'MedicationAdministration';
    if (administration) list.append(node('p','medication-context',
      'Check the event and status for each entry, including held or missed doses. Entries are listed by record reference.'));
    const body = node('div','medication-records');
    const name = entry => viewTitle(entry,'medication_administration');
    function display(filter) {
      body.replaceChildren();
      const selected = group.entries.filter(entry => !filter || name(entry) === filter);
      pagedList(body,selected,group.label,(target,rows) => {
        for (const entry of rows) target.append(entry.shared.medication_administration
          ? viewCard(entry,'medication_administration') : recordCard(entry.r));
      });
    }
    const names = [...new Set(group.entries.map(name))].sort((a,b) => a.localeCompare(b));
    if (names.length > 1) {
      const label = node('label','medication-filter','Medication');
      const filter = node('select');
      filter.add(new Option('All medications',''));
      for (const text of names) filter.add(new Option(text,text));
      filter.addEventListener('change',() => display(filter.value));
      label.append(filter);
      list.append(label);
    }
    list.append(body);
    display('');
  }
  for (const group of groups) {
    const button = node('button','',`${group.label} (${group.entries.length})`);
    button.value = group.type;
    button.addEventListener('click',() => select(group));
    controls.append(button);
  }
  select(groups.find(g => g.type === state.medicationType) || groups.find(g => g.entries.length) || groups[0]);
}
function renderResults(container, records) {
  const trends = viewEntries(state.index,'lab_trends');
  const choices = state.status.observation_search ? ObservationHistory.choices(state.chart.resources) : [];
  if (!trends.length && !choices.length) return renderAllResults(container,records);
  const controls = node('div','medication-groups'), body = node('section');
  controls.setAttribute('role','group');
  controls.setAttribute('aria-label','Result display');
  const all = node('button','',`All results (${records.length})`);
  const labs = node('button','',`Laboratory trends (${trends.length})`);
  const history = node('button','','Observation history');
  controls.append(all);
  if (trends.length) controls.append(labs);
  if (choices.length) controls.append(history);
  container.append(controls,body);
  function select(button) {
    for (const item of controls.children) item.setAttribute('aria-pressed',String(item === button));
    body.replaceChildren();
    if (button === all) return renderAllResults(body,records);
    if (button === history) {
      const case_id = state.loadedCase;
      return ObservationHistory.mount(body, choices, {
        node, openResource,
        sourceFor: ref => state.byRef.get(ref)?.r,
        search: query => api('/api/observations', {case_id, query})
      });
    }
    body.append(node('p','medication-context','Grouped by recorded test and unit where available. Compare dates, units and result status before interpreting a change.'));
    filteredList(body,trends,'lab_trends','Filter laboratory results',(target,rows) => reviewTable(target,rows,'lab_trends'));
  }
  for (const button of controls.children) button.addEventListener('click', () => select(button));
  select(all);
}
function renderAllResults(container, records) {
  if (!records.length) {
    container.append(node('p','empty-inline','No results available in this chart.'));
    return;
  }
  const controls = node('div','results-controls');
  const label = node('label','','Sort by');
  label.htmlFor = 'result-sort';
  const order = node('select');
  order.id = 'result-sort';
  const timed = observationOrder(records);
  const multipleVisits = encounterScope(state.chart).visits.length > 1;
  if (timed) order.add(new Option('Observation time, newest first', 'time'));
  order.add(new Option('Test name', 'name'));
  order.add(new Option('Chart order', 'source'));
  controls.append(label, order);
  const wrapper = node('div','table-wrap'), table = node('table'), head = node('thead'), header = node('tr');
  for (const heading of ['Test / status','Result','Reference range / flag','Timing']) {
    const cell = node('th','',heading);
    cell.scope = 'col';
    header.append(cell);
  }
  const body = node('tbody');
  head.append(header);
  table.append(head, body);
  wrapper.append(table);
  container.append(controls, wrapper);
  function display() {
    const ordered = order.value === 'time' ? timed : order.value === 'name'
      ? [...records].sort((a,b) => concept(a.code).localeCompare(concept(b.code))) : records;
    body.replaceChildren();
    for (const r of ordered) {
      const row = node('tr'), cell = node('td'), name = node('button','lab-name',concept(r.code) || 'Observation');
      name.addEventListener('click', () => openResource(resourceRef(r)));
      cell.append(name);
      if (r.status && r.status !== 'unknown') {
        const attention = ['entered-in-error','cancelled','preliminary','corrected','amended'].includes(r.status);
        cell.append(node('p',attention ? 'result-status attention' : 'result-status',r.status));
      }
      const comments = (r.note || []).some(n => n.text && !n.text.startsWith('Source flag:'));
      if (comments) cell.append(node('p','result-status','Comment available'));
      if (multipleVisits) cell.append(node('p','result-status',visitReference(r) || 'No visit link recorded'));
      const entry = state.byRef.get(resourceRef(r)), context = entry?.context;
      const result = node('td','',value(r,context));
      appendPanelLinks(result, entry?.shared.lab_trends);
      row.append(cell, result, node('td','reference',referenceDetails(r) || '—'),
        node('td','',observedTime(r,context) || 'Not recorded'));
      body.append(row);
    }
  }
  order.addEventListener('change', display);
  display();
}
function renderChart() {
  if (!state.chart) return;
  const container = $('chart-content');
  container.replaceChildren();
  container.scrollTop = 0;
  const query = $('chart-query').value.trim();
  const docs = documents(state.index);
  const labels = {...sections, overview:'Overview', encounters:$('encounter-tab-label').textContent};
  $('clear-query').hidden = !query;
  $('chart-heading').textContent = query ? 'Search results' : labels[state.tab];
  container.classList.toggle('overview-grid', !query && ['overview','patient','encounters'].includes(state.tab));
  container.classList.toggle('overview-main', !query && state.tab === 'overview');
  for (const button of document.querySelectorAll('[data-tab]')) {
    const tab = button.dataset.tab;
    const active = !query && tab === state.tab;
    button.classList.toggle('active', active);
    if (active) button.setAttribute('aria-current', 'page'); else button.removeAttribute('aria-current');
    if (tab === 'overview' || tab === 'patient') continue;
    const count = tab === 'notes' ? docs.length : state.index.filter(e => e.section === tab).length;
    button.querySelector('.nav-count')?.remove();
    button.append(node('span','nav-count',String(count)));
  }
  if (query) {
    const hits = searchChart(state.index, query);
    $('resource-count').textContent = `${hits.length} matching record${hits.length === 1 ? '' : 's'}`;
    if (!hits.length) container.append(node('p','empty-inline','No match in the displayed chart text. Try a shorter term or check the source records.'));
    for (const hit of hits) {
      const category = hit.section === 'medications' ? sectionNames[hit.r.resourceType] || labels.medications : labels[hit.section];
      container.append(recordLink(hit, hit.snippet, category));
    }
    return;
  }
  const records = state.index.filter(e => e.section === state.tab).map(e => e.r);
  const count = state.tab === 'overview' ? state.index.length : state.tab === 'notes' ? docs.length : records.length;
  $('resource-count').textContent = `${count} record${count === 1 ? '' : 's'}${state.tab === 'overview' ? ' in chart' : ''}`;
  if (state.tab === 'overview') {
    renderOverview(container, docs);
  } else if (state.tab === 'patient') {
    const info = patientDetails(state.chart.resources, state.chart.decoded_attachments);
    container.append(detailSection('Demographics', [['Chart identifier', $('patient-name').textContent], ...info.identifiers, ...info.rows]));
    if (info.contact.length) container.append(detailSection('Contact details', info.contact));
    container.append(patientSourceDetails(info));
  } else if (state.tab === 'encounters') {
    for (const r of records) {
      const ref = resourceRef(r);
      const selected = ref === state.chart.snapshot_info?.encounter_reference;
      const rows = admissionDetails(r,state.byRef.get(ref)?.context);
      if (records.length > 1) rows.unshift(['Visit reference',ref]);
      const section = detailSection(selected ? 'Selected visit' : 'Visit', rows);
      const source = node('details', 'patient-source-details'); source.append(node('summary', '', 'Source details'), rawButton(r));
      section.append(source); container.append(section);
    }
  } else if (state.tab === 'findings') {
    for (const r of records) {
      const wrap = node('section','chart-section'), heading = node('div','section-heading');
      heading.append(node('h3','',title(r)),rawButton(r)); wrap.append(heading);
      const context = state.byRef.get(resourceRef(r))?.context;
      if (r.component?.length && !Object.keys(r).some(k => k.startsWith('value')) && !r.dataAbsentReason) {
        wrap.append(fieldList(r.component.map(c => [concept(c.code),[value(c),referenceDetails(c)].filter(Boolean).join(' · ')])));
      } else wrap.append(node('p','note-text',value(r,context)));
      const metadata = [r.status && r.status !== 'unknown' && r.status, observedTime(r,context)].filter(Boolean);
      if (metadata.length) wrap.append(node('p','small muted',metadata.join(' · ')));
      container.append(wrap);
    }
  } else if (state.tab === 'notes') {
    if (docs[0]?.shared.recent_documents) {
      filteredList(container,docs,'recent_documents','Filter document details',(body,rows) => {
        for (const entry of rows) body.append(documentCard(entry));
      });
    } else {
      for (const entry of docs) container.append(documentCard(entry));
    }
  } else if (state.tab === 'results') {
    renderResults(container, records);
  } else if (state.tab === 'imaging') {
    for (const r of records) {
      const wrap = node('section', 'chart-section'), heading = node('div','section-heading');
      heading.append(node('h3','',title(r)),rawButton(r));
      wrap.append(heading, node('p','note-text',reportText(r, decoded(r))));
      for (const ref of r.result || []) wrap.append(referenceButton(ref));
      container.append(wrap);
    }
  } else if (state.tab === 'medications') {
    renderMedications(container);
  } else {
    for (const r of records) container.append(recordCard(r));
  }
  if (!container.children.length) container.append(node('p','empty-inline','No records available in this section.'));
}
function clearChart() {
  ++state.chartRequest;
  state.chart = null;
  state.index = [];
  state.byRef.clear();
  state.medicationType = null;
  state.loadedCase = null;
  $('chart-query').value = '';
  $('clear-query').hidden = true;
  $('chart-details-dialog').close();
  $('chart-provenance').replaceChildren();
  $('resource-dialog').close();
  $('resource-title').textContent = '';
  $('projection-text').textContent = '';
  $('resource-json').textContent = '';
  $('source-content').replaceChildren();
  delete $('resource-title').dataset.ref;
  $('connection-state').textContent = 'Connecting to chart';
  $('patient-info').textContent = 'Loading details…';
  $('patient-name').textContent = 'Loading patient…';
  $('patient-details').disabled = true;
  $('encounter-info').textContent = 'Not loaded';
  $('allergy-info').textContent = 'Not loaded';
  $('resource-count').textContent = '— records';
  for (const count of document.querySelectorAll('.nav-count')) count.remove();
  $('allergy-detail').textContent = '';
  $('encounter-detail').textContent = '';
  $('snapshot-scope').hidden = true;
  $('chart-heading').textContent = 'Chart';
  $('chart-content').replaceChildren(node('p', 'muted', 'Loading chart…'));
  updateControls();
}
async function loadChart() {
  clearChart();
  const request = state.chartRequest;
  const selected = state.status?.selected_case || null;
  try {
    const chart = await api('/api/chart' + (selected ? `?case_id=${encodeURIComponent(selected)}` : ''));
    if (request !== state.chartRequest) return;
    state.index = chartIndex(chart);
    state.byRef = new Map(state.index.map(entry => [entry.ref,entry]));
    state.chart = chart;
    state.loadedCase = selected;
    $('connection-state').textContent = 'Connected'; $('connection-state').classList.remove('offline');
    const patient = state.chart.resources.find(r => r.resourceType === 'Patient');
    $('patient-details').disabled = !patient;
    const name = patient?.name?.find(n => n.use === 'official') || patient?.name?.[0];
    $('patient-name').textContent = state.status?.cases?.find(c => c.id === selected)?.label || name?.text || [...(name?.given || []),name?.family].filter(Boolean).join(' ') || 'Case patient';
    $('patient-info').textContent = patientDetails(chart.resources, chart.decoded_attachments).banner || (patient?.birthDate ? `Born ${patient.birthDate}` : 'Demographics not recorded');
    const scope = state.chart.snapshot_info || {};
    const {visits, target, visit, cutoff} = encounterScope(chart);
    const hasCutoff = Number.isFinite(cutoff);
    $('encounter-label').textContent = hasCutoff ? 'Admission' : 'Visit';
    $('encounter-tab-label').textContent = hasCutoff ? 'Admission' : 'Visits';
    $('encounter-info').textContent = hasCutoff ? `Admission +${cutoff} hours` : visit ? (visit.period?.start?.slice(0,10) || 'Date not recorded')
      : target ? 'Selected visit unavailable' : visits.length ? `${visits.length} encounters` : 'Date not available';
    $('encounter-detail').textContent = hasCutoff ? 'Chart through this time' : (visit?.period?.start ? 'Recorded visit start' : '');
    const allergies = state.chart.resources.filter(r => r.resourceType === 'AllergyIntolerance');
    $('allergy-info').textContent = allergies.length ? allergies.map(r => [concept(r.code) || 'Allergy record',concept(r.clinicalStatus),concept(r.verificationStatus)].filter(Boolean).join(' — ')).join(' · ') : 'No allergy records';
    $('allergy-detail').textContent = allergies.length ? 'See problems & allergies' : 'Allergy status unconfirmed';
    const notice = scopeNotice(scope);
    $('snapshot-scope').hidden = !notice;
    $('snapshot-scope').textContent = notice;
    renderChart(); error('');
    // Resolve citations only after the pinned chart has finished loading.
    if (state.status.active_run && !state.active) watchRun(state.status.active_run);
    else if (!state.active && state.status.runs.length && !$('run-id').textContent && !state.fresh) watchRun(state.status.runs[0].id);
  } catch (e) {
    if (request !== state.chartRequest) return;
    clearChart(); $('connection-state').textContent = 'Chart unavailable'; $('connection-state').classList.add('offline');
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
  const openAI = state.status?.model.base_url?.replace(/\/$/, '') === 'https://api.openai.com/v1';
  $('key-panel').hidden = configured || !openAI; $('key-ready').hidden = !configured || !openAI;
  $('record-question').hidden = !openAI;
  if (openAI && $('voice-status').textContent.startsWith('Microphone transcription is off')) $('voice-status').textContent = speechSupported ? 'Audio is transcribed by OpenAI. Review before sending.' : 'Microphone unavailable in this browser.';
  if (!openAI) $('voice-status').textContent = 'Microphone transcription is off for this connection.';
  const busy = !!state.active || state.switching || state.submitting;
  $('model-select').disabled = busy || speech.phase !== 'idle';
  $('run-button').disabled = busy || !configured || !state.chart || speech.phase !== 'idle';
  const follow = !!state.parent;
  $('question-form').hidden = !!state.active;
  $('new-chat').hidden = !state.status?.followups || (!follow && !$('asked').textContent);
  $('new-chat').disabled = busy;
  $('task-label').hidden = $('task').hidden = follow;
  $('question-label').textContent = follow ? 'Follow-up question' : 'Your question';
  $('question').placeholder = follow ? 'Ask about this answer or check another part of the chart…' : '';
  $('run-button').textContent = state.active ? 'Working…' : follow ? 'Send follow-up' : 'Send question';
  $('assistant-patient').textContent = $('patient-name').textContent;
  $('check-button').disabled = !state.chart || busy;
  $('forget-key').disabled = busy;
  $('task').disabled = busy; $('question').disabled = busy;
  $('cohort-picker').disabled = busy;
  $('refresh').disabled = busy || !state.status;
  $('chart-details').disabled = !state.chart;
  $('chart-query').disabled = !state.chart || state.switching;
  $('toggle-assistant').hidden = !!state.status?.chart_only;
  $('toggle-assistant').disabled = !!state.status?.chart_only || !state.chart || state.switching;
  $('record-question').disabled = !speechSupported || !configured || !state.chart || busy || ['permission','transcribing'].includes(speech.phase);
  $('record-question').textContent = speech.phase === 'recording' ? 'Stop and transcribe' : 'Record question';
  $('cancel-recording').hidden = speech.phase === 'idle';
  $('use-transcript').disabled = !!state.active || !state.chart;
  $('read-answer').disabled = !state.answer || !ClinicalSpeech.localVoice(window.speechSynthesis);
  $('run-progress').hidden = !state.active;
  $('run-help').textContent = configured ? (follow ? 'Includes earlier questions and answers. Sends chart evidence to ' : 'Sends your question and chart evidence to ') + new URL(state.status.model.base_url).hostname + '.' : 'Connect the assistant to ask a question.';
}
async function loadStatus() {
  state.status = await api('/api/status');
  const {limits, model, renderer = 'raw_fhir'} = state.status;
  $('projection').hidden = !state.status.renderer;
  $('model-name').textContent = model.model;
  const choices = state.status.model_choices || [];
  $('model-name').hidden = !!choices.length;
  $('model-select').hidden = !choices.length;
  const names = {'gpt-6-luna':'Luna', 'medgemma-2-e4b-bf16':'MedGemma 2 E4B · Mac', 'google/medgemma-2-26B-A4B-it':'MedGemma 2 26B · GB10'};
  $('model-select').replaceChildren(...choices.map(id => new Option(names[id] || id, id)));
  $('model-select').value = model.model;
  $('action-limit').textContent = limits.actions + ' retrieval actions';
  $('answer-limit').textContent = limits.final_tokens.toLocaleString() + '-token final answer';
  $('context-limit').textContent = 'Context allowance ' + limits.context + ' · ' + renderer + ' · ' + limits.wall_seconds + ' s.';
  const cohort = state.status.cases || [];
  $('cohort-picker').hidden = !cohort.length;
  for (const option of $('task').options) {
    option.disabled = !state.status.questions[option.value];
    if (!option.dataset.label) option.dataset.label = option.textContent;
    option.textContent = option.dataset.label + (state.status.guided_tasks?.includes(option.value) ? ' (guided)' : '');
  }
  if (!$('question').value) {
    $('task').value = state.status.default_task || 'differential';
    $('question').value = state.status.questions[$('task').value];
  }
  updateControls();
}
function details(title, value, className = '') {
  const element = node('details', className), summary = node('summary', '', title), pre = node('pre');
  element.append(summary, pre);
  element.addEventListener('toggle', () => { if (element.open && !pre.textContent) pre.textContent = typeof value === 'string' ? value : JSON.stringify(value, null, 2); });
  return element;
}
const sectionNames = {DocumentReference:'Documentation', MedicationRequest:'Medication orders',
  MedicationAdministration:'Medication administrations', MedicationStatement:'Medication history',
  DiagnosticReport:'Reports', Observation:'Observations', Condition:'Conditions', AllergyIntolerance:'Allergies',
  Encounter:'Visits', Patient:'Patient details'};
function recordSearch(event) {
  if (event.kind === 'tool_result' || event.kind === 'tool_failure') {
    const type = event.arguments?.resource_type;
    const view = viewActivity(event);
    const label = event.name === 'fhir_next_page' ? 'Next page' : view?.label || sectionNames[type] || type || event.name;
    const row = node('li','search-row');
    row.dataset.action = event.action;
    const count = event.resources?.length;
    const failed = event.kind === 'tool_failure' || event.result?.tool_error || (event.outcome && event.outcome !== 'success');
    const detail = view?.detail || (count == null ? 'Returned' : count + (count === 1 ? ' record' : ' records'));
    row.append(node('span','',label),node('span','search-count',failed ? 'Failed' : detail));
    $('searches').append(row);
  } else if (event.kind === 'observation' && event.withheld) {
    const row = Array.from($('searches').children).find(x => x.dataset.action === String(event.action));
    if (row) row.lastChild.textContent += ' · withheld from model';
  }
}
function addEvent(event) {
  recordSearch(event);
  if (event.kind === 'started') state.answerModel = event.model?.model || '';
  const activity = $('activity');
  if (event.kind === 'started') {
    if (!$('asked').textContent && event.question) showQuestion(event.question);
    activity.replaceChildren();
    activity.append(node('div', 'event-meta', event.mode === 'agent' ? event.model.model + ' · fresh chart-retrieval session' : 'Scripted API check · no model call'));
  } else if (event.kind === 'tool_result') {
    const resources = event.result.fhir?.entry?.filter(x => x.resource).length;
    const view = viewActivity(event);
    const target = view?.label || event.arguments?.resource_type;
    const title = target ? `${event.name} · ${target}` : event.name;
    const entry = details(event.action ? 'Attempt ' + event.action + ' · ' + title : title,
      {arguments: event.arguments, evidence: event.resources, response: event.result}, 'activity-event');
    const description = event.result.tool_error || view?.detail || `HTTP ${event.result.http_status}${resources !== undefined ? ' · ' + resources + ' records' : ''}`;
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
// Markdown is parsed locally. No raw HTML, remote media or model-generated links.
const markdown = window.markdownit?.({html:false, linkify:false, typographer:false, breaks:true})
  .disable(['link','image','autolink','reference']);
function renderAnswer(target, text, citations = {}) {
  target.replaceChildren();
  if (markdown) target.innerHTML = markdown.render(text);
  else target.textContent = text;
  const walker = document.createTreeWalker(target, NodeFilter.SHOW_TEXT);
  const nodes = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);
  const refs = new Map();
  for (const part of nodes) {
    const pattern = /\[([A-Z][A-Za-z]+\/[A-Za-z0-9.-]+(?:\/_history\/[A-Za-z0-9.-]+)?)\]/g;
    const fragment = document.createDocumentFragment();
    let end = 0;
    for (const match of part.data.matchAll(pattern)) {
      fragment.append(part.data.slice(end,match.index));
      const ref = match[1], known = citationTarget(ref,state.chart?.resources || []);
      const status = citations?.[ref] || 'unknown';
      if (known && !['wrong_version','unresolved'].includes(status)) {
        if (!refs.has(ref)) refs.set(ref,refs.size + 1);
        const label = concept(known.medicationCodeableConcept) || title(known);
        const button = node('button','citation',refs.get(ref) + ' · ' + label);
        if (!['initial','retrieved','carried'].includes(status)) {
          button.classList.add('unverified');
          button.append(' · ' + citationLabel(status));
        }
        button.setAttribute('aria-label', `Open ${label}. ${citationLabel(status)}.`);
        button.type = 'button';
        button.title = citationLabel(status) + ' · Open ' + ref;
        button.addEventListener('click',() => openResource(resourceRef(known)));
        fragment.append(button);
      } else {
        const missing = node('span','missing-citation',citationLabel(status) + ' · Source unavailable here');
        missing.title = ref;
        fragment.append(missing);
      }
      end = match.index + match[0].length;
    }
    if (end) {
      fragment.append(part.data.slice(end));
      part.replaceWith(fragment);
    }
  }
}
function showQuestion(question) {
  $('asked').textContent = question || '';
  $('asked').hidden = !question;
}
function clearConversation() {
  state.parent = null; state.answer = ''; state.answerModel = ''; state.fresh = true;
  $('model-error').hidden = true;
  $('history').replaceChildren(); $('searches').replaceChildren(); showQuestion('');
  $('answer-panel').hidden = $('search-heading').hidden = true;
  $('answer').replaceChildren(); $('answer-note').textContent = '';
  $('run-id').textContent = ''; $('activity').replaceChildren(); $('model-exchanges').replaceChildren();
  $('question').value = '';
}
function showHistory(data) {
  $('history').replaceChildren();
  for (const turn of data.history || []) {
    const item = node('details','prior-turn');
    const answer = node('div','answer');
    renderAnswer(answer,turn.answer,turn.citations);
    item.append(node('summary','',turn.question),answer);
    if (turn.limitations?.length) item.append(node('p','answer-limitations',turn.limitations.join(' ')));
    $('history').append(item);
  }
  showQuestion(data.question);
  state.parent = data.parent || null;
}
function showAnswer(result) {
  $('answer-panel').hidden = false;
  const isCheck = result.mode === 'connection_check';
  $('answer-title').textContent = result.error ? 'Run stopped' : isCheck ? 'Connection check' : state.answerModel === 'gpt-6-luna' ? 'Luna' : state.answerModel || 'Answer';
  state.answer = result.answer || result.error || 'No answer returned.';
  renderAnswer($('answer'),state.answer,result.citations);
  if (state.status.followups && !isCheck && result.status === 'completed') {
    state.parent = state.active;
    $('question').value = '';
  }
  const limits = result.limitations?.length ? result.limitations.join(' ') :
    result.tool_budget_exhausted ? 'Search limit reached. Some chart records may not have been reviewed.' : '';
  $('answer-note').textContent = isCheck ? 'Connection check only. No clinical answer generated.' : limits;
  $('answer-note').hidden = !$('answer-note').textContent;
  $('run-status').textContent = result.status === 'completed' && result.elapsed_seconds != null
    ? 'Complete · ' + Math.round(result.elapsed_seconds) + ' s' : result.status.replaceAll('_', ' ');
}
function watchRun(id) {
  state.fresh = false; state.answer = '';
  $('assistant-panel').scrollTop = 0;
  $('searches').replaceChildren(); $('search-heading').hidden = false; showQuestion('');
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
    if (!state.cursor) showHistory(data);
    data.events.forEach(addEvent); state.cursor = data.cursor;
    if (data.result) {
      showAnswer(data.result); state.active = null; state.status.active_run = null; updateControls();
    } else state.timer = setTimeout(poll, 1000);
  } catch (e) {
    error(e.message); $('run-status').textContent = 'Connection lost — retrying'; state.timer = setTimeout(poll, 3000);
  }
}
async function startRun(mode) {
  if (speech.phase !== 'idle' || state.submitting || state.active || state.switching || !state.chart) return;
  state.submitting = true;
  updateControls();
  window.speechSynthesis?.cancel();
  error(''); $('model-error').hidden = true;
  try { const data = await api('/api/runs', {mode, task: mode === 'agent' && !state.parent ? $('task').value || null : null, question: $('question').value, case_id: state.loadedCase, model: state.status.model.model, parent: mode === 'agent' ? state.parent : null}); watchRun(data.run_id); }
  catch (e) { $('model-error').textContent=e.message; $('model-error').hidden=false; }
  finally { state.submitting = false; updateControls(); }
}
$('new-chat').addEventListener('click', () => {
  resetSpeech(); clearConversation();
  $('question').value = state.status.questions[$('task').value] || '';
  updateControls(); $('question').focus();
});
$('model-select').addEventListener('change', async () => {
  const picker = $('model-select'), message = $('model-error');
  state.switching = true; message.hidden = true; updateControls();
  try {
    const previous = state.status.model.model;
    state.status.model = await api('/api/model/select', {model:picker.value});
    if (previous !== state.status.model.model) { const draft = $('question').value; clearConversation(); $('question').value = draft; }
    resetSpeech();

  } catch (e) {
    message.textContent = e.message; message.hidden = false;
  } finally {
    picker.value = state.status.model.model;
    state.switching = false; updateControls();
  }
});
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
  if (state.active || state.switching || state.submitting) return;
  state.switching = true;
  resetSpeech();
  clearConversation();
  clearChart();
  state.fresh = false;
  state.tab = 'overview';
  clearTimeout(state.timer);
  try {
    await api('/api/case', {case_id:selected});
    await loadStatus();
    if (state.status.selected_case !== selected) throw new Error('The selected patient changed in another window.');
    await loadChart();
  } catch (e) {
    error(e.message + ' Select the patient again.');
    $('connection-state').textContent = 'Chart unavailable';
    $('connection-state').classList.add('offline');
    $('patient-name').textContent = 'Chart unavailable';
    $('patient-info').textContent = '';
    $('chart-content').replaceChildren();
  } finally { state.switching = false; updateControls(); }
}
function filterPatients() {
  const choices = patientMatches(state.status.cases, $('patient-filter').value);
  const list = $('case-select');
  list.replaceChildren(...choices.map(c => new Option(c.label, c.id)));
  const current = choices.findIndex(c => c.id === state.loadedCase);
  list.selectedIndex = choices.length ? Math.max(0, current) : -1;
  $('patient-count').textContent = `${choices.length} chart${choices.length === 1 ? '' : 's'}`;
  $('open-patient').disabled = !choices.length;
}
$('cohort-picker').addEventListener('click', () => {
  $('patient-filter').value = '';
  filterPatients();
  $('patient-picker').showModal();
  $('patient-filter').focus();
});
$('close-picker').addEventListener('click', () => $('patient-picker').close());
$('patient-filter').addEventListener('input', filterPatients);
$('case-select').addEventListener('dblclick', () => $('patient-form').requestSubmit());
$('patient-form').addEventListener('submit', event => {
  event.preventDefault();
  const selected = $('case-select').value;
  if (!selected) return;
  $('patient-picker').close();
  if (selected !== state.loadedCase) switchCase(selected);
});
$('chart-query').addEventListener('input', renderChart);
$('clear-query').addEventListener('click', () => {
  $('chart-query').value = '';
  renderChart();
  $('chart-query').focus();
});
function setAssistantOpen(open) {
  if (!open) resetSpeech();
  $('assistant-panel').hidden = !open;
  $('toggle-assistant').setAttribute('aria-expanded', String(open));
  if (open) {
    $('assistant-panel').showModal();
    $('close-assistant').focus();
  } else {
    $('assistant-panel').close();
    $('toggle-assistant').focus();
  }
}
$('toggle-assistant').addEventListener('click', () => setAssistantOpen($('assistant-panel').hidden));
$('close-assistant').addEventListener('click', () => setAssistantOpen(false));
$('assistant-panel').addEventListener('cancel', event => { event.preventDefault(); setAssistantOpen(false); });
$('patient-details').addEventListener('click', () => { if (state.chart) goToSection('patient'); });
$('chart-details').addEventListener('click', () => {
  const provenance = $('chart-provenance'); provenance.replaceChildren();
  for (const r of state.chart?.resources || []) if (r.resourceType === 'DocumentReference' && r.description === 'Chart scope and provenance') provenance.append(documentCard(r));
  $('chart-details-dialog').showModal();
});
$('close-chart-details').addEventListener('click', () => $('chart-details-dialog').close());
$('close-resource').addEventListener('click', () => $('resource-dialog').close());
$('copy-answer').addEventListener('click', async () => { try { await navigator.clipboard.writeText(state.answer); $('copy-answer').textContent = 'Copied'; setTimeout(() => $('copy-answer').textContent = 'Copy', 1500); } catch { error('Copy unavailable. Select the answer text to copy it.'); } });
document.querySelectorAll('[data-tab]').forEach(button => button.addEventListener('click', () => goToSection(button.dataset.tab)));
const speechSupported = !!(navigator.mediaDevices?.getUserMedia && window.MediaRecorder);
const speech = new ClinicalSpeech.Recorder({mediaDevices:navigator.mediaDevices,MediaRecorder:window.MediaRecorder,
  upload:ClinicalSpeech.upload,
  onState:(_,message) => { $('voice-status').textContent = message; updateControls(); },
  onTranscript:text => { $('transcript').value=text; $('transcript-panel').hidden=false; $('transcript').focus(); }
});
function resetSpeech() {
  if (speech.phase !== 'idle') speech.cancel();
  $('voice-status').textContent = speechSupported ? 'Audio is transcribed by OpenAI. Review before sending.' : 'Microphone unavailable in this browser.';
  if (state.status?.model.base_url?.replace(/\/$/, '') !== 'https://api.openai.com/v1') $('voice-status').textContent = 'Microphone transcription is off for this connection.';
  $('transcript').value=''; $('transcript-panel').hidden=true;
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
  const utterance=new SpeechSynthesisUtterance($('answer').innerText); utterance.voice=voice;
  utterance.onend=utterance.onerror=() => { $('read-answer').textContent='Read aloud'; };
  synth.speak(utterance); $('read-answer').textContent='Stop reading';
});
window.speechSynthesis?.addEventListener('voiceschanged',updateControls);
window.addEventListener('pagehide',resetSpeech);
if (!speechSupported) $('voice-status').textContent='Microphone recording is unavailable in this browser. Type your question instead.';
loadStatus().then(loadChart).catch(e => error(e.message));

}
