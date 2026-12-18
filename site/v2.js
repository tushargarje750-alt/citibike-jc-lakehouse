/* v2 page of the Citi Bike JC lakehouse demo. Reads data/v2.json (written by
   scripts/build_v2_demo_data.py) and fills the page. No libraries, no build step. */
(function () {
  'use strict';

  const nf = new Intl.NumberFormat('en-US');
  const fmt = (v) => (typeof v === 'number' ? nf.format(v) : String(v));
  const ms = (v) => (v >= 100 ? nf.format(Math.round(v)) : v.toFixed(1));

  function el(tag, attrs, parent, text) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k === 'class') node.className = v; else node.setAttribute(k, v);
    }
    if (text != null) node.textContent = text;
    if (parent) parent.appendChild(node);
    return node;
  }

  function stat(parent, label, value, sub) {
    const card = el('div', { class: 'card stat' }, parent);
    el('p', { class: 'label' }, card, label);
    el('p', { class: 'value' }, card, value);
    if (sub) el('p', { class: 'sub' }, card, sub);
  }

  /* Horizontal bars: [{label, value, text, tone}] scaled to the largest value. */
  function bars(parent, items, unit) {
    const max = Math.max(...items.map((i) => i.value));
    const list = el('div', { class: 'hbars', role: 'list' }, parent);
    for (const item of items) {
      const row = el('div', { class: 'hbar', role: 'listitem' }, list);
      el('span', { class: 'hbar-label' }, row, item.label);
      const track = el('span', { class: 'hbar-track' }, row);
      const fill = el('span', { class: 'hbar-fill' + (item.tone ? ' ' + item.tone : '') }, track);
      fill.style.width = Math.max(2, (100 * item.value) / max) + '%';
      el('span', { class: 'hbar-value' }, row, item.text || fmt(item.value) + (unit || ''));
    }
    return list;
  }

  function facts(parent, rows) {
    const dl = el('dl', { class: 'facts' }, parent);
    for (const [k, v] of rows) {
      el('dt', null, dl, k);
      el('dd', null, dl, v);
    }
  }

  function table(parent, headers, rows, numeric) {
    const t = el('table', null, parent);
    const hr = el('tr', null, el('thead', null, t));
    headers.forEach((h, i) => el('th', { scope: 'col', class: numeric.includes(i) ? 'num' : '' }, hr, h));
    const body = el('tbody', null, t);
    for (const r of rows) {
      const tr = el('tr', r.className ? { class: r.className } : null, body);
      r.cells.forEach((c, i) => {
        const td = el('td', { class: numeric.includes(i) ? 'num' : '' }, tr);
        if (c instanceof Node) td.appendChild(c); else td.textContent = c;
      });
    }
    return t;
  }

  function pill(status) {
    return el('span', { class: 'pill ' + status.toLowerCase() }, null, status);
  }

  function render(d) {
    const comp = d.comparison;
    const stats = document.getElementById('v2-stats');
    stat(stats, 'Rows loaded into Snowflake', fmt(d.load.rows), `${d.load.months} months, ${d.load.mismatched_months} differ from the download`);
    stat(stats, 'dbt checks passing', `${d.builds.snowflake.ok} / ${d.builds.snowflake.steps}`, 'on Snowflake and on Databricks');
    stat(stats, 'Same answer on both engines', `${comp.identical} / ${comp.total}`, 'metrics over 5.4 million rows');
    stat(stats, 'Snowflake cost', `${d.cost.total} credits`, `about $${d.cost.usd.toFixed(2)}, everything included`);

    // ---- builds
    const b = document.getElementById('card-builds');
    bars(b, [
      { label: 'Snowflake (X-Small)', value: d.builds.snowflake.seconds, text: d.builds.snowflake.seconds + ' s', tone: 's1' },
      { label: 'Databricks (2X-Small)', value: d.builds.databricks.seconds, text: d.builds.databricks.seconds + ' s', tone: 's2' },
    ]);
    el('p', { class: 'table-note' }, b, `${d.builds.snowflake.ok} of 87 steps passed on each, with 0 warnings. The warehouses are different sizes, so this is not a race.`);

    // ---- load
    const l = document.getElementById('card-load');
    facts(l, [
      ['Months loaded', `${d.load.months} (${d.load.first_month} to ${d.load.last_month})`],
      ['Rows', fmt(d.load.rows)],
      ['CSV data', fmt(d.load.csv_mb) + ' MB'],
      ['COPY INTO', d.load.copy_seconds + ' s'],
      ['Months that differ from the download', String(d.load.mismatched_months)],
      ['Second run (nothing new)', `0 files, ${d.load.rerun_seconds} s`],
    ]);

    // ---- comparison
    const c = document.getElementById('card-compare');
    const diff = comp.metrics.filter((m) => !m.same);
    const summary = el('p', { class: 'compare-summary' }, c);
    el('strong', null, summary, `${comp.identical} of ${comp.total} identical`);
    summary.appendChild(document.createTextNode(` for source months ${comp.months}, including every rejection reason, total trip seconds and trips per year.`));
    if (diff.length) {
      const why = el('p', { class: 'table-note' }, c);
      why.textContent = `The ${diff.length === 1 ? 'one' : diff.length} that differs: ${diff.map((m) => m.label).join(', ')}. ` +
        'Weather days, wet days and rainfall match; from 2017 on, each yearly temperature total differs by 6 to 8 °C ' +
        '(about 0.02 °C a day) because each engine downloaded the weather on a different day. Trips and every trip rule match exactly.';
    }
    const det = el('details', { class: 'table-view' }, c);
    el('summary', null, det, `Show all ${comp.total} metrics`);
    const scroll = el('div', { class: 'table-scroll' }, det);
    table(scroll, ['Metric', 'Databricks', 'Snowflake', 'Same'], comp.metrics.map((m) => ({
      className: m.same ? '' : 'differs',
      cells: [m.label, fmt(m.databricks), fmt(m.snowflake), m.same ? '✓' : '✗'],
    })), [1, 2]);

    // ---- airflow
    const t = document.getElementById('card-tasks');
    const tasks = d.airflow.tasks.map(([name, s]) => ({ label: name, value: s, text: s + ' s', tone: 's1' }));
    tasks.push({ label: 'monitor', value: d.airflow.monitor_seconds, text: '~' + d.airflow.monitor_seconds + ' s', tone: 's3' });
    bars(t, tasks);
    el('p', { class: 'table-note' }, t, `load → dbt run → dbt test took ${Math.floor(d.airflow.run_seconds / 60)} min ${d.airflow.run_seconds % 60} s; the monitor task (added later) took about ${d.airflow.monitor_seconds} s in its own run.`);

    const r = document.getElementById('card-reliability');
    const lim = d.airflow.time_limits_minutes;
    facts(r, [
      ['Retries', `${d.airflow.retries} per task, ${d.airflow.retry_minutes} minutes apart (not for the monitor: its answer would not change)`],
      ['Time limits', `load ${lim.load_bronze} min, dbt run ${lim.dbt_run} min, dbt test ${lim.dbt_test} min, monitor ${lim.monitor} min; ${d.airflow.run_limit_minutes} min per run`],
      ['Alert', 'an e-mail when a task fails for the last time'],
    ]);
    const ul = el('ul', { class: 'checklist' }, r);
    for (const a of d.alerts) el('li', null, ul, a);

    // ---- monitor
    const m = document.getElementById('card-monitor');
    el('p', { class: 'compare-summary' }, m).innerHTML =
      `<strong>${d.monitor.checks.filter((x) => x.status === 'OK').length} of ${d.monitor.checks.length} OK</strong> in run <code>${d.monitor.run_id}</code>`;
    table(m, ['Status', 'Check', 'Result'], d.monitor.checks.map((x) => ({
      cells: [pill(x.status), x.check.replace(/_/g, ' '), x.detail],
    })), []);

    // ---- api latency
    const a = document.getElementById('card-latency');
    const rows = [];
    for (const [source, label] of [['snowflake', 'Snowflake'], ['snapshot', 'Snapshot']]) {
      for (const e of d.api[source].endpoints) {
        rows.push({ cells: [label, e.endpoint.split('?')[0], ms(e.first_ms), ms(e.p50_ms), ms(e.p95_ms), String(e.errors)] });
      }
    }
    const wrap = el('div', { class: 'table-scroll tall' }, a);
    table(wrap, ['Source', 'Endpoint', 'First request', 'Repeat p50', 'Repeat p95', 'Errors'], rows, [2, 3, 4, 5]);
    el('p', { class: 'table-note' }, a,
      `${fmt(d.api.requests)} repeat requests in total (${d.api.snowflake.requests_per_endpoint} per endpoint and source), ${d.api.errors} errors. ` +
      'Snapshot: the API was started with its key file removed, so Snowflake could not be reached; it switched to the saved snapshot by itself and kept answering.');

    // ---- sample answer
    const s = document.getElementById('card-sample');
    el('pre', { class: 'json' }, s, JSON.stringify({ data: d.api.sample, meta: { source: 'snowflake', cached: false } }, null, 2));

    // ---- cost
    const k = document.getElementById('card-cost');
    bars(k, d.cost.warehouses.map(([name, v]) => ({ label: name, value: v, text: v.toFixed(4), tone: 's1' })));
    el('p', { class: 'table-note' }, k, `CITIBIKE_WH ran the loader, dbt, Airflow, the API and the monitor; COMPUTE_WH ran the Snowsight worksheets. ` +
      `Total ${d.cost.total} credits (about $${d.cost.usd.toFixed(2)} at $${d.cost.usd_per_credit} per credit), ${d.cost.period}.`);

    document.getElementById('v2-foot').textContent =
      `Numbers recorded ${d.recorded_on}; page data built ${d.built_on}. Tests on every push: ` +
      `${d.tests.python_unit} Python unit, ${d.tests.api} API and ${d.tests.airflow_dag} Airflow DAG tests.`;
  }

  fetch('data/v2.json')
    .then((res) => { if (!res.ok) throw new Error(res.status); return res.json(); })
    .then(render)
    .catch((err) => {
      document.getElementById('v2-note').textContent = 'The v2 numbers could not be loaded (' + err.message + ').';
    });
})();
