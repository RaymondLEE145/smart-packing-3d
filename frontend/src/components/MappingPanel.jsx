import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { apiDelete, apiGet, apiPatch, apiPost } from '../api.js';
import { FIELD_META, FIELD_LABEL, fmtDateTime, splitList } from '../constants.js';
import { Icon } from './Icons.jsx';
import { EmptyState, Modal, Spinner } from './ui.jsx';

function initialAliasMap(aliases) {
  const out = {};
  FIELD_META.forEach((field) => {
    const values = aliases && Array.isArray(aliases[field.key]) ? aliases[field.key] : [];
    out[field.key] = values.join(', ');
  });
  return out;
}

export default function MappingPanel({ suppliers, supplierId, onSupplierChange, reloadKey = 0, notify }) {
  const [mappings, setMappings] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [editor, setEditor] = useState(null); // { mode, mapping }
  const [form, setForm] = useState({ name: '', aliases: {} });
  const [formError, setFormError] = useState('');
  const [saving, setSaving] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState(null);
  const [deleting, setDeleting] = useState(false);
  const seqRef = useRef(0);

  const loadMappings = useCallback(async () => {
    if (!supplierId) {
      setMappings([]);
      setError('');
      setLoading(false);
      return;
    }
    const seq = ++seqRef.current;
    setLoading(true);
    setError('');
    try {
      const data = await apiGet(`/api/template-mappings?supplier_id=${encodeURIComponent(supplierId)}`);
      if (seq === seqRef.current) setMappings(Array.isArray(data) ? data : []);
    } catch (err) {
      if (seq === seqRef.current) setError(err?.message || '加载字段映射失败');
    } finally {
      if (seq === seqRef.current) setLoading(false);
    }
  }, [supplierId]);

  useEffect(() => {
    loadMappings();
  }, [loadMappings, reloadKey]);

  const selectedSupplier = useMemo(
    () => suppliers.find((s) => String(s.id) === String(supplierId)) || null,
    [suppliers, supplierId],
  );

  const openCreate = () => {
    setFormError('');
    setForm({ name: '手工映射', aliases: initialAliasMap({}) });
    setEditor({ mode: 'create', mapping: null });
  };

  const openEdit = (mapping) => {
    setFormError('');
    setForm({ name: mapping.name || '', aliases: initialAliasMap(mapping.aliases || {}) });
    setEditor({ mode: 'edit', mapping });
  };

  const closeEditor = () => {
    if (saving) return;
    setEditor(null);
    setFormError('');
  };

  const setAliasValue = (key, value) => {
    setForm((prev) => ({ ...prev, aliases: { ...prev.aliases, [key]: value } }));
  };

  const filledCount = useMemo(
    () => FIELD_META.filter((field) => (form.aliases[field.key] || '').trim() !== '').length,
    [form.aliases],
  );

  const handleSave = async () => {
    if (!editor) return;
    setFormError('');
    const name = form.name.trim();
    if (!name) {
      setFormError('请填写映射名称，例如“明辉家具厂 2025 箱单格式”。');
      return;
    }
    const aliases = {};
    for (const field of FIELD_META) {
      const raw = form.aliases[field.key] || '';
      const values = splitList(raw);
      if (values.some((v) => v.length > 120)) {
        setFormError(`“${field.label}”中有别名超过 120 个字符，请精简后再保存。`);
        return;
      }
      if (values.length) aliases[field.key] = values;
    }
    if (!Object.keys(aliases).length) {
      setFormError('至少填写一个字段别名，否则映射没有意义。');
      return;
    }
    setSaving(true);
    try {
      if (editor.mode === 'create') {
        await apiPost('/api/template-mappings', {
          supplier_id: Number(supplierId),
          name,
          aliases,
        });
        notify?.('字段别名映射已新建，下次识别该供应商箱单时会优先复用。', 'success');
      } else {
        await apiPatch(`/api/template-mappings/${editor.mapping.id}`, { name, aliases });
        notify?.('字段别名映射已更新。', 'success');
      }
      setEditor(null);
      await loadMappings();
    } catch (err) {
      setFormError(err?.message || '保存映射失败');
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async () => {
    if (!deleteTarget) return;
    setDeleting(true);
    try {
      await apiDelete(`/api/template-mappings/${deleteTarget.id}`);
      setDeleteTarget(null);
      notify?.('字段别名映射已删除。', 'success');
      await loadMappings();
    } catch (err) {
      notify?.(err?.message || '删除映射失败', 'error');
    } finally {
      setDeleting(false);
    }
  };

  return (
    <section className="card card-pad mapping-panel">
      <div className="panel-head">
        <div>
          <div className="eyebrow-line">FIELD ALIASES</div>
          <h3 className="panel-title">供应商字段别名映射</h3>
          <p className="panel-desc">
            上传成功后系统会自动保存该供应商的字段别名映射，下次识别优先复用。这里可以查看自动保存的映射，也可以手工补充或修改；
            <strong>不同供应商的映射严格隔离</strong>。
          </p>
        </div>
        <div className="panel-head-actions">
          <label className="inline-select">
            <span>供应商</span>
            <select
              className="select select-sm"
              value={supplierId || ''}
              onChange={(event) => onSupplierChange?.(event.target.value)}
              disabled={!suppliers.length}
            >
              {!suppliers.length ? <option value="">暂无供应商</option> : null}
              {suppliers.map((supplier) => (
                <option key={supplier.id} value={supplier.id}>
                  {supplier.name}
                </option>
              ))}
            </select>
          </label>
          <button type="button" className="btn btn-secondary btn-sm" onClick={openCreate} disabled={!supplierId}>
            <Icon name="plus" size={15} />
            新建映射
          </button>
        </div>
      </div>

      {!suppliers.length ? (
        <EmptyState icon="link" title="还没有供应商">
          在上方新建供应商并上传箱单后，系统会自动为它保存字段别名映射。
        </EmptyState>
      ) : loading ? (
        <div className="loading-inline">
          <Spinner label={`正在加载${selectedSupplier ? `“${selectedSupplier.name}”` : ''}的字段映射…`} />
        </div>
      ) : error ? (
        <div className="alert alert-error" role="alert">
          <Icon name="alert" size={18} />
          <div className="alert-body">
            <strong>加载映射失败</strong>
            <span>{error}</span>
          </div>
          <button type="button" className="btn btn-secondary btn-sm" onClick={loadMappings}>
            <Icon name="refresh" size={14} />
            重试
          </button>
        </div>
      ) : mappings.length === 0 ? (
        <EmptyState icon="link" title="暂无字段映射">
          上传该供应商的箱单并识别成功后，系统会自动保存识别到的字段别名；也可以点击右上角“新建映射”手工维护。
        </EmptyState>
      ) : (
        <div className="mapping-list">
          {mappings.map((mapping) => {
            const entries = Object.entries(mapping.aliases || {});
            return (
              <article className="mapping-card" key={mapping.id}>
                <header className="mapping-card-head">
                  <div className="mapping-title-wrap">
                    <h4>{mapping.name}</h4>
                    <div className="mapping-meta">
                      <span className={`badge ${mapping.source === 'auto' ? 'badge-info' : 'badge-manual'}`}>
                        {mapping.source === 'auto' ? '自动保存' : '手工维护'}
                      </span>
                      <span>已使用 {mapping.use_count ?? 0} 次</span>
                      {mapping.last_used_at ? <span>最近使用：{fmtDateTime(mapping.last_used_at)}</span> : null}
                    </div>
                  </div>
                  <div className="mapping-actions">
                    <button type="button" className="btn btn-secondary btn-sm" onClick={() => openEdit(mapping)}>
                      <Icon name="edit" size={14} />
                      编辑
                    </button>
                    <button type="button" className="btn btn-danger btn-sm" onClick={() => setDeleteTarget(mapping)}>
                      <Icon name="trash" size={14} />
                      删除
                    </button>
                  </div>
                </header>
                {entries.length ? (
                  <div className="alias-chips">
                    {entries.map(([key, values]) => (
                      <div className="alias-chip" key={key}>
                        <span className="alias-field">{FIELD_LABEL[key] || key}</span>
                        <span className="alias-values">{(Array.isArray(values) ? values : []).join(' / ')}</span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="muted small">该映射还没有字段别名。</p>
                )}
                {Array.isArray(mapping.header_examples) && mapping.header_examples.length ? (
                  <p className="mapping-foot">识别到的表头样例：{mapping.header_examples.slice(0, 12).join('、')}</p>
                ) : null}
              </article>
            );
          })}
        </div>
      )}

      <Modal
        open={Boolean(editor)}
        title={editor?.mode === 'create' ? '新建字段别名映射' : '编辑字段别名映射'}
        subtitle={selectedSupplier ? `供应商 · ${selectedSupplier.name}` : '供应商字段别名'}
        onClose={closeEditor}
        width={900}
        footer={
          <div className="modal-actions-between">
            <span className="muted small">已填写 {filledCount} 个标准字段 · 别名用逗号分隔</span>
            <div className="modal-actions">
              <button type="button" className="btn btn-secondary" onClick={closeEditor} disabled={saving}>
                取消
              </button>
              <button type="button" className="btn btn-primary" onClick={handleSave} disabled={saving}>
                {saving ? <Spinner size={15} label="保存中…" /> : <Icon name="check" size={16} />}
                {saving ? null : '保存映射'}
              </button>
            </div>
          </div>
        }
      >
        {formError ? (
          <div className="alert alert-error modal-alert" role="alert">
            <Icon name="alert" size={17} />
            <div className="alert-body">
              <span>{formError}</span>
            </div>
          </div>
        ) : null}
        <div className="field">
          <label htmlFor="mapping-name">映射名称</label>
          <input
            id="mapping-name"
            className="input"
            value={form.name}
            maxLength={160}
            placeholder="例如：明辉家具 2025 箱单格式"
            onChange={(event) => setForm((prev) => ({ ...prev, name: event.target.value }))}
            disabled={saving}
          />
          <div className="field-hint">给这套供应商表头起一个好辨认的名字，例如“XX供应商 英文箱单”。</div>
        </div>
        <div className="alias-editor-head">
          <span>标准字段</span>
          <span>供应商箱单中可能出现的表头别名（逗号分隔，不区分大小写）</span>
        </div>
        <div className="alias-editor">
          {FIELD_META.map((field) => (
            <div className="alias-editor-row" key={field.key}>
              <label htmlFor={`alias-${field.key}`} className="alias-editor-label">
                <span>{field.label}</span>
                <code>{field.key}</code>
              </label>
              <input
                id={`alias-${field.key}`}
                className="input input-sm"
                value={form.aliases[field.key] || ''}
                placeholder={field.placeholder}
                onChange={(event) => setAliasValue(field.key, event.target.value)}
                disabled={saving}
              />
            </div>
          ))}
        </div>
        <div className="field-hint modal-foot-hint">
          例子：若供应商表头写“装箱数”和“PCS CTN”，在“每箱件数”里填“装箱数, PCS CTN”即可。别名会优先于系统默认别名匹配。
        </div>
      </Modal>

      <Modal
        open={Boolean(deleteTarget)}
        title="删除字段别名映射"
        subtitle="确认操作"
        onClose={() => (!deleting ? setDeleteTarget(null) : null)}
        width={460}
        footer={
          <div className="modal-actions modal-actions-end">
            <button type="button" className="btn btn-secondary" onClick={() => setDeleteTarget(null)} disabled={deleting}>
              取消
            </button>
            <button type="button" className="btn btn-danger-solid" onClick={handleDelete} disabled={deleting}>
              {deleting ? <Spinner size={15} label="删除中…" /> : <Icon name="trash" size={15} />}
              {deleting ? null : '确认删除'}
            </button>
          </div>
        }
      >
        <p className="modal-text">
          确定要删除映射“<strong>{deleteTarget?.name}</strong>”吗？删除后，该供应商下次上传箱单时将无法复用这套别名，但已识别的货行不会受影响。
        </p>
      </Modal>
    </section>
  );
}
