import { useMemo, useState } from 'react';
import { FIELD_LABEL, fmtNum, parseOptionalNumber, toNumber } from '../constants.js';
import { Icon } from './Icons.jsx';
import { CheckField, Modal, Spinner } from './ui.jsx';

function inputValue(value) {
  if (value === null || value === undefined) return '';
  return String(value);
}

function numbersEqual(a, b, epsilon = 1e-9) {
  if (a === null && b === null) return true;
  if (a === null || b === null) return false;
  return Math.abs(a - b) <= epsilon;
}

/**
 * 编辑全部可改字段。只有实际发生变化的字段才会 PATCH，避免无谓地把字段标记为“人工修正”。
 */
export default function LineEditModal({ line, onClose, onSubmit, onOpenRecommend }) {
  const [form, setForm] = useState(() => ({
    product_name: line.product_name || '',
    item_no: line.item_no || '',
    carton_no: line.carton_no || '',
    pcs_per_carton: inputValue(line.pcs_per_carton),
    carton_count: inputValue(line.carton_count ?? ''),
    length_cm: inputValue(line.length_cm),
    width_cm: inputValue(line.width_cm),
    height_cm: inputValue(line.height_cm),
    gross_weight_kg: inputValue(line.gross_weight_kg),
    declared_volume_cbm: inputValue(line.declared_volume_cbm),
    declared_weight_kg: inputValue(line.declared_weight_kg),
    unload_port: line.unload_port || '',
    stackable: Boolean(line.stackable),
    allow_rotate_90: Boolean(line.allow_rotate_90),
    allow_invert: Boolean(line.allow_invert),
  }));
  const [confirmCount, setConfirmCount] = useState(false);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  const setField = (key, value) => setForm((prev) => ({ ...prev, [key]: value }));

  const live = useMemo(() => {
    const l = parseOptionalNumber(form.length_cm);
    const w = parseOptionalNumber(form.width_cm);
    const h = parseOptionalNumber(form.height_cm);
    const gross = parseOptionalNumber(form.gross_weight_kg);
    const count = parseOptionalNumber(form.carton_count);
    const validDims = [l, w, h].every((v) => typeof v === 'number' && Number.isFinite(v) && v > 0);
    const validCount = typeof count === 'number' && Number.isFinite(count) && count > 0 && Number.isInteger(count);
    const unitVol = validDims ? (l * w * h) / 1000000 : null;
    const derivedVol = validDims && validCount ? unitVol * count : null;
    const derivedWeight =
      typeof gross === 'number' && Number.isFinite(gross) && gross > 0 && validCount ? gross * count : null;
    return { validDims, validCount, derivedVol, derivedWeight };
  }, [form.length_cm, form.width_cm, form.height_cm, form.gross_weight_kg, form.carton_count]);

  const buildPayload = () => {
    const errors = [];
    const payload = {};

    const productName = form.product_name.trim();
    if (!productName) errors.push('产品名称不能为空。');
    else if (productName !== (line.product_name || '')) payload.product_name = productName;

    const itemNo = form.item_no.trim();
    if (itemNo !== (line.item_no || '')) payload.item_no = itemNo || null;

    const cartonNo = form.carton_no.trim();
    if (cartonNo !== (line.carton_no || '')) payload.carton_no = cartonNo || null;

    const unloadPort = form.unload_port.trim();
    if (unloadPort !== (line.unload_port || '')) payload.unload_port = unloadPort || null;

    const pcs = parseOptionalNumber(form.pcs_per_carton);
    if (Number.isNaN(pcs)) errors.push('每箱件数必须是数字，留空表示未填写。');
    else if (pcs !== null && pcs < 0) errors.push('每箱件数不能为负数。');
    else if (!numbersEqual(pcs, toNumber(line.pcs_per_carton))) payload.pcs_per_carton = pcs;

    const countRaw = form.carton_count.trim();
    const count = Number(countRaw);
    if (countRaw === '' || !Number.isFinite(count) || !Number.isInteger(count) || count < 0) {
      errors.push('箱数必须是大于等于 0 的整数。');
    } else if (!numbersEqual(count, toNumber(line.carton_count))) {
      payload.carton_count = count;
    }

    const dimensionFields = [
      ['length_cm', '长'],
      ['width_cm', '宽'],
      ['height_cm', '高'],
    ];
    dimensionFields.forEach(([key, label]) => {
      const value = parseOptionalNumber(form[key]);
      if (Number.isNaN(value)) errors.push(`单箱${label}必须是数字，留空表示缺失。`);
      else if (value !== null && value <= 0) errors.push(`单箱${label}必须大于 0，留空表示缺失。`);
      else if (!numbersEqual(value, toNumber(line[key]))) payload[key] = value;
    });

    const gross = parseOptionalNumber(form.gross_weight_kg);
    if (Number.isNaN(gross)) errors.push('单箱毛重必须是数字，留空表示未填写。');
    else if (gross !== null && gross < 0) errors.push('单箱毛重不能为负数。');
    else if (!numbersEqual(gross, toNumber(line.gross_weight_kg))) payload.gross_weight_kg = gross;

    const declaredVolume = parseOptionalNumber(form.declared_volume_cbm);
    if (Number.isNaN(declaredVolume)) errors.push('标注行总体积必须是数字，留空表示未标注。');
    else if (declaredVolume !== null && declaredVolume < 0) errors.push('标注行总体积不能为负数。');
    else if (!numbersEqual(declaredVolume, toNumber(line.declared_volume_cbm))) payload.declared_volume_cbm = declaredVolume;

    const declaredWeight = parseOptionalNumber(form.declared_weight_kg);
    if (Number.isNaN(declaredWeight)) errors.push('标注行总重量必须是数字，留空表示未标注。');
    else if (declaredWeight !== null && declaredWeight < 0) errors.push('标注行总重量不能为负数。');
    else if (!numbersEqual(declaredWeight, toNumber(line.declared_weight_kg))) payload.declared_weight_kg = declaredWeight;

    if (form.stackable !== Boolean(line.stackable)) payload.stackable = form.stackable;
    if (form.allow_rotate_90 !== Boolean(line.allow_rotate_90)) payload.allow_rotate_90 = form.allow_rotate_90;
    if (form.allow_invert !== Boolean(line.allow_invert)) payload.allow_invert = form.allow_invert;

    if (confirmCount && !line.carton_count_confirmed && Number.isFinite(count) && count > 0) {
      payload.carton_count_confirmed = true;
    }

    return { payload, errors };
  };

  const handleSave = async () => {
    setError('');
    const { payload, errors } = buildPayload();
    if (errors.length) {
      setError(errors.join(' '));
      return;
    }
    if (!Object.keys(payload).length) {
      setError('没有需要保存的修改。可以修改字段，或仅在行内点击“确认箱数”。');
      return;
    }
    setSaving(true);
    try {
      await onSubmit(payload);
      onClose?.();
    } catch (err) {
      setError(err?.message || '保存失败，请稍后重试。');
    } finally {
      setSaving(false);
    }
  };

  const low = new Set(line.low_confidence_fields || []);

  return (
    <Modal
      open
      title="编辑货行"
      subtitle={`${line.supplier_name || '供应商'} · 行 #${line.id}`}
      onClose={() => {
        if (!saving) onClose?.();
      }}
      width={820}
      footer={
        <div className="modal-actions-between">
          <span className="muted small">仅提交发生变化的字段；修改后自动标记“人工修正”。</span>
          <div className="modal-actions">
            <button type="button" className="btn btn-secondary" onClick={onClose} disabled={saving}>
              取消
            </button>
            <button type="button" className="btn btn-primary" onClick={handleSave} disabled={saving}>
              {saving ? <Spinner size={15} label="保存中…" /> : <Icon name="check" size={16} />}
              {saving ? null : '保存修改'}
            </button>
          </div>
        </div>
      }
    >
      {error ? (
        <div className="alert alert-error modal-alert" role="alert">
          <Icon name="alert" size={17} />
          <div className="alert-body">
            <span>{error}</span>
          </div>
        </div>
      ) : null}

      <div className="edit-section">
        <div className="edit-section-title">
          <span>基础信息</span>
          {line.manual_corrected ? <span className="badge badge-manual">已人工修正</span> : null}
        </div>
        <div className="form-grid cols-2">
          <div className="field span-2">
            <label htmlFor="edit-product">产品名称 <span className="req">*</span></label>
            <input
              id="edit-product"
              className="input"
              value={form.product_name}
              onChange={(event) => setField('product_name', event.target.value)}
              disabled={saving}
            />
          </div>
          <div className="field">
            <label htmlFor="edit-item">
              货号 / 型号
              {low.has('item_no') ? <span className="low-tag">低置信度</span> : null}
            </label>
            <input
              id="edit-item"
              className="input"
              value={form.item_no}
              onChange={(event) => setField('item_no', event.target.value)}
              disabled={saving}
            />
          </div>
          <div className="field">
            <label htmlFor="edit-carton-no">
              箱号
              {low.has('carton_no') ? <span className="low-tag">低置信度</span> : null}
            </label>
            <input
              id="edit-carton-no"
              className="input"
              value={form.carton_no}
              placeholder="例如：1-30"
              onChange={(event) => setField('carton_no', event.target.value)}
              disabled={saving}
            />
          </div>
        </div>
      </div>

      <div className="edit-section">
        <div className="edit-section-title">
          <span>数量与箱数</span>
        </div>
        <div className="form-grid cols-2">
          <div className="field">
            <label htmlFor="edit-pcs">
              每箱件数
              {low.has('pcs_per_carton') || low.has('total_pcs') ? <span className="low-tag">低置信度</span> : null}
            </label>
            <input
              id="edit-pcs"
              type="number"
              step="any"
              min="0"
              className="input"
              value={form.pcs_per_carton}
              placeholder="未填写"
              onChange={(event) => setField('pcs_per_carton', event.target.value)}
              disabled={saving}
            />
          </div>
          <div className="field">
            <label htmlFor="edit-count">
              箱数 <span className="req">*</span>
              {!line.carton_count_confirmed ? <span className="badge badge-warn">待确认</span> : <span className="badge badge-ok">已确认</span>}
            </label>
            <input
              id="edit-count"
              type="number"
              step="1"
              min="0"
              className="input"
              value={form.carton_count}
              onChange={(event) => setField('carton_count', event.target.value)}
              disabled={saving}
            />
            <div className="field-hint">修改箱数后，系统会自动视为已确认箱数。</div>
          </div>
        </div>
        {!line.carton_count_confirmed ? (
          <CheckField
            checked={confirmCount}
            onChange={setConfirmCount}
            label="同时确认箱数（不修改数值）"
            hint="仅当箱数大于 0 时生效；确认后该行即可进入 3D 装柜（仍需无冲突且尺寸完整）。"
            disabled={saving}
          />
        ) : null}
      </div>

      <div className="edit-section">
        <div className="edit-section-title">
          <span>单箱尺寸与毛重</span>
        </div>
        <div className="form-grid cols-4">
          {[
            ['length_cm', '长', 'cm'],
            ['width_cm', '宽', 'cm'],
            ['height_cm', '高', 'cm'],
            ['gross_weight_kg', '单箱毛重', 'kg'],
          ].map(([key, label, unit]) => (
            <div className="field" key={key}>
              <label htmlFor={`edit-${key}`}>
                {label}（{unit}）
                {low.has(key) ? <span className="low-tag">低置信度</span> : null}
              </label>
              <input
                id={`edit-${key}`}
                type="number"
                step="any"
                min="0"
                className="input"
                value={form[key]}
                placeholder="未填写"
                onChange={(event) => setField(key, event.target.value)}
                disabled={saving}
              />
            </div>
          ))}
        </div>
        <p className="edit-live-note">
          按当前输入推算：行总体积{' '}
          <strong>{live.derivedVol != null ? `${fmtNum(live.derivedVol, 4)} CBM` : '无法推算（需尺寸与箱数）'}</strong>
          {' · '}行总重量 <strong>{live.derivedWeight != null ? `${fmtNum(live.derivedWeight, 2)} kg` : '无法推算（需毛重与箱数）'}</strong>
          。保存后系统会自动重算并重新判定体积/重量冲突。
        </p>
      </div>

      <div className="edit-section">
        <div className="edit-section-title">
          <span>箱单标注总计</span>
        </div>
        <div className="form-grid cols-2">
          <div className="field">
            <label htmlFor="edit-declared-volume">标注行总体积（CBM）</label>
            <input
              id="edit-declared-volume"
              type="number"
              step="any"
              min="0"
              className="input"
              value={form.declared_volume_cbm}
              placeholder="未标注则留空"
              onChange={(event) => setField('declared_volume_cbm', event.target.value)}
              disabled={saving}
            />
            <div className="field-hint">留空时会使用推算值，不产生冲突。</div>
          </div>
          <div className="field">
            <label htmlFor="edit-declared-weight">标注行总重量（kg）</label>
            <input
              id="edit-declared-weight"
              type="number"
              step="any"
              min="0"
              className="input"
              value={form.declared_weight_kg}
              placeholder="未标注则留空"
              onChange={(event) => setField('declared_weight_kg', event.target.value)}
              disabled={saving}
            />
            <div className="field-hint">标注值与推算值差异超容差时，需要在行内显式选择采用值。</div>
          </div>
        </div>
      </div>

      <div className="edit-section">
        <div className="edit-section-title">
          <span>装柜属性</span>
        </div>
        <div className="form-grid cols-2">
          <div className="field">
            <label htmlFor="edit-port">卸货港</label>
            <input
              id="edit-port"
              className="input"
              value={form.unload_port}
              placeholder="例如：悉尼"
              onChange={(event) => setField('unload_port', event.target.value)}
              disabled={saving}
            />
            <div className="field-hint">用于卸货港顺序约束；同一港口名称请保持一致。</div>
          </div>
          <div className="check-group">
            <CheckField
              checked={form.stackable}
              onChange={(value) => setField('stackable', value)}
              label="可堆叠"
              hint="不允许时，该货物上方不会再放其他箱子。"
              disabled={saving}
            />
            <CheckField
              checked={form.allow_rotate_90}
              onChange={(value) => setField('allow_rotate_90', value)}
              label="允许水平旋转 90°"
              hint="允许在柜宽/柜长方向调换长宽。"
              disabled={saving}
            />
            <CheckField
              checked={form.allow_invert}
              onChange={(value) => setField('allow_invert', value)}
              label="可倒置"
              hint="允许上下颠倒摆放（一般易碎品不建议）。"
              disabled={saving}
            />
          </div>
        </div>
      </div>
    </Modal>
  );
}
