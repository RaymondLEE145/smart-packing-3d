// Real HTTP end-to-end smoke: real API + Redis + Celery worker + SQLite.
// Usage: node scripts/e2e_http.mjs [baseUrl]
const base = (process.argv[2] || 'http://127.0.0.1:8000').replace(/\/$/, '');
const json = async (res) => {
  const t = await res.text();
  try { return JSON.parse(t); } catch { return { _raw: t.slice(0, 500) }; }
};
async function api(path, opts = {}) {
  const r = await fetch(base + path, opts);
  const d = await json(r);
  if (!r.ok) throw new Error(`${opts.method || 'GET'} ${path} -> ${r.status}: ${JSON.stringify(d).slice(0, 600)}`);
  return d;
}
const supplier = await api('/api/suppliers', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: `示例供应商${Date.now().toString().slice(-5)}` }) });
const sampleRes = await fetch(base + '/api/templates/sample');
const sample = Buffer.from(await sampleRes.arrayBuffer());
const fd = new FormData();
fd.append('files', new Blob([sample], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }), '示例箱单.xlsx');
fd.append('supplier_id', String(supplier.id));
fd.append('shipment_name', `HTTP真实链路-${new Date().toISOString().slice(11, 19)}`);
const up = await api('/api/files/upload', { method: 'POST', body: fd });
console.log('upload', JSON.stringify({ task_id: up.task_id, shipment_id: up.shipment_id, files: up.files.map(f => ({ id: f.upload_file_id, dup: f.duplicate })) }));
// SSE progress
const es = await fetch(`${base}/api/tasks/${up.task_id}/events`);
const reader = es.body.getReader();
let text = '';
while (true) {
  const { value, done } = await reader.read();
  if (done) break;
  text += new TextDecoder().decode(value);
  if (text.includes('"status": "done"') || text.includes('"status": "failed"')) break;
}
console.log('sse events', text.split('\n').filter(l => l.startsWith('event:') || l.startsWith('data:')).slice(0, 8).join(' | ').slice(0, 700));
const task = await api(`/api/tasks/${up.task_id}`);
console.log('task', task.status, task.progress, task.message, 'result', JSON.stringify(task.result)?.slice(0, 300));
if (task.status !== 'done') throw new Error('parse task failed: ' + task.error);
const shipment = await api(`/api/shipments/${up.shipment_id}`);
console.log('shipment', shipment.name, 'lines', shipment.lines.length, 'cartons', shipment.total_cartons, 'cbm', shipment.total_volume_cbm, 'kg', shipment.total_weight_kg, 'blocked', shipment.blocked_count, 'issues', shipment.issue_count);
const rec = await api('/api/plans/recommend', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ shipment_id: up.shipment_id, selected_strategy: 'A', options: { lcl_price_per_cbm: 95, container20_price: 1800, container_prices: { '40GP': 2800, '40HQ': 3300 } } }) });
console.log('RECOMMEND', rec.id, 'A:', rec.recommendation.strategies.A.summary, '| B:', rec.recommendation.strategies.B.summary);
const packed = await api(`/api/plans/${rec.id}/pack`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ strategy: 'A' }) });
console.log('PACK', packed.status, packed.packed_label, 'containers', packed.containers.map(c => `${c.container_no}:${c.code}:${c.loaded_carton_count}箱:${c.loaded_volume_cbm}CBM:${c.health}:cg=${c.cg.longitudinal_position_pct}%`).join(' | '));
console.log('unpacked', packed.unpacked_items.length, 'summary', JSON.stringify(packed.summary_stats));
const xl = await fetch(`${base}/api/plans/${rec.id}/excel`);
const xb = Buffer.from(await xl.arrayBuffer());
console.log('EXCEL', xl.status, xb.length, xl.headers.get('content-disposition'));
const uni = await fetch(`${base}/api/shipments/${up.shipment_id}/unified-excel`);
const ub = Buffer.from(await uni.arrayBuffer());
console.log('UNIFIED', uni.status, ub.length, uni.headers.get('content-disposition'));
console.log('OPEN_URL', `${base}/?shipment=${up.shipment_id}&plan=${rec.id}`);
