import { useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { Icon } from './Icons.jsx';
import { fmtNum, fmtMoney, fmtInt, HEALTH_META, toNumber } from '../constants.js';

export function StepHeading({ eyebrow, title, description, children, icon }) {
  return (
    <div className="step-heading">
      <div className="step-heading-copy">
        <div className="eyebrow-line">
          {icon ? <Icon name={icon} size={13} /> : null}
          {eyebrow}
        </div>
        <h2 className="step-title">{title}</h2>
        {description ? <p className="step-desc">{description}</p> : null}
      </div>
      {children ? <div className="step-heading-actions">{children}</div> : null}
    </div>
  );
}

export function Modal({ open, title, subtitle, onClose, children, footer, width = 720, className = '' }) {
  const panelRef = useRef(null);
  const titleId = useRef(`modal-title-${Math.random().toString(36).slice(2, 9)}`);

  useEffect(() => {
    if (!open) return undefined;
    const onKeyDown = (event) => {
      if (event.key === 'Escape') {
        event.stopPropagation();
        onClose?.();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const timer = window.setTimeout(() => panelRef.current?.focus?.(), 30);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      document.body.style.overflow = prevOverflow;
      window.clearTimeout(timer);
    };
  }, [open, onClose]);

  if (!open) return null;

  return createPortal(
    <div
      className="modal-backdrop"
      role="presentation"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose?.();
      }}
    >
      <div
        className={`modal-panel ${className}`.trim()}
        style={{ maxWidth: width }}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId.current}
        tabIndex={-1}
        ref={panelRef}
      >
        <header className="modal-head">
          <div>
            <div className="eyebrow-line modal-eyebrow">{subtitle || 'GLOBALVERTICAL'}</div>
            <h3 id={titleId.current} className="modal-title">
              {title}
            </h3>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="关闭弹窗">
            <Icon name="close" size={19} />
          </button>
        </header>
        <div className="modal-body">{children}</div>
        {footer ? <footer className="modal-foot">{footer}</footer> : null}
      </div>
    </div>,
    document.body,
  );
}

export function Spinner({ size = 18, label }) {
  return (
    <span className={`spinner-wrap ${label ? 'with-label' : ''}`} role={label ? 'status' : undefined}>
      <span className="spinner" style={{ width: size, height: size }} aria-hidden="true" />
      {label ? <span>{label}</span> : null}
    </span>
  );
}

export function HealthBadge({ health, reasons, showLabel = true }) {
  const meta = HEALTH_META[health] || HEALTH_META.none;
  return (
    <span
      className={`health-badge health-${meta.tone}`}
      title={reasons && reasons.length ? reasons.join('；') : meta.label}
    >
      <span className="health-dot" aria-hidden="true" />
      {showLabel ? meta.label : null}
    </span>
  );
}

/** 总箱单表格中的健康度单元格：hover 有 title，点击可展开 reasons */
export function HealthCell({ health, reasons }) {
  const meta = HEALTH_META[health] || HEALTH_META.none;
  const list = Array.isArray(reasons) ? reasons.filter(Boolean) : [];
  if (!list.length) {
    return (
      <span className={`health-badge health-${meta.tone}`} title={meta.label}>
        <span className="health-dot" aria-hidden="true" />
        {meta.label}
      </span>
    );
  }
  return (
    <details className="health-details" title={list.join('；')}>
      <summary>
        <span className={`health-badge health-${meta.tone}`}>
          <span className="health-dot" aria-hidden="true" />
          {meta.label}
        </span>
      </summary>
      <ul className="health-reasons">
        {list.map((reason, idx) => (
          <li key={idx}>{reason}</li>
        ))}
      </ul>
    </details>
  );
}

export function CheckField({ checked, onChange, label, hint, disabled, name }) {
  return (
    <label className={`check-field ${disabled ? 'is-disabled' : ''}`.trim()}>
      <input
        type="checkbox"
        name={name}
        checked={Boolean(checked)}
        onChange={(event) => onChange?.(event.target.checked)}
        disabled={disabled}
      />
      <span className="check-copy">
        <span className="check-label">{label}</span>
        {hint ? <span className="check-hint">{hint}</span> : null}
      </span>
    </label>
  );
}

