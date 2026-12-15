// The server owns clinical membership and time comparisons. This module only
// builds a selector from the authorised chart and displays a verified page.
const ObservationHistory = (() => {
  function choices(records) {
    const options = new Map();
    for (const record of records) {
      if (record.resourceType !== 'Observation') continue;
      for (const part of [record, ...(record.component || [])]) {
        for (const {code, system, display} of part.code?.coding || []) {
          if (!code) continue;
          const key = JSON.stringify([system, code]);
          const label = display || part.code.text || code;
          const suffix = system || 'Any coding system';
          const text = [label, code !== label ? code : '', suffix].filter(Boolean).join(' · ');
          if (!options.has(key)) options.set(key, {code, system, text});
        }
      }
    }
    return [...options.values()].sort((a,b) => a.text.localeCompare(b.text));
  }

  // Never infer a chart timezone from the browser or silently round to midnight.
  function queryFor(choice, {status, order, start, end}, offset) {
    const query = {code:choice.code, order, offset, limit:10};
    if (choice.system) query.system = choice.system;
    if (status) query.status = status;
    for (const [key, time] of Object.entries({start,end})) {
      if (time) query[key] = time + (time.length === 16 ? ':00Z' : 'Z');
    }
    return query;
  }

  function notices(page) {
    const lines = [];
    if (page.time_uncertain_count) {
      const bounded = page.query.start || page.query.end;
      lines.push(page.time_uncertain_count + ' with uncertain time' +
        (bounded ? ' excluded. Clear the time range to inspect them.' : ' listed after dated records.'));
    }
    if (page.status_uncertain_count) lines.push('Some records have uncertain status. Check all statuses.');
    if (page.tie_before || page.tie_after) lines.push('Equal event times span pages. Review adjacent results.');
    return lines;
  }

  function sameVersion(row, source) {
    return source?.resourceType === 'Observation' && row.ref === 'Observation/' + source.id &&
      (row.version ?? null) === (source.meta?.versionId ?? null);
  }

  function findings(row) {
    const names = new Map([['Observation', row.title]]);
    const values = [], codes = [], timing = [];
    for (const {label, value} of row.fields) {
      const match = /^(Observation(?:\.component\[\d+\])?)(\.code| result.*| unit code|)$/.exec(label);
      if (!match) {
        timing.push(label + ' · ' + value);
        continue;
      }
      const [, path, field] = match;
      if (!field) {
        names.set(path, value);
        continue;
      }
      const name = names.get(path) || 'Component';
      if (field === '.code' || field === ' unit code') {
        codes.push(name + (field === '.code' ? ' · ' : ' unit · ') + value);
      } else {
        values.push(name + field.replace(/^ result/, '') + ' · ' + value);
      }
    }
    return {values, codes, timing};
  }

  function mount(container, options, {node, openResource, search, sourceFor}) {
    const form = node('form','series-search');
    const summary = node('p','medication-context');
    summary.setAttribute('role','status');
    const results = node('div');
    function field(title, input) {
      const label = node('label','',title);
      label.append(input);
      form.append(label);
      return input;
    }
    const test = field('Test or component', node('select'));
    options.forEach(({text},i) => test.add(new Option(text,i)));
    const status = field('Status', node('select'));
    status.add(new Option('All statuses',''));
    for (const name of ['final','amended','corrected','preliminary','registered','cancelled','entered-in-error','unknown']) {
      status.add(new Option(name,name));
    }
    const order = field('Event time', node('select'));
    order.add(new Option('Newest first','desc'));
    order.add(new Option('Oldest first','asc'));
    const start = field('From (UTC, inclusive)', node('input'));
    const end = field('Before (UTC, exclusive)', node('input'));
    for (const input of [start,end]) {
      input.type = 'datetime-local';
      input.step = '1';
    }
    const submit = node('button','primary','Show history');
    submit.type = 'submit';
    form.append(submit);
    container.append(form, summary, results);
    let generation = 0;
    form.oninput = () => {
      generation++;
      results.replaceChildren();
      summary.textContent = 'Select Show history to apply these filters.';
    };
    form.onsubmit = event => { event.preventDefault(); load(0); };

    async function load(offset) {
      const current = ++generation;
      results.replaceChildren();
      summary.textContent = 'Checking source records…';
      const filters = {status:status.value, order:order.value, start:start.value, end:end.value};
      let page;
      try {
        page = await search(queryFor(options[test.selectedIndex], filters, offset));
      } catch (error) {
        if (current === generation) summary.textContent = error.message;
        return;
      }
      if (current !== generation || !form.isConnected) return;
      if (!page.rows.every(row => sameVersion(row, sourceFor(row.ref)))) {
        summary.textContent = 'A result has changed. Refresh the chart before comparing records.';
        return;
      }
      const last = offset + page.rows.length;
      summary.textContent = page.total ? `Records ${offset+1}–${last} of ${page.total} · Original time offsets shown`
        : 'No matching coded observations in this snapshot.';
      for (const message of notices(page)) results.append(node('p','notice',message));
      if (!page.rows.length) return;
      const wrap = node('div','table-wrap'), table = node('table','review-table');
      const head = table.createTHead().insertRow();
      for (const heading of ['Source / status','Recorded findings','Timing / context']) {
        const th = node('th','',heading);
        th.scope = 'col';
        head.append(th);
      }
      const body = table.createTBody();
      for (const row of page.rows) {
        const tr = body.insertRow();
        const title = tr.insertCell(), details = tr.insertCell(), timing = tr.insertCell();
        const source = node('button','lab-name',row.title);
        source.onclick = () => openResource(row.ref);
        title.append(source,node('p','result-status',row.status || 'Status unavailable'));
        const fields = findings(row);
        for (const text of fields.values) details.append(node('div','',text));
        if (!fields.values.length) details.append(node('div','muted','Check source for values'));
        if (fields.codes.length) {
          const codes = node('details','small muted');
          codes.append(node('summary','','Codes and units'));
          for (const code of fields.codes) codes.append(node('div','',code));
          details.append(codes);
        }
        for (const text of fields.timing) timing.append(node('div','',text));
      }
      wrap.append(table);
      results.append(wrap);
      const nav = node('div','results-controls');
      for (const [label,target] of [['Previous',offset-page.limit],['Next',page.next_offset]]) {
        const button = node('button','quiet',label);
        button.disabled = target == null || target < 0;
        button.onclick = () => load(target);
        nav.append(button);
      }
      if (offset || page.next_offset != null) results.append(nav);
    }
    load(0);
  }
  return {choices, queryFor, notices, sameVersion, findings, mount};
})();
if (typeof module !== 'undefined') module.exports = ObservationHistory;
