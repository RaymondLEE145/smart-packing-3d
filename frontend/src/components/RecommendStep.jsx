import { useEffect, useMemo, useRef, useState } from 'react';
import { apiPatch, apiPost } from '../api.js';
import {
  HEALTH_META,
  ROLLING_ORDER,
  TRACE_ACTION_LABEL,
  fmtDateTime,
  fmtInt,
  fmtMoney,
  fmtNum,
  fmtPct,
  getBlockingReasons,
  isHardBlockedLine,
  parseOptionalNumber,
  splitList,
  strategyContainerLabel,
  strategyHealth,
  toNumber,
} from '../constants.js';
import { Icon } from './Icons.jsx';
import {
  EmptyState,
  HealthBadge,
  LclVs20GpCard,
  Modal,
  Spinner,
  StepHeading,
  WeightBranchCard,
} from './ui.jsx';

function strOf(value) {
  return value === null || value === undefined ? '' : String(value);
}

function makeLockState(opts) {
  const locks = { '20GP': '', '40GP': '', '40HQ': '' };
  (opts?.locks || []).forEach((item) => {
    if (item?.code && item.code in locks && Number(item.count) > 0) locks[item.code] = String(item.count);
  });
  return locks;
}

function makeOverrideState(opts, lines) {
  const out = {};
  Object.entries(opts?.carton_overrides || {}).forEach(([id, count]) => {
    if (Number(count) > 0) out[String(id)] = String(count);
  });
  (lines || []).forEach((line) => {
    const key = String(line.id);
    if (!(key in out) || isHardBlockedLine(line)) out[key] = isHardBlockedLine(line) ? '' : out[key] || '';
  });
  return out;
}

function initialSupplierOrder(opts, supplierNames) {
  const saved = (opts?.supplier_zone_order || []).filter((name) => supplierNames.includes(name));
  return [...new Set([...saved, ...supplierNames.filter((name) => !saved.includes(name))])];
}

function buildInitialForm(plan, shipment, settings, supplierNames) {
  const opts = plan?.options || {};
  const overrideRaw = makeOverrideState(opts, shipment.lines || []);
  (shipment.lines || []).forEach((line) => {
    const key = String(line.id);
    if (!(key in overrideRaw)) overrideRaw[key] = '';
  });
  return {
    lclThreshold: strOf(opts.lcl_threshold_cbm ?? settings?.lcl_threshold_cbm ?? 20),
    stackMax: strOf(opts.stack_max_layers ?? settings?.stack_max_layers ?? 8),
    packingMode: opts.packing_mode || 'balanced',
    currency: (opts.currency || 'USD').trim() || 'USD',
    lclPrice: strOf(opts.lcl_price_per_cbm),
    price20: strOf(opts.container_prices?.['20GP']),
    price40: strOf(opts.container_prices?.['40GP']),
    price40hq: strOf(opts.container_prices?.['40HQ']),
    weightRatio: strOf(opts.lcl_weight_ratio_kg_per_cbm ?? settings?.lcl_weight_ratio_kg_per_cbm ?? 1000),
    unloadOrder: Boolean(opts.unload_order),
    portOrderText: Array.isArray(opts.port_order) ? opts.port_order.join(', ') : '',
    supplierZoning: Boolean(opts.supplier_zoning),
    supplierOrder: initialSupplierOrder(opts, supplierNames),
    locks: makeLockState(opts),
    overrides: overrideRaw,
  };
}

function alertTone(level) {
  if (level === 'error') return 'error';
  if (level === 'info') return 'info';
  return 'warning';
}

function StrategyCard({ strategyKey, strategy, selected, onSelect, selectingKey, currency, locked }) {
  if (!strategy) {
    return (
      <article className="strategy-card strategy-missing">
        <EmptyState icon="sparkles" title={`方案${strategyKey} 缺失`}>
          推荐结果中没有找到方案{strategyKey} 的数据，请重新生成推荐。
        </EmptyState>
      </article>
    );
  }
  const health = strategyHealth(strategy);
  const healthMeta = HEALTH_META[health] || HEALTH_META.none;
  const healthReasons = (strategy.containers || []).flatMap((container) =>
    (container.health_reasons || []).map((reason) => `${container.container_no}：${reason}`),
  );
  const containerLabel = strategyContainerLabel(strategy);
  const lcl = strategy.lcl || null;
  const residual = strategy.residual_unplaced || null;
  const containers = strategy.containers || [];
  const containerCount = strategy.container_count ?? containers.length;
  const trace = Array.isArray(strategy.trace) ? strategy.trace : [];
  const cost = strategy.cost || null;

  let costText = '未填价格，不做金额推断';
  if (cost) {
    if (cost.estimated_total != null) costText = fmtMoney(cost.estimated_total, currency);
    else if (cost.containers_cost != null) costText = `${fmtMoney(cost.containers_cost, currency)}（整柜；LCL 未计价）`;
    else if (cost.container_lines?.length) costText = '整柜价格不完整，未做总额推断';
    else if (lcl?.recommended) costText = 'LCL 未计价，未做总额推断';
  }

  let remainderMain = '无剩余';
  let remainderSub = '全部已确认货物均已装入';
  if (lcl?.recommended) {
    remainderMain = `LCL ${fmtNum(lcl.volume_cbm, 3)} CBM`;
    remainderSub = `${fmtInt(lcl.carton_count)} 箱 · ${fmtNum(lcl.weight_kg, 1)} kg · 低于阈值`;
  } else if (residual) {
    remainderMain = `未装入 ${fmtInt(residual.carton_count)} 箱`;
    remainderSub = `${fmtNum(residual.volume_cbm, 3)} CBM · ${fmtNum(residual.weight_kg, 1)} kg`;
  }

  return (
    <article className={`strategy-card ${selected ? 'is-selected' : ''}`}>
      <header className="strategy-head">
        <div className="strategy-letter" aria-hidden="true">
          {strategyKey}
        </div>
        <div className="strategy-title-wrap">
          <div className="strategy-kicker">方案 {strategyKey}</div>
          <h3 className="strategy-title">{strategy.label || `方案${strategyKey}`}</h3>
        </div>
        <button
          type="button"
          className={`strategy-select ${selected ? 'is-selected' : ''}`}
          onClick={() => onSelect?.(strategyKey)}
          disabled={locked || selectingKey === strategyKey}
          aria-pressed={selected}
        >
          {selectingKey === strategyKey ? <Spinner size={13} /> : <Icon name={selected ? 'check' : 'target'} size={14} />}
          {selected ? '当前选中方案' : '设为当前方案'}
        </button>
      </header>

      <div className="strategy-hero">
        <div>
          <div className="mini-label">推荐柜型</div>
          <div className="hero-containers">{containerLabel}</div>
          <div className="hero-sub">共 {fmtInt(containerCount)} 个柜 · 健康度：{healthMeta.label}</div>
        </div>
        <div className="hero-health">
          <span className="mini-label">健康度</span>
          <HealthBadge health={health} reasons={healthReasons} />
        </div>
      </div>

      {containers.length ? (
        <div className="container-chips">
          {containers.map((container) => (
            <span
              className={`container-chip ${container.locked ? 'is-locked' : ''} ${container.health !== 'green' ? `chip-${container.health}` : ''}`}
              key={`${container.container_no}-${container.sequence}`}
              title={`${container.container_no} ${container.code} ${container.name || ''}${container.reason ? ` — ${container.reason}` : ''}`}
            >
              {container.locked ? <Icon name="lock" size={12} /> : null}
              {container.container_no} · {container.code}
              {container.locked ? ' · 锁定' : ''}
              {container.loaded_carton_count != null ? ` · ${fmtInt(container.loaded_carton_count)} 箱` : ''}
            </span>
          ))}
        </div>
      ) : null}

      <div className="strategy-stats">
        <div>
          <span>实际装入体积</span>
          <strong>
            {fmtNum(strategy.total_loaded_volume_cbm, 3)}
            <small>CBM</small>
          </strong>
        </div>
        <div>
          <span>实际装入重量</span>
          <strong>
            {fmtNum(strategy.total_loaded_weight_kg, 1)}
            <small>kg</small>
          </strong>
        </div>
        <div>
          <span>装入箱数</span>
          <strong>
            {fmtInt(strategy.loaded_carton_count)}
            <small>箱</small>
          </strong>
        </div>
        <div>
          <span>剩余 / LCL</span>
          <strong className="stat-small">{remainderMain}</strong>
          <em>{remainderSub}</em>
        </div>
      </div>

      <div className="strategy-cost-line">
        <div>
          <span className="mini-label">成本估算（粗略）</span>
          <strong>{costText}</strong>
        </div>
        <div className="cost-meta">
          <span className="rough-tag">粗略估算 · 币种 {currency}</span>
          {cost?.missing_container_prices?.length ? (
            <span className="badge badge-warn">缺包箱价：{cost.missing_container_prices.join('、')}</span>
          ) : null}
          {lcl?.recommended && cost && cost.lcl_cost == null ? <span className="badge badge-neutral">LCL 未填单价</span> : null}
        </div>
      </div>

      {lcl?.recommended ? <p className="strategy-lcl-note">{lcl.message}</p> : null}

      {healthReasons.length ? (
        <ul className={`strategy-health-reasons tone-${healthMeta.tone}`}>
          {healthReasons.map((reason, idx) => (
            <li key={idx}>{reason}</li>
          ))}
        </ul>
      ) : null}

      {strategy.weight_branch ? <WeightBranchCard branch={strategy.weight_branch} currency={currency} /> : null}
      {cost?.lcl_vs_20gp ? <LclVs20GpCard comparison={cost.lcl_vs_20gp} currency={currency} /> : null}

      {trace.length ? (
        <details className="trace-details">
          <summary>
            <span className="trace-summary-label">
              <Icon name="list" size={16} />
              推演过程（{trace.length} 步）
            </span>
            <span className="details-hint">按执行顺序的大白话步骤</span>
            <Icon name="chevronDown" size={16} className="details-chevron" />
          </summary>
          <ol className="trace-list">
            {trace.map((step, idx) => (
              <li key={`${step.seq ?? idx}-${idx}`}>
                <span className="trace-seq">{step.seq ?? idx + 1}</span>
                <div className="trace-content">
                  <span className="trace-action">{TRACE_ACTION_LABEL[step.action] || step.action}</span>
                  <p>{step.message}</p>
                </div>
              </li>
            ))}
          </ol>
        </details>
      ) : null}
    </article>
  );
}