export function Metric({ label, value, unit, hint, tone = 'default', icon, children }) {
  return (
    <div className={`metric metric-${tone}`}>
      <div className="metric-label">
        {icon ? <Icon name={icon} size={14} /> : null}
        {label}
      </div>
      <div className="metric-value">
        <span>{value}</span>
        {unit ? <small>{unit}</small> : null}
      </div>
      {hint ? <div className="metric-hint">{hint}</div> : null}
      {children}
    </div>
  );
}

/** 重货提醒：LCL 估算 vs 1×20GP 整柜（推荐步骤与 3D 装柜步骤共用） */
export function WeightBranchCard({ branch, currency = 'USD' }) {
  if (!branch) return null;
  const lcl = branch.lcl || {};
  const gp = branch.one_20gp || {};
  const cur = currency || 'USD';
  const reasons = Array.isArray(branch.reasons) ? branch.reasons : [];
  return (
    <section className="weight-branch" aria-label="重货 LCL 与 20GP 对比提醒">
      <div className="weight-branch-head">
        <span className="weight-icon">
          <Icon name="alert" size={19} />
        </span>
        <div>
          <div className="weight-title">重货提醒：LCL 按体积重择大计费，可能不经济</div>
          <p className="weight-message">
            {branch.message ||
              '剩余货物虽低于 LCL 阈值，但属于重货或重量接近箱型载重。请同时比较 LCL 估算与 1×20GP 整柜。'}
          </p>
        </div>
      </div>
      {reasons.length ? (
        <ul className="weight-reasons">
          {reasons.map((reason, idx) => (
            <li key={idx}>{reason}</li>
          ))}
        </ul>
      ) : null}
      <div className="compare-grid">
        <div className="compare-box">
          <div className="compare-head">
            <span className="compare-kicker">LCL 估算</span>
            <span className="compare-cost">
              {lcl.estimated_cost != null ? fmtMoney(lcl.estimated_cost, cur) : '未填 LCL 单价'}
            </span>
          </div>
          <dl className="compare-list">
            <div>
              <dt>剩余体积</dt>
              <dd>{fmtNum(lcl.volume_cbm, 3)} CBM</dd>
            </div>
            <div>
              <dt>剩余重量</dt>
              <dd>{fmtNum(lcl.weight_kg, 1)} kg</dd>
            </div>
            <div>
              <dt>货物密度</dt>
              <dd>{lcl.density_kg_per_cbm != null ? `${fmtNum(lcl.density_kg_per_cbm, 1)} kg/CBM` : '—'}</dd>
            </div>
            <div>
              <dt>计费体积</dt>
              <dd>{fmtNum(lcl.chargeable_cbm, 2)} CBM</dd>
            </div>
            <div>
              <dt>LCL 单价</dt>
              <dd>{lcl.unit_price != null ? `${fmtNum(lcl.unit_price, 2)} ${cur}/CBM` : '未填'}</dd>
            </div>
          </dl>
          {lcl.chargeable_basis ? <p className="compare-note">计费依据：{lcl.chargeable_basis}</p> : null}
        </div>

        <div className={`compare-box ${gp.feasible === false ? 'compare-bad' : ''}`.trim()}>
          <div className="compare-head">
            <span className="compare-kicker">1×20GP 整柜</span>
            <span className="compare-cost">
              {gp.estimated_cost != null ? fmtMoney(gp.estimated_cost, cur) : '未填 20GP 包箱价'}
            </span>
          </div>
          <div className={`feasible-flag ${gp.feasible === false ? 'is-bad' : 'is-ok'}`}>
            <Icon name={gp.feasible === false ? 'alert' : 'check'} size={13} />
            {gp.feasible === false ? '装不下剩余货物' : '可装下剩余货物'}
            <span className="feasible-checks">
              {gp.fits_volume === false ? '容积不足' : gp.fits_volume === true ? '容积足够' : ''}
              {gp.fits_volume != null && gp.fits_weight != null ? ' · ' : ''}
              {gp.fits_weight === false ? '载重不足' : gp.fits_weight === true ? '载重足够' : ''}
            </span>
          </div>
          <dl className="compare-list">
            <div>
              <dt>有效容积</dt>
              <dd>{fmtNum(gp.effective_volume_cbm, 2)} CBM</dd>
            </div>
            <div>
              <dt>最大载重</dt>
              <dd>{fmtInt(gp.max_payload_kg)} kg</dd>
            </div>
            <div>
              <dt>包箱价</dt>
              <dd>{gp.price != null ? fmtMoney(gp.price, cur) : '未填'}</dd>
            </div>
          </dl>
          {gp.note ? <p className="compare-note">{gp.note}</p> : null}
        </div>
      </div>
      <p className="rough-note">
        费用为粗略估算（币种：{cur}），按你填写的单价计算；未计最低计费、目的港费用与附加费，请以实际报价为准。
      </p>
    </section>
  );
}