function ContainerTypeModal({ containerType, onClose, onSave, saving, error, form, setForm }) {
  if (!containerType) return null;
  const nominal = parseOptionalNumber(form.nominal_volume_cbm);
  const cargo = parseOptionalNumber(form.max_cargo_cbm);
  const factor = parseOptionalNumber(form.effective_load_factor);
  const preview =
    Number.isFinite(nominal) && Number.isFinite(cargo) && Number.isFinite(factor)
      ? Math.min(nominal, cargo) * factor
      : null;
  const fields = [
    ['inner_length_cm', '内长', 'cm'],
    ['inner_width_cm', '内宽', 'cm'],
    ['inner_height_cm', '内高', 'cm'],
    ['nominal_volume_cbm', '公称容积', 'CBM'],
    ['max_cargo_cbm', '最大配货方数', 'CBM'],
    ['max_payload_kg', '最大载重', 'kg'],
    ['effective_load_factor', '有效装载率', '0.50–1.00'],
  ];
  return (
    <Modal
      open
      title={`修改 ${containerType.code} 箱型参数`}
      subtitle={containerType.name || '箱型基础数据'}
      onClose={() => {
        if (!saving) onClose?.();
      }}
      width={720}
      footer={
        <div className="modal-actions-between">
          <span className="muted small">保存后已有推荐结果不会自动更新，需要重新推荐。</span>
          <div className="modal-actions">
            <button type="button" className="btn btn-secondary" onClick={onClose} disabled={saving}>
              取消
            </button>
            <button type="button" className="btn btn-primary" onClick={onSave} disabled={saving}>
              {saving ? <Spinner size={15} label="保存中…" /> : <Icon name="check" size={16} />}
              {saving ? null : '保存箱型参数'}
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
      <div className="form-grid cols-3">
        {fields.map(([key, label, unit]) => (
          <div className="field" key={key}>
            <label htmlFor={`ctype-${key}`}>
              {label}（{unit}）
            </label>
            <input
              id={`ctype-${key}`}
              type="number"
              step="any"
              className="input"
              value={form[key] ?? ''}
              onChange={(event) => setForm((prev) => ({ ...prev, [key]: event.target.value }))}
              disabled={saving}
            />
          </div>
        ))}
        <div className="preview-box">
          <span>有效容积预览</span>
          <strong>{preview != null ? `${fmtNum(preview, 3)} CBM` : '—'}</strong>
          <small>= min(公称容积, 最大配货方数) × 有效装载率</small>
        </div>
      </div>
      <p className="modal-hint">
        有效装载率业务建议范围 0.78–0.85，允许 0.50–1.00，最多保留两位小数。修改箱型参数会影响后续推荐与装柜结果，但不会改动已有方案；
        保存后请重新生成推荐。
      </p>
    </Modal>
  );
}

export default function RecommendStep({
  shipment,
  settings,
  containerTypes,
  plan,
  notify,
  onPlanRecommended,
  onPlanUpdated,
  onPlanPacked,
  onContainerTypeUpdated,
}) {
  const supplierNames = useMemo(() => {
    const names = [];
    const add = (name) => {
      if (name && !names.includes(name)) names.push(name);
    };
    (shipment.suppliers || []).forEach((item) => add(item.supplier_name));
    (shipment.lines || []).forEach((line) => {
      add(line.supplier_name || `供应商 ${line.supplier_id}`);
    });
    return names;
  }, [shipment.suppliers, shipment.lines]);

  const [form, setForm] = useState(() => buildInitialForm(plan, shipment, settings, supplierNames));
  const [selectedStrategy, setSelectedStrategy] = useState(plan?.selected_strategy || 'A');
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [selecting, setSelecting] = useState(null);
  const [packing, setPacking] = useState(null);
  const [whatIfOpen, setWhatIfOpen] = useState((shipment.lines || []).length <= 12);
  const [dragIndex, setDragIndex] = useState(null);
  const [editingType, setEditingType] = useState(null);
  const [typeForm, setTypeForm] = useState({});
  const [typeError, setTypeError] = useState('');
  const [savingType, setSavingType] = useState(false);
  const [paramsStale, setParamsStale] = useState(false);
  const resultsRef = useRef(null);
  const lastPlanIdRef = useRef(plan?.id ?? null);

  const lines = shipment.lines || [];
  const busy = submitting || Boolean(packing) || Boolean(selecting);

  useEffect(() => {
    if (plan?.selected_strategy) setSelectedStrategy(plan.selected_strategy);
  }, [plan?.id, plan?.selected_strategy]);

  useEffect(() => {
    if (!plan?.id) return;
    if (lastPlanIdRef.current !== plan.id) {
      lastPlanIdRef.current = plan.id;
      resultsRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'start' });
    }
  }, [plan?.id]);

  const portsInForm = useMemo(() => splitList(form.portOrderText), [form.portOrderText]);
  const portSuggestions = useMemo(() => {
    const ports = [];
    lines.forEach((line) => {
      const port = (line.unload_port || '').trim();
      if (port && !ports.includes(port)) ports.push(port);
    });
    return ports;
  }, [lines]);

  const lclPriceVal = parseOptionalNumber(form.lclPrice);
  const price20Val = parseOptionalNumber(form.price20);
  const price40Val = parseOptionalNumber(form.price40);
  const price40hqVal = parseOptionalNumber(form.price40hq);
  const anyPriceFilled = [lclPriceVal, price20Val, price40Val, price40hqVal].some(
    (val) => typeof val === 'number' && Number.isFinite(val) && val > 0,
  );

  const locksTotal = useMemo(
    () =>
      ROLLING_ORDER.reduce((sum, code) => {
        const raw = String(form.locks?.[code] ?? '').trim();
        const n = Number(raw);
        return sum + (raw !== '' && Number.isInteger(n) && n > 0 ? n : 0);
      }, 0),
    [form.locks],
  );

  const overriddenCount = useMemo(
    () =>
      lines.filter((line) => {
        const raw = String(form.overrides?.[String(line.id)] ?? '').trim();
        return raw !== '' && !isHardBlockedLine(line);
      }).length,
    [form.overrides, lines],
  );

  const strategyA = plan?.recommendation?.strategies?.A || null;
  const strategyB = plan?.recommendation?.strategies?.B || null;
  const recWarnings = Array.isArray(plan?.recommendation?.warnings) ? plan.recommendation.warnings : [];
  const currency = (plan?.options?.currency || form.currency || 'USD').trim() || 'USD';

  const blockedLines = useMemo(() => {
    const source = strategyA?.blocked_lines?.length ? strategyA.blocked_lines : strategyB?.blocked_lines || [];
    const map = new Map();
    source.forEach((line) => {
      const key = line.cargo_line_id ?? `${line.product_name}-${line.message}`;
      if (!map.has(key)) map.set(key, line);
    });
    return Array.from(map.values());
  }, [strategyA, strategyB]);

  const unpackable = strategyA?.unpackable || strategyB?.unpackable || null;
  const unpackableItems = useMemo(() => {
    const items = unpackable?.items || [];
    const map = new Map();
    items.forEach((item) => {
      const key = `${item.cargo_line_id ?? item.product_name}-${item.message}`;
      if (!map.has(key)) map.set(key, item);
    });
    return Array.from(map.values());
  }, [unpackable]);
  const unpackableCount = unpackable?.carton_count ?? unpackableItems.reduce((sum, g) => sum + (Number(g.carton_count) || 0), 0);

  const selectStrategy = async (strategy) => {
    if (!plan || busy) return;
    if (plan.selected_strategy === strategy) {
      setSelectedStrategy(strategy);
      return;
    }
    const previous = selectedStrategy;
    setError('');
    setSelectedStrategy(strategy);
    setSelecting(strategy);
    try {
      const updated = await apiPatch(`/api/plans/${plan.id}`, { selected_strategy: strategy });
      await onPlanUpdated?.(updated);
      notify?.(`已选择方案 ${strategy} 为当前方案。`, 'success');
    } catch (err) {
      setSelectedStrategy(plan.selected_strategy || previous);
      setError(err?.message || '选择方案失败');
      notify?.(err?.message || '选择方案失败', 'error');
    } finally {
      setSelecting(null);
    }
  };

  const addPort = (port) => {
    if (!port || portsInForm.includes(port)) return;
    setForm((prev) => ({
      ...prev,
      portOrderText: [...splitList(prev.portOrderText), port].join(', '),
    }));
  };

  const moveSupplier = (index, delta) => {
    if (!form.supplierZoning) return;
    setForm((prev) => {
      const order = [...prev.supplierOrder];
      const target = index + delta;
      if (target < 0 || target >= order.length) return prev;
      [order[index], order[target]] = [order[target], order[index]];
      return { ...prev, supplierOrder: order };
    });
  };

  const handleDropSupplier = (targetIndex) => {
    if (dragIndex === null || dragIndex === targetIndex || !form.supplierZoning) {
      setDragIndex(null);
      return;
    }
    setForm((prev) => {
      const order = [...prev.supplierOrder];
      if (dragIndex >= order.length || targetIndex >= order.length) return prev;
      const [moved] = order.splice(dragIndex, 1);
      order.splice(targetIndex, 0, moved);
      return { ...prev, supplierOrder: order };
    });
    setDragIndex(null);
  };

  const buildPayload = () => {
    const errors = [];
    const lclThreshold = parseOptionalNumber(form.lclThreshold);
    if (lclThreshold === null || Number.isNaN(lclThreshold) || lclThreshold <= 0) {
      errors.push('LCL 阈值必须是大于 0 的数字（单位 CBM）。');
    }
    const stackMax = parseOptionalNumber(form.stackMax);
    if (stackMax === null || Number.isNaN(stackMax) || !Number.isInteger(stackMax) || stackMax < 2 || stackMax > 50) {
      errors.push('堆码层数上限必须是 2–50 之间的整数。');
    }
    const weightRatio = parseOptionalNumber(form.weightRatio);
    if (weightRatio === null || Number.isNaN(weightRatio) || weightRatio <= 0) {
      errors.push('LCL 体积重折算必须是大于 0 的数字（kg/CBM）。');
    }
    const currencyInput = String(form.currency || '').trim() || 'USD';

    const priceChecks = [
      ['lclPrice', 'LCL 每 CBM 单价'],
      ['price20', '20GP 包箱价'],
      ['price40', '40GP 包箱价'],
      ['price40hq', '40HQ 包箱价'],
    ];
    const prices = {};
    priceChecks.forEach(([key, label]) => {
      const value = parseOptionalNumber(form[key]);
      if (Number.isNaN(value)) errors.push(`${label}必须是数字，留空表示不填。`);
      else if (value !== null && value < 0) errors.push(`${label}不能为负数。`);
      else if (value !== null && value > 0) prices[key] = value;
    });

    const locks = [];
    ROLLING_ORDER.forEach((code) => {
      const raw = String(form.locks?.[code] ?? '').trim();
      if (raw === '') return;
      const count = Number(raw);
      if (!Number.isInteger(count) || count < 0 || count > 50) {
        errors.push(`${code} 锁定数量必须是 0–50 的整数（留空视为 0）。`);
      } else if (count > 0) {
        locks.push({ code, count });
      }
    });
    const maxContainers = Number(settings?.max_containers_per_plan) || 20;
    if (locks.reduce((sum, item) => sum + item.count, 0) > maxContainers) {
      errors.push(`锁定箱型合计不能超过系统最大模拟柜数 ${maxContainers} 个。`);
    }

    const overrides = [];
    lines.forEach((line) => {
      const raw = String(form.overrides?.[String(line.id)] ?? '').trim();
      if (raw === '') return;
      if (isHardBlockedLine(line)) {
        errors.push(`“${line.product_name || `行 #${line.id}`}”存在冲突或尺寸缺失，不能用 what-if 覆盖箱数，请先在第二步修复。`);
        return;
      }
      const cartons = Number(raw);
      if (!Number.isInteger(cartons) || cartons < 1 || cartons > 100000) {
        errors.push(`“${line.product_name || `行 #${line.id}`}”的 what-if 箱数必须是 1–100000 的整数，留空表示用原箱数。`);
      } else {
        overrides.push({ cargo_line_id: line.id, cartons });
      }
    });

    const zoneOrder = form.supplierOrder.filter((name) => supplierNames.includes(name));
    supplierNames.forEach((name) => {
      if (!zoneOrder.includes(name)) zoneOrder.push(name);
    });

    const options = {
      lcl_threshold_cbm: lclThreshold,
      stack_max_layers: stackMax,
      packing_mode: form.packingMode || 'balanced',
      currency: currencyInput,
      lcl_weight_ratio_kg_per_cbm: weightRatio,
      unload_order: Boolean(form.unloadOrder),
      port_order: form.unloadOrder ? splitList(form.portOrderText) : [],
      supplier_zoning: Boolean(form.supplierZoning),
      supplier_zone_order: form.supplierZoning ? zoneOrder : [],
    };
    if (prices.lclPrice != null) options.lcl_price_per_cbm = prices.lclPrice;
    if (prices.price20 != null) options.container20_price = prices.price20;
    if (prices.price40 != null) options.container40_price = prices.price40;
    if (prices.price40hq != null) options.container40hq_price = prices.price40hq;

    return {
      payload: {
        shipment_id: shipment.id,
        selected_strategy: selectedStrategy,
        options,
        what_if: { locked_containers: locks, carton_overrides: overrides },
      },
      errors,
    };
  };

  const handleRecommend = async () => {
    if (busy) return;
    setError('');
    const { payload, errors } = buildPayload();
    if (errors.length) {
      setError(errors.join(' '));
      return;
    }
    setSubmitting(true);
    try {
      const created = await apiPost('/api/plans/recommend', payload);
      await onPlanRecommended?.(created);
      setSelectedStrategy(created?.selected_strategy || payload.selected_strategy);
      setParamsStale(false);
      notify?.('推荐完成：已生成方案A（小柜优先）与方案B（最少箱数/成本优先），请选择后开始3D装柜。', 'success');
    } catch (err) {
      const message = err?.message || '生成推荐方案失败';
      setError(message);
      notify?.(message, 'error');
    } finally {
      setSubmitting(false);
    }
  };

  const handlePack = async (strategy) => {
    if (!plan || busy) return;
    setError('');
    setPacking(strategy);
    try {
      const packed = await apiPost(`/api/plans/${plan.id}/pack`, { strategy });
      notify?.(`已按方案 ${strategy} 完成 3D 装柜。`, 'success');
      await onPlanPacked?.(packed);
    } catch (err) {
      const message = err?.message || '3D 装柜求解失败';
      setError(message);
      notify?.(message, 'error');
    } finally {
      setPacking(null);
    }
  };

  const openTypeEdit = (containerType) => {
    setTypeError('');
    setEditingType(containerType);
    setTypeForm({
      inner_length_cm: strOf(containerType.inner_length_cm),
      inner_width_cm: strOf(containerType.inner_width_cm),
      inner_height_cm: strOf(containerType.inner_height_cm),
      nominal_volume_cbm: strOf(containerType.nominal_volume_cbm),
      max_cargo_cbm: strOf(containerType.max_cargo_cbm),
      max_payload_kg: strOf(containerType.max_payload_kg),
      effective_load_factor: strOf(containerType.effective_load_factor),
    });
  };

  const handleSaveType = async () => {
    if (!editingType) return;
    setTypeError('');
    const validations = [
      ['inner_length_cm', '内长', 50, 3000, true],
      ['inner_width_cm', '内宽', 30, 600, true],
      ['inner_height_cm', '内高', 30, 600, true],
      ['nominal_volume_cbm', '公称容积', 1, 500, true],
      ['max_cargo_cbm', '最大配货方数', 1, 500, true],
      ['max_payload_kg', '最大载重', 100, 200000, true],
      ['effective_load_factor', '有效装载率', 0.5, 1.0, false],
    ];
    const payload = {};
    for (const [key, label, min, max, minExclusive] of validations) {
      const value = parseOptionalNumber(typeForm[key]);
      if (value === null || Number.isNaN(value)) {
        setTypeError(`${label}必须填写数字。`);
        return;
      }
      if (minExclusive ? value <= min || value > max : value < min || value > max) {
        setTypeError(`${label}必须在 ${min}–${max} 之间${minExclusive ? '（不含下限）' : ''}。`);
        return;
      }
      if (key === 'effective_load_factor' && Math.abs(value - Math.round(value * 100) / 100) > 1e-9) {
        setTypeError('有效装载率最多保留两位小数（如 0.80）。');
        return;
      }
      payload[key] = value;
    }
    setSavingType(true);
    try {
      const updated = await apiPatch(`/api/container-types/${editingType.id}`, payload);
      await onContainerTypeUpdated?.(updated);
      setEditingType(null);
      setParamsStale(true);
      notify?.(`${updated.code || editingType.code} 箱型参数已更新。请重新生成推荐方案，旧推荐结果不会自动更新。`, 'success');
    } catch (err) {
      setTypeError(err?.message || '保存箱型参数失败');
    } finally {
      setSavingType(false);
    }
  };

  const showRisks = recWarnings.length > 0 || blockedLines.length > 0 || unpackableCount > 0;

  return (
    <div className="page-step recommend-step">
      <StepHeading
        eyebrow="STEP 03 · RECOMMENDATION"
        title="箱型推荐与方案对比"
        description="按“小柜优先”与“最少箱数/成本优先”两套逻辑循环滚动试装，输出方案 A / 方案 B、LCL 建议与重货分支。可填写包箱价做粗略成本估算，也可用 what-if 做假设分析。"
      />

      {error ? (
        <div className="alert alert-error" role="alert">
          <Icon name="alert" size={18} />
          <div className="alert-body">
            <strong>操作失败</strong>
            <span>{error}</span>
          </div>
          <button type="button" className="icon-btn" onClick={() => setError('')} aria-label="关闭错误提示">
            <Icon name="close" size={16} />
          </button>
        </div>
      ) : null}

      <section className="card card-pad param-card">
        <div className="panel-head">
          <div>
            <div className="eyebrow-line">PARAMETERS</div>
            <h3 className="panel-title">推荐参数</h3>
            <p className="panel-desc">
              默认值来自系统设置（LCL 阈值 {fmtNum(settings?.lcl_threshold_cbm ?? 20, 2)} CBM、堆码上限 {settings?.stack_max_layers ?? 8} 层）。
              所有价格均为可选，不填不做金额推断。
            </p>
          </div>
        </div>

        <div className="form-section">
          <div className="form-section-title">基础参数与价格（可选）</div>
          <div className="form-grid cols-4">
            <div className="field">
              <label htmlFor="rec-lcl-threshold">LCL 阈值（CBM）</label>
              <input
                id="rec-lcl-threshold"
                type="number"
                step="any"
                min="0"
                className="input"
                value={form.lclThreshold}
                onChange={(event) => setForm((prev) => ({ ...prev, lclThreshold: event.target.value }))}
                disabled={busy}
              />
              <div className="field-hint">剩余货物低于该体积时建议走 LCL。</div>
            </div>
            <div className="field">
              <label htmlFor="rec-stack-max">堆码层数上限</label>
              <input
                id="rec-stack-max"
                type="number"
                step="1"
                min="2"
                max="50"
                className="input"
                value={form.stackMax}
                onChange={(event) => setForm((prev) => ({ ...prev, stackMax: event.target.value }))}
                disabled={busy}
              />
              <div className="field-hint">2–50 层，默认 8 层。</div>
            </div>
            <div className="field">
              <label htmlFor="rec-currency">币种（用于金额估算）</label>
              <input
                id="rec-currency"
                className="input"
                value={form.currency}
                maxLength={10}
                placeholder="USD / CNY / AUD"
                onChange={(event) => setForm((prev) => ({ ...prev, currency: event.target.value }))}
                disabled={busy}
              />
              <div className="field-hint">仅影响费用展示，所有金额均标注为粗略估算。</div>
            </div>
            <div className="field">
              <label htmlFor="rec-lcl-price">LCL 每 CBM 单价（可选）</label>
              <input
                id="rec-lcl-price"
                type="number"
                step="any"
                min="0"
                className="input"
                value={form.lclPrice}
                placeholder="例如 80"
                onChange={(event) => setForm((prev) => ({ ...prev, lclPrice: event.target.value }))}
                disabled={busy}
              />
              <div className="field-hint">与 LCL 计费体积相乘得到估算费用。</div>
            </div>
          </div>
          <div className="form-grid cols-4 price-row">
            <div className="field">
              <label htmlFor="rec-price-20">20GP 包箱价（可选）</label>
              <input
                id="rec-price-20"
                type="number"
                step="any"
                min="0"
                className="input"
                value={form.price20}
                placeholder="留空不推断"
                onChange={(event) => setForm((prev) => ({ ...prev, price20: event.target.value }))}
                disabled={busy}
              />
            </div>
            <div className="field">
              <label htmlFor="rec-price-40">40GP 包箱价（可选）</label>
              <input
                id="rec-price-40"
                type="number"
                step="any"
                min="0"
                className="input"
                value={form.price40}
                placeholder="留空不推断"
                onChange={(event) => setForm((prev) => ({ ...prev, price40: event.target.value }))}
                disabled={busy}
              />
            </div>
            <div className="field">
              <label htmlFor="rec-price-40hq">40HQ 包箱价（可选）</label>
              <input
                id="rec-price-40hq"
                type="number"
                step="any"
                min="0"
                className="input"
                value={form.price40hq}
                placeholder="留空不推断"
                onChange={(event) => setForm((prev) => ({ ...prev, price40hq: event.target.value }))}
                disabled={busy}
              />
            </div>
            <div className="price-note-box">
              <Icon name="info" size={15} />
              <span>
                {anyPriceFilled
                  ? `已填写价格；所有金额都会按 ${form.currency || 'USD'} 标注为粗略估算。`
                  : '未填写任何价格：方案仍会推荐柜型，但不做金额推断。'}
              </span>
            </div>
          </div>
        </div>

        <div className="form-section">
          <div className="form-section-title">装柜约束</div>
          <div className="constraint-grid">
            <div className="constraint-box is-on packing-mode-box">
              <div className="field">
                <label className="sub-label" htmlFor="rec-packing-mode">
                  摆放策略（防跌落由装柜逻辑保证，不靠外部加固）
                </label>
                <select
                  id="rec-packing-mode"
                  className="select"
                  value={form.packingMode}
                  onChange={(event) => setForm((prev) => ({ ...prev, packingMode: event.target.value }))}
                  disabled={busy}
                >
                  <option value="balanced">多策略平衡（推荐）：层铺稳定 + 紧凑立柱，多方案试算取优</option>
                  <option value="layer_first">层铺稳定优先：先铺满底层，再逐层向上，更接近真实装柜</option>
                  <option value="compact">紧凑立柱：靠柜尾集中向上堆叠，尽量吃满不规则空间</option>
                </select>
                <div className="field-hint">
                  无论选哪种，硬性装柜逻辑都强制生效：箱体不超柜内尺寸、箱间不重叠、离地箱重心投影必须落在直接支撑面内、底部支撑率 ≥
                  {fmtPct(settings?.min_support_ratio ?? 0.8, 0)}、上方箱不得重于下方支撑箱、不可堆叠箱不承压、堆码不超过
                  {form.stackMax || 8} 层。摆不下时自动换排序/策略或换更大箱型，仍摆不下则明确列入未装入清单；不假设使用绑带、绳索等外力固定。
                </div>
              </div>
            </div>

            <div className={`constraint-box ${form.unloadOrder ? 'is-on' : ''}`}>
              <label className="check-field constraint-toggle">
                <input
                  type="checkbox"
                  checked={form.unloadOrder}
                  onChange={(event) => setForm((prev) => ({ ...prev, unloadOrder: event.target.checked }))}
                  disabled={busy}
                />
                <span className="check-copy">
                  <span className="check-label">启用卸货港顺序</span>
                  <span className="check-hint">按“先卸港 → 后卸港”分组；先卸港靠柜门，后卸港靠柜尾。</span>
                </span>
              </label>
              <div className={`constraint-body ${form.unloadOrder ? '' : 'is-disabled'}`}>
                <label className="sub-label" htmlFor="rec-port-order">
                  卸货顺序（先卸 → 后卸）
                </label>
                <input
                  id="rec-port-order"
                  className="input"
                  value={form.portOrderText}
                  placeholder="例如：悉尼, 墨尔本, 布里斯班"
                  onChange={(event) => setForm((prev) => ({ ...prev, portOrderText: event.target.value }))}
                  disabled={!form.unloadOrder || busy}
                />
                {portSuggestions.length ? (
                  <div className="suggestion-row">
                    <span>识别到的卸货港：</span>
                    {portSuggestions.map((port) => {
                      const active = portsInForm.includes(port);
                      return (
                        <button
                          type="button"
                          key={port}
                          className={`chip-btn ${active ? 'is-active' : ''}`}
                          onClick={() => addPort(port)}
                          disabled={!form.unloadOrder || busy || active}
                        >
                          {active ? <Icon name="check" size={12} /> : <Icon name="plus" size={12} />}
                          {port}
                        </button>
                      );
                    })}
                  </div>
                ) : (
                  <div className="field-hint">货行中还没有识别到卸货港，可手工填写港口名称。</div>
                )}
                <div className="field-hint">多个港口用逗号分隔；顺序即装柜分组顺序。</div>
              </div>
            </div>

            <div className={`constraint-box ${form.supplierZoning ? 'is-on' : ''}`}>
              <label className="check-field constraint-toggle">
                <input
                  type="checkbox"
                  checked={form.supplierZoning}
                  onChange={(event) => setForm((prev) => ({ ...prev, supplierZoning: event.target.checked }))}
                  disabled={busy}
                />
                <span className="check-copy">
                  <span className="check-label">启用供应商分区</span>
                  <span className="check-hint">按供应商分区摆放；顺序为“柜尾 → 柜门”。可拖拽或使用箭头调整。</span>
                </span>
              </label>
              <div className={`constraint-body ${form.supplierZoning ? '' : 'is-disabled'}`}>
                <div className="zone-order-head">
                  <span className="sub-label">供应商分区顺序</span>
                  <span className="zone-dir">
                    <b>柜尾</b>
                    <Icon name="arrowRight" size={12} />
                    <b>柜门</b>
                  </span>
                </div>
                {form.supplierOrder.length ? (
                  <ul className="zone-list">
                    {form.supplierOrder.map((name, index) => (
                      <li
                        key={name}
                        className={`${dragIndex === index ? 'is-dragging' : ''} ${index === 0 ? 'is-first' : ''}`.trim()}
                        draggable={form.supplierZoning && !busy}
                        onDragStart={(event) => {
                          setDragIndex(index);
                          try {
                            event.dataTransfer.effectAllowed = 'move';
                            event.dataTransfer.setData('text/plain', String(index));
                          } catch {
                            /* ignore */
                          }
                        }}
                        onDragOver={(event) => {
                          if (form.supplierZoning) event.preventDefault();
                        }}
                        onDrop={(event) => {
                          event.preventDefault();
                          handleDropSupplier(index);
                        }}
                        onDragEnd={() => setDragIndex(null)}
                      >
                        <span className="zone-grip" aria-hidden="true">
                          <Icon name="grip" size={15} />
                        </span>
                        <span className="zone-num">{index + 1}</span>
                        <span className="zone-name" title={name}>
                          {name}
                        </span>
                        <span className="zone-actions">
                          <button
                            type="button"
                            className="icon-btn icon-btn-sm"
                            onClick={() => moveSupplier(index, -1)}
                            disabled={!form.supplierZoning || busy || index === 0}
                            aria-label={`上移 ${name}`}
                          >
                            <Icon name="up" size={14} />
                          </button>
                          <button
                            type="button"
                            className="icon-btn icon-btn-sm"
                            onClick={() => moveSupplier(index, 1)}
                            disabled={!form.supplierZoning || busy || index === form.supplierOrder.length - 1}
                            aria-label={`下移 ${name}`}
                          >
                            <Icon name="down" size={14} />
                          </button>
                        </span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <div className="field-hint">当前批次没有可用的供应商名称。</div>
                )}
                <div className="field-hint">启用后，排在前面的供应商货物更靠近柜尾；关闭后不按供应商分区。</div>
              </div>
            </div>
          </div>
        </div>

        <details className="advanced-box">
          <summary>
            <span>
              <Icon name="sparkles" size={15} />
              高级参数：LCL 体积重折算
            </span>
            <Icon name="chevronDown" size={16} className="details-chevron" />
          </summary>
          <div className="advanced-body">
            <div className="field advanced-field">
              <label htmlFor="rec-weight-ratio">LCL 体积重折算（kg / CBM）</label>
              <input
                id="rec-weight-ratio"
                type="number"
                step="any"
                min="0"
                className="input"
                value={form.weightRatio}
                onChange={(event) => setForm((prev) => ({ ...prev, weightRatio: event.target.value }))}
                disabled={busy}
              />
              <div className="field-hint">
                默认 1000 kg/CBM：LCL 计费体积 = max(实际体积, 总重量 ÷ 折算值)，按体积重择大计费。仅在重货场景下调整。
              </div>
            </div>
            <p className="advanced-note">高密度阈值、重量接近载重比例、最大模拟柜数等系统级参数由后端设置控制，这里不展开。</p>
          </div>
        </details>

        <div className="whatif-box">
          <button
            type="button"
            className="whatif-toggle"
            onClick={() => setWhatIfOpen((value) => !value)}
            aria-expanded={whatIfOpen}
          >
            <div className="whatif-toggle-copy">
              <span className="eyebrow-line">WHAT-IF</span>
              <strong>假设分析：锁定箱型数量 + 按货行修改箱数</strong>
              <span className="whatif-summary">
                {locksTotal ? `锁定 ${locksTotal} 个柜` : '未锁定箱型'} · {overriddenCount ? `覆盖 ${overriddenCount} 行箱数` : '未覆盖箱数'}
              </span>
            </div>
            <Icon name={whatIfOpen ? 'chevronUp' : 'chevronDown'} size={18} />
          </button>
          {whatIfOpen ? (
            <div className="whatif-body">
              <div className="sub-head">锁定箱型数量（优先装入，剩余货物再按所选方案规则滚动）</div>
              <div className="lock-grid">
                {ROLLING_ORDER.map((code) => (
                  <div className="lock-item" key={code}>
                    <label htmlFor={`lock-${code}`}>{code}</label>
                    <input
                      id={`lock-${code}`}
                      type="number"
                      min="0"
                      max="50"
                      step="1"
                      className="input input-sm"
                      value={form.locks?.[code] ?? ''}
                      placeholder="0"
                      onChange={(event) =>
                        setForm((prev) => ({ ...prev, locks: { ...prev.locks, [code]: event.target.value } }))
                      }
                      disabled={busy}
                    />
                    <span>个</span>
                  </div>
                ))}
                <div className="lock-total">
                  锁定合计 <strong>{locksTotal}</strong> 个柜
                  <span className="muted small">（0 或留空 = 不锁定）</span>
                </div>
              </div>

              <div className="sub-head whatif-sub-head">
                按货行修改 what-if 箱数 <span className="muted small">留空 = 用原箱数；仅影响本次推荐与装柜推演，不改第二步货行</span>
              </div>
              {lines.length ? (
                <div className="table-scroll whatif-table-wrap">
                  <table className="data-table whatif-table">
                    <thead>
                      <tr>
                        <th>供应商</th>
                        <th>产品</th>
                        <th className="ta-right">原箱数</th>
                        <th>状态</th>
                        <th>what-if 箱数</th>
                      </tr>
                    </thead>
                    <tbody>
                      {lines.map((line) => {
                        const hard = isHardBlockedLine(line);
                        const unconfirmed = !line.carton_count_confirmed && (Number(line.carton_count) || 0) > 0;
                        const reasons = getBlockingReasons(line);
                        const value = form.overrides?.[String(line.id)] ?? '';
                        return (
                          <tr key={line.id} className={hard ? 'row-muted' : ''}>
                            <td>{line.supplier_name || '—'}</td>
                            <td>
                              <strong>{line.product_name || '未命名产品'}</strong>
                              <div className="sub">{line.item_no || '无货号'} · {line.carton_no || '无箱号'}</div>
                            </td>
                            <td className="num-cell ta-right">{fmtInt(line.carton_count)}</td>
                            <td>
                              {hard ? (
                                <span className="badge badge-danger" title={reasons.map((r) => r.message).join('；') || '存在冲突或尺寸缺失'}>
                                  不可覆盖
                                </span>
                              ) : unconfirmed ? (
                                <span className="badge badge-warn">可替代箱数确认</span>
                              ) : (
                                <span className="badge badge-soft">正常</span>
                              )}
                            </td>
                            <td>
                              <input
                                type="number"
                                min="1"
                                max="100000"
                                step="1"
                                className="input input-sm whatif-input"
                                value={value}
                                placeholder={hard ? '不可覆盖' : `留空 = ${line.carton_count ?? 0}`}
                                aria-label={`${line.product_name || '货行'} what-if 箱数`}
                                onChange={(event) =>
                                  setForm((prev) => ({
                                    ...prev,
                                    overrides: { ...prev.overrides, [String(line.id)]: event.target.value },
                                  }))
                                }
                                disabled={hard || busy}
                              />
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="field-hint">当前批次没有货行，无法设置按货行 what-if 箱数。</div>
              )}
              <div className="field-hint whatif-foot-hint">
                what-if 箱数会按货行直接替换原箱数参与推荐与装柜；对“箱数待确认”的行，what-if 可替代确认，但冲突和尺寸缺失仍需在第二步解决。
              </div>
            </div>
          ) : null}
        </div>

        <div className="param-submit-row">
          <div className="param-submit-info">
            <span className="badge badge-info">同时生成 方案 A 与 方案 B</span>
            <span className="muted small">参数修改后重新提交会生成一条新方案，旧方案被替换。</span>
          </div>
          <button type="button" className="btn btn-primary btn-lg" onClick={handleRecommend} disabled={busy}>
            {submitting ? <Spinner size={16} /> : <Icon name="sparkles" size={18} />}
            {submitting ? '正在循环滚动试装…' : plan ? '按当前参数重新生成推荐方案' : '生成 A/B 推荐方案'}
          </button>
        </div>
      </section>

      <section className="container-types-section">
        <div className="section-bar">
          <div>
            <div className="eyebrow-line">CONTAINER TYPES</div>
            <h3 className="panel-title">箱型基础数据</h3>
            <p className="panel-desc">
              有效容积 = min(公称容积, 最大配货方数) × 有效装载率。修改参数会立即写回后端，已有推荐结果不会自动变化，请重新推荐。
            </p>
          </div>
        </div>
        {paramsStale ? (
          <div className="alert alert-warning">
            <Icon name="alert" size={17} />
            <div className="alert-body">
              <strong>箱型参数已修改</strong>
              <span>当前显示/装柜结果仍基于修改前的箱型参数，请点击上方“重新生成推荐方案”后再开始 3D 装柜。</span>
            </div>
          </div>
        ) : null}
        <div className="container-type-grid">
          {(containerTypes || []).map((ct) => (
            <article className={`container-type-card ${ct.is_active === false ? 'is-inactive' : ''}`.trim()} key={ct.id}>
              <header className="ctype-head">
                <div className="ctype-title">
                  <span className="ctype-code">{ct.code}</span>
                  <span className="ctype-name">{ct.name}</span>
                </div>
                <button
                  type="button"
                  className="btn btn-secondary btn-xs"
                  onClick={() => openTypeEdit(ct)}
                  disabled={busy}
                >
                  <Icon name="edit" size={13} />
                  修改参数
                </button>
              </header>
              <div className="ctype-hero">
                <span>有效容积</span>
                <strong>
                  {fmtNum(ct.effective_volume_cbm, 2)}
                  <small>CBM</small>
                </strong>
              </div>
              <dl className="ctype-specs">
                <div>
                  <dt>内尺寸</dt>
                  <dd>
                    {fmtNum(ct.inner_length_cm, 0)} × {fmtNum(ct.inner_width_cm, 0)} × {fmtNum(ct.inner_height_cm, 0)} cm
                  </dd>
                </div>
                <div>
                  <dt>公称容积</dt>
                  <dd>{fmtNum(ct.nominal_volume_cbm, 2)} CBM</dd>
                </div>
                <div>
                  <dt>最大配货方数</dt>
                  <dd>{fmtNum(ct.max_cargo_cbm, 2)} CBM</dd>
                </div>
                <div>
                  <dt>最大载重</dt>
                  <dd>{fmtInt(ct.max_payload_kg)} kg</dd>
                </div>
                <div>
                  <dt>有效装载率</dt>
                  <dd>{fmtNum(ct.effective_load_factor, 2)}</dd>
                </div>
              </dl>
              {ct.is_active === false ? <div className="ctype-inactive">已停用</div> : null}
            </article>
          ))}
        </div>
      </section>

      <section className="results-section" ref={resultsRef} id="recommend-results">
        {!plan ? (
          <div className="card card-pad results-empty">
            <EmptyState
              icon="sparkles"
              title="还没有推荐方案"
              action={
                <button type="button" className="btn btn-primary" onClick={handleRecommend} disabled={busy}>
                  {submitting ? <Spinner size={15} /> : <Icon name="sparkles" size={16} />}
                  {submitting ? '正在循环滚动试装…' : '生成 A/B 推荐方案'}
                </button>
              }
            >
              填写上方参数（价格可选），点击“生成 A/B 推荐方案”。系统会先按小柜优先（方案 A），再按最少箱数/成本优先（方案 B）循环滚动试装，并给出推演过程。
            </EmptyState>
          </div>
        ) : (
          <>
            <div className="results-head">
              <div>
                <div className="eyebrow-line">RECOMMENDATION RESULT</div>
                <h3 className="results-title">{plan.name || '推荐方案'}</h3>
                <div className="results-meta">
                  <span>方案 #{plan.id}</span>
                  <span>生成于 {fmtDateTime(plan.recommendation?.generated_at || plan.created_at)}</span>
                  <span>待装 {fmtInt(plan.recommendation?.box_count)} 箱</span>
                  <span>LCL 阈值 {fmtNum(plan.lcl_threshold_cbm, 2)} CBM</span>
                  {plan.options?.locks?.length ? <span>what-if 锁定 {plan.options.locks.map((l) => `${l.count}×${l.code}`).join('、')}</span> : null}
                  {plan.options?.overrides_applied?.length ? (
                    <span>what-if 覆盖箱数 {plan.options.overrides_applied.length} 行</span>
                  ) : null}
                </div>
              </div>
              <div className="results-head-side">
                <span className={`badge ${plan.status === 'packed' ? 'badge-ok' : 'badge-info'}`}>
                  {plan.status === 'packed' ? '已执行装柜' : '待开始 3D 装柜'}
                </span>
                <span className="badge badge-manual">当前选中：方案 {selectedStrategy}</span>
              </div>
            </div>

            <div className="strategy-grid">
              {['A', 'B'].map((key) => (
                <StrategyCard
                  key={key}
                  strategyKey={key}
                  strategy={key === 'A' ? strategyA : strategyB}
                  selected={selectedStrategy === key}
                  onSelect={selectStrategy}
                  selectingKey={selecting}
                  currency={currency}
                  locked={busy}
                />
              ))}
            </div>

            {showRisks ? (
              <section className="card card-pad risk-card">
                <div className="panel-head">
                  <div>
                    <div className="eyebrow-line">RISKS &amp; EXCEPTIONS</div>
                    <h3 className="panel-title">风险、跳过与未装入提示</h3>
                    <p className="panel-desc">推荐会跳过不可装柜行；超尺寸货物不会静默丢弃，而是明确列出。请先阅读再开始 3D 装柜。</p>
                  </div>
                </div>

                {recWarnings.length ? (
                  <div className="risk-alert-list">
                    {recWarnings.map((warning, idx) => (
                      <div className={`alert alert-${alertTone(warning.level)}`} key={warning.code || idx}>
                        <Icon name={warning.level === 'error' ? 'alert' : warning.level === 'info' ? 'info' : 'alert'} size={17} />
                        <div className="alert-body">
                          <span>{warning.message}</span>
                        </div>
                      </div>
                    ))}
                  </div>
                ) : null}

                {blockedLines.length ? (
                  <div className="risk-group">
                    <h4>
                      <Icon name="alert" size={16} />
                      未进入推荐与 3D 求解的货行（blocked_lines · {blockedLines.length} 行）
                    </h4>
                    <div className="risk-list">
                      {blockedLines.map((line, idx) => (
                        <div className="risk-row" key={line.cargo_line_id ?? idx}>
                          <div className="risk-product">
                            <strong>{line.product_name || '未命名产品'}</strong>
                            <span>
                              {line.supplier_name || '—'} · {line.item_no || '无货号'} · {fmtInt(line.carton_count)} 箱
                            </span>
                          </div>
                          <div className="risk-reasons">
                            {(Array.isArray(line.reasons) ? line.reasons : []).map((reason) => (
                              <span className="badge badge-danger" key={reason.code}>
                                {reason.message}
                              </span>
                            ))}
                            {!line.reasons?.length && line.message ? <span className="badge badge-danger">{line.message}</span> : null}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                ) : null}

                {unpackableCount > 0 ? (
                  <div className="risk-group">
                    <h4>
                      <Icon name="alert" size={16} />
                      无法装入任何箱型的货物（unpackable · {fmtInt(unpackableCount)} 箱）
                    </h4>
                    <div className="unpackable-callout">
                      <Icon name="alert" size={16} />
                      <span>
                        这些货物因单箱尺寸/重量超过所有箱型，未参与装柜，已列入未装入清单，不会静默丢弃。请根据下方建议处理（侧装 / 拆装 / 特殊柜）。
                      </span>
                    </div>
                    <div className="risk-list">
                      {unpackableItems.map((item, idx) => {
                        const dims = item.dimensions_cm || {};
                        const dimText =
                          dims.length != null
                            ? `${fmtNum(dims.length, 0)} × ${fmtNum(dims.width, 0)} × ${fmtNum(dims.height, 0)} cm`
                            : '尺寸未知';
                        return (
                          <div className="risk-row risk-unpackable" key={item.cargo_line_id ?? idx}>
                            <div className="risk-product">
                              <strong>{item.product_name || '未命名产品'}</strong>
                              <span>
                                {item.supplier_name || '—'} · {fmtInt(item.carton_count)} 箱 · {dimText} · {fmtNum(item.volume_cbm, 3)} CBM · {fmtNum(item.weight_kg, 1)} kg
                              </span>
                            </div>
                            <p className="unpackable-message">{item.message}</p>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                ) : null}
              </section>
            ) : null}

            {plan.status === 'packed' ? (
              <div className="alert alert-warning repack-note">
                <Icon name="alert" size={17} />
                <div className="alert-body">
                  <strong>该方案已执行过 3D 装柜</strong>
                  <span>
                    重新按方案 A 或 B 装柜会覆盖当前 3D 结果（旧柜型明细会被清空并重新求解），同一方案 ID 保持不变。你也可以直接前往第四步查看已有结果。
                  </span>
                </div>
              </div>
            ) : null}

            <section className="card card-pad pack-actions">
              <div className="pack-actions-copy">
                <div className="eyebrow-line">START 3D PACKING</div>
                <h3 className="panel-title">按方案开始 3D 装柜</h3>
                <p className="panel-desc">
                  装柜会按对应方案的箱型顺序实际求解 3D 摆放、重心与堆码校验；若仍有未装入货物，会按规则自动追加整柜并重新求解（最多 5 次）。求解可能需要较长时间，请保持页面开启。
                </p>
                {error ? (
                  <div className="alert alert-error" role="alert">
                    <Icon name="alert" size={17} />
                    <div className="alert-body">
                      <span>{error}</span>
                    </div>
                  </div>
                ) : null}
              </div>
              <div className="pack-buttons">
                <button
                  type="button"
                  className={`btn btn-lg ${selectedStrategy === 'A' ? 'btn-primary' : 'btn-secondary'}`}
                  onClick={() => handlePack('A')}
                  disabled={busy}
                >
                  {packing === 'A' ? <Spinner size={17} /> : <Icon name="cube" size={18} />}
                  {packing === 'A' ? '正在按方案 A 装柜…' : plan.status === 'packed' ? '按方案 A 重新装柜' : '按方案 A 开始 3D 装柜'}
                </button>
                <button
                  type="button"
                  className={`btn btn-lg ${selectedStrategy === 'B' ? 'btn-primary' : 'btn-secondary'}`}
                  onClick={() => handlePack('B')}
                  disabled={busy}
                >
                  {packing === 'B' ? <Spinner size={17} /> : <Icon name="cube" size={18} />}
                  {packing === 'B' ? '正在按方案 B 装柜…' : plan.status === 'packed' ? '按方案 B 重新装柜' : '按方案 B 开始 3D 装柜'}
                </button>
              </div>
              <p className="rough-note pack-rough-note">
                当前选中方案 {selectedStrategy}；点击 A / B 按钮会显式按对应方案求解。方案卡中的成本/费用均为粗略估算，币种 {currency}，请以实际报价为准。
              </p>
            </section>
          </>
        )}
      </section>

      {editingType ? (
        <ContainerTypeModal
          containerType={editingType}
          form={typeForm}
          setForm={setTypeForm}
          error={typeError}
          saving={savingType}
          onClose={() => setEditingType(null)}
          onSave={handleSaveType}
        />
      ) : null}

      {busy ? (
        <div className="busy-dock" role="status" aria-live="polite">
          <Spinner size={20} />
          <div>
            <strong>
              {submitting ? '正在循环滚动试装…' : Boolean(packing) ? `正在按方案 ${packing} 执行 3D 装柜求解…` : '正在切换当前方案…'}
            </strong>
            <span>
              {submitting
                ? '正在模拟 20GP → 40GP → 40HQ 与方案 B，并生成推演过程。'
                : Boolean(packing)
                  ? '正在实际摆放货物、校验重心与堆码，可能需要较长时间，请不要关闭页面。'
                  : '正在保存你选择的方案。'}
            </span>
          </div>
        </div>
      ) : null}
    </div>
  );
}