/** cost.lcl_vs_20gp 粗略对比 */
export function LclVs20GpCard({ comparison, currency = 'USD' }) {
  if (!comparison) return null;
  const lcl = comparison.lcl_estimate || {};
  const gp = comparison.one_20gp_estimate || {};
  const cur = currency || 'USD';
  const cheaperLabel =
    comparison.cheaper === 'LCL'
      ? '粗略估算：LCL 更低'
      : comparison.cheaper === '20GP'
        ? '粗略估算：1×20GP 更低'
        : comparison.cheaper === 'same'
          ? '粗略估算：二者相近'
          : '价格不完整，无法判断孰低';
  const missing = Array.isArray(comparison.missing_prices) ? comparison.missing_prices : [];
  return (
    <section className="lcl-compare" aria-label="LCL 与 20GP 粗略对比">
      <div className="lcl-compare-head">
        <span className="compare-kicker">LCL vs 1×20GP 粗略对比</span>
        <span className={`badge ${comparison.cheaper ? 'badge-info' : 'badge-neutral'}`}>{cheaperLabel}</span>
      </div>
      <div className="compare-grid compact">
        <div className="compare-box">
          <div className="compare-head">
            <span className="compare-kicker">LCL 估算</span>
            <span className="compare-cost">
              {lcl.estimated_cost != null ? fmtMoney(lcl.estimated_cost, cur) : '未填 LCL 单价'}
            </span>
          </div>
          <dl className="compare-list">
            <div>
              <dt>计费体积</dt>
              <dd>{fmtNum(lcl.chargeable_cbm, 2)} CBM</dd>
            </div>
            <div>
              <dt>单价</dt>
              <dd>{lcl.unit_price != null ? `${fmtNum(lcl.unit_price, 2)} ${cur}/CBM` : '未填'}</dd>
            </div>
          </dl>
          {lcl.basis ? <p className="compare-note">{lcl.basis}</p> : null}
        </div>
        <div className={`compare-box ${gp.feasible === false ? 'compare-bad' : ''}`.trim()}>
          <div className="compare-head">
            <span className="compare-kicker">1×20GP 整柜</span>
            <span className="compare-cost">
              {gp.estimated_cost != null ? fmtMoney(gp.estimated_cost, cur) : '未填 20GP 包箱价'}
            </span>
          </div>
          <div className={`feasible-flag ${gp.feasible ? 'is-ok' : 'is-bad'}`}>
            <Icon name={gp.feasible ? 'check' : 'alert'} size={13} />
            {gp.feasible ? '可装下剩余货物' : '装不下剩余货物'}
          </div>
          {gp.note ? <p className="compare-note">{gp.note}</p> : null}
        </div>
      </div>
      {missing.length ? <p className="compare-note">缺少价格：{missing.join('、')}，未填写价格时不做金额推断。</p> : null}
      <p className="rough-note">{comparison.note || '未填写价格时不做金额推断；所有金额均为按用户输入单价计算的粗略估算。'}</p>
    </section>
  );
}

export function EmptyState({ icon = 'box', title, children, action, tone = 'default' }) {
  return (
    <div className={`empty-state empty-${tone}`}>
      <span className="empty-icon">
        <Icon name={icon} size={28} />
      </span>
      <h3>{title}</h3>
      {children ? <div className="empty-copy">{children}</div> : null}
      {action ? <div className="empty-action">{action}</div> : null}
    </div>
  );
}

export function RoughNote({ children }) {
  return <p className="rough-note">{children}</p>;
}

export function numberOrDash(value, digits = 2) {
  const n = toNumber(value);
  return n === null ? '—' : fmtNum(n, digits);
}
