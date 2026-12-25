import { useEffect, useMemo, useRef, useState } from 'react';
import { apiDelete, downloadAndSave } from '../api.js';
import {
  HEALTH_META,
  PACK_LOG_LABEL,
  UNPACKED_CATEGORY_META,
  UNPACKED_CATEGORY_ORDER,
  fmtCentimeter,
  fmtDateTime,
  fmtInt,
  fmtMoney,
  fmtNum,
  fmtPct,
  healthFromContainers,
  lookupColor,
  makeColorLookup,
  planContainerLabel,
  toNumber,
} from '../constants.js';
import { Icon } from './Icons.jsx';
import OrderTable from './OrderTable.jsx';
import ThreeViewer from './ThreeViewer.jsx';
import TopView from './TopView.jsx';
import {
  EmptyState,
  HealthBadge,
  HealthCell,
  Spinner,
  StepHeading,
  WeightBranchCard,
} from './ui.jsx';

function ratioOr(ratio, numerator, denominator) {
  const r = toNumber(ratio);
  if (r !== null) return r;
  const n = toNumber(numerator);
  const d = toNumber(denominator);
  return n !== null && d ? n / d : null;
}

function unpackedDims(dim) {
  if (!dim) return '—';
  if (Array.isArray(dim)) return dim.join(' × ');
  if (typeof dim === 'object') {
    const l = dim.length ?? dim.l ?? dim.L;
    const w = dim.width ?? dim.w ?? dim.W;
    const h = dim.height ?? dim.h ?? dim.H;
    if (l != null && w != null && h != null) return `${fmtCentimeter(l)} × ${fmtCentimeter(w)} × ${fmtCentimeter(h)}`;
  }
  return '—';
}

function sortItems(list, containerNo) {
  return (list || [])
    .filter((item) => !containerNo || item.container_no === containerNo)
    .sort((a, b) => Number(a.step_no) - Number(b.step_no));
}

function SelectionCard({ item, mode, playing, hasItems, view, colorLookup }) {
  const title = mode === 'selected' ? '选中箱体详情' : mode === 'current' ? '当前步骤' : '选中详情';
  return (
    <aside className="side-card selection-card" aria-live="polite">
      <div className="side-card-head">
        <div>
          <div className="eyebrow-line">DETAILS</div>
          <h4>{title}</h4>
        </div>
        {item ? <span className="badge badge-manual">第 {item.step_no} 步</span> : null}
      </div>
      {!item ? (
        <div className="side-empty">
          <Icon name="eye" size={20} />
          <p>
            {!hasItems
              ? '该柜没有已装入的箱体。'
              : view === 'top'
                ? '点击俯视图中的箱子，或切换到 3D / 顺序表选中箱体。'
                : playing
                  ? '正在播放装柜顺序…'
                  : '点击 3D 箱体、顺序表行或俯视图箱子，查看坐标、旋转方向与堆码信息。'}
          </p>
        </div>
      ) : (
        <>
          <dl className="detail-list">
            <div>
              <dt>序号</dt>
              <dd>
                <strong>#{item.step_no}</strong>
                <span className="sub">本柜第 {item.local_step_no ?? '—'} 箱 · 第 {item.layer_no ?? '—'} 层</span>
              </dd>
            </div>
            <div>
              <dt>位置</dt>
              <dd>
                <div className="pos-grid">
                  <span>
                    距柜尾 x <b>{fmtCentimeter(item.x_cm)} cm</b>
                  </span>
                  <span>
                    距左侧 y <b>{fmtCentimeter(item.y_cm)} cm</b>
                  </span>
                  <span>
                    距底面 z <b>{fmtCentimeter(item.z_cm)} cm</b>
                  </span>
                </div>
                <span className="pos-hint">X=0 是车头/柜头端（远离柜门），X 越大越靠近柜门；柜门在 X=L 一端。</span>
              </dd>
            </div>
            <div>
              <dt>纯装柜逻辑稳定</dt>
              <dd>
                <div className="pos-grid">
                  <span>底部支撑率 <b>{item.layer_no > 1 ? fmtPct(item.support_ratio, 0) : '柜底'}</b></span>
                  <span>重心投影 <b>{item.layer_no > 1 ? (item.support_centered ? '在支撑面内' : '未受支撑') : '柜底'}</b></span>
                  <span>上方总箱数（含高层） <b>{item.boxes_above || 0} 箱</b></span>
                </div>
                {item.stability_note ? <span className="pos-hint">{item.stability_note}</span> : null}
              </dd>
            </div>
            <div>
              <dt>旋转方向</dt>
              <dd>{item.rotation_label || '—'}</dd>
            </div>
            <div>
              <dt>供应商</dt>
              <dd className="inline-dot">
                <span
                  className="supplier-dot"
                  style={{ backgroundColor: lookupColor(colorLookup, item.supplier_id, item.supplier_name) }}
                />
                {item.supplier_name || '—'}
              </dd>
            </div>
            <div>
              <dt>产品</dt>
              <dd>
                <strong>{item.product_name || '—'}</strong>
              </dd>
            </div>
            <div>
              <dt>货号 / 箱号</dt>
              <dd>
                {item.item_no || '—'} / {item.carton_no || '—'}
              </dd>
            </div>
            <div>
              <dt>放置尺寸</dt>
              <dd>
                {fmtCentimeter(item.length_cm)} × {fmtCentimeter(item.width_cm)} × {fmtCentimeter(item.height_cm)} cm
                <span className="sub">长 × 宽 × 高（放置后）</span>
              </dd>
            </div>
            <div>
              <dt>重量</dt>
              <dd>{item.weight_kg != null ? `${fmtNum(item.weight_kg, 2)} kg` : '—'}</dd>
            </div>
            <div>
              <dt>堆码</dt>
              <dd>
                <div className="stack-cell">
                  {item.stackable ? (
                    <span className="badge badge-soft">可堆叠</span>
                  ) : (
                    <span className="badge badge-neutral">不可堆叠</span>
                  )}
                  {item.stack_confirm ? (
                    <span className="badge badge-warn">
                      <Icon name="alert" size={12} />
                      需确认堆码强度
                    </span>
                  ) : null}
                </div>
                {item.stack_note ? <p className="stack-note">{item.stack_note}</p> : null}
              </dd>
            </div>
            {item.unload_port || item.zone ? (
              <div>
                <dt>卸货港 / 分区</dt>
                <dd>
                  {item.unload_port || '—'}
                  {item.zone ? ` · ${item.zone}` : ''}
                </dd>
              </div>
            ) : null}
            <div>
              <dt>备注</dt>
              <dd>{item.notes || <span className="muted">—</span>}</dd>
            </div>
          </dl>
        </>
      )}
    </aside>
  );
}

function MiniOrderList({ items, currentStep, selectedStep, onSelect, colorLookup }) {
  const listRef = useRef(null);
  const minStep = items.length ? items[0].step_no : 0;
  const maxStep = items.length ? items[items.length - 1].step_no : 0;

  useEffect(() => {
    const listEl = listRef.current;
    if (!listEl) return;
    const target =
      selectedStep ?? (currentStep >= minStep && currentStep <= maxStep && items.length ? currentStep : null);
    if (target == null) return;
    const row = listEl.querySelector(`[data-mini-step="${target}"]`);
    if (!row) return;
    const top = row.offsetTop - listEl.clientHeight / 2 + row.clientHeight / 2;
    listEl.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
  }, [selectedStep, currentStep, items, minStep, maxStep]);

  if (!items.length) return null;

  return (
    <aside className="side-card mini-order-card">
      <div className="side-card-head">
        <div>
          <div className="eyebrow-line">ORDER</div>
          <h4>装柜顺序</h4>
        </div>
        <span className="badge badge-neutral">本柜 {items.length} 箱</span>
      </div>
      <div className="mini-list" ref={listRef}>
        {items.map((item) => {
          const selected = item.step_no === selectedStep;
          const visible = item.step_no <= currentStep;
          return (
            <button
              type="button"
              key={item.id ?? `${item.step_no}-${item.carton_index}`}
              data-mini-step={item.step_no}
              className={`mini-row ${selected ? 'is-selected' : ''} ${visible ? '' : 'is-pending'}`.trim()}
              onClick={() => onSelect?.(item.step_no)}
              title={`第 ${item.step_no} 步 · ${item.product_name || '货箱'} · ${item.supplier_name || ''}`}
            >
              <span className="mini-step">#{item.step_no}</span>
              <span
                className="supplier-dot"
                style={{ backgroundColor: lookupColor(colorLookup, item.supplier_id, item.supplier_name) }}
              />
              <span className="mini-name">{item.product_name || '货箱'}</span>
              <span className="mini-layer">L{item.layer_no}</span>
            </button>
          );
        })}
      </div>
      <p className="side-hint">点击任意步骤可跳转到该箱；播放/逐步按钮会同步高亮。</p>
    </aside>
  );
}

export default function ViewerStep({ shipment, plan, suppliers, notify, goRecommend, onPlanDeleted }) {
  const containers = plan?.containers || [];
  const allItems = plan?.packed_items || [];
  const unpackedItems = plan?.unpacked_items || [];
  const firstContainer = containers[0] || null;
  const firstItems = sortItems(allItems, firstContainer?.container_no || null);

  const [containerNo, setContainerNo] = useState(firstContainer?.container_no || null);
  const [view, setView] = useState('3d');
  const [currentStep, setCurrentStep] = useState(firstItems.length ? firstItems[firstItems.length - 1].step_no : 0);
  const [selectedStep, setSelectedStep] = useState(null);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [downloading, setDownloading] = useState(null);
  const [deletingPlan, setDeletingPlan] = useState(false);

  const stepRef = useRef(currentStep);
  stepRef.current = currentStep;

  const container = useMemo(
    () => containers.find((item) => item.container_no === containerNo) || containers[0] || null,
    [containers, containerNo],
  );
  const activeContainerNo = container?.container_no || null;

  const colorLookup = useMemo(
    () => makeColorLookup(suppliers || [], shipment?.suppliers || []),
    [suppliers, shipment?.suppliers],
  );

  const currentItems = useMemo(() => sortItems(allItems, activeContainerNo), [allItems, activeContainerNo]);
  const minStep = currentItems.length ? currentItems[0].step_no : 0;
  const maxStep = currentItems.length ? currentItems[currentItems.length - 1].step_no : 0;

  const selectedItem = useMemo(
    () => currentItems.find((item) => item.step_no === selectedStep) || null,
    [currentItems, selectedStep],
  );
  const currentStepItem = useMemo(
    () => currentItems.find((item) => item.step_no === currentStep) || null,
    [currentItems, currentStep],
  );
  const displayItem = selectedItem || currentStepItem;
  const detailMode = selectedItem ? 'selected' : currentStepItem ? 'current' : null;

  const hasPacked = Boolean(plan && (plan.status === 'packed' || containers.length > 0 || allItems.length > 0));

  // 播放：按速度逐步推进 currentStep，只显示 step_no <= currentStep 的箱子
  useEffect(() => {
    if (!playing || !currentItems.length) return undefined;
    const delay = Math.max(260, Math.round(920 / Math.max(0.1, Number(speed) || 1)));
    const timer = window.setInterval(() => {
      const cur = stepRef.current;
      const next = cur < minStep ? minStep : cur + 1;
      if (next > maxStep) {
        setPlaying(false);
        return;
      }
      stepRef.current = next;
      setCurrentStep(next);
      setSelectedStep(next);
      if (next >= maxStep) setPlaying(false);
    }, delay);
    return () => window.clearInterval(timer);
  }, [playing, speed, minStep, maxStep, currentItems.length]);

  const summaryStats = plan?.summary_stats || {};
  const totalLoadedVolume =
    toNumber(summaryStats.total_loaded_volume_cbm) ??
    containers.reduce((sum, c) => sum + (Number(c.loaded_volume_cbm) || 0), 0);
  const totalLoadedWeight =
    toNumber(summaryStats.total_loaded_weight_kg) ??
    containers.reduce((sum, c) => sum + (Number(c.loaded_weight_kg) || 0), 0);
  const totalLoadedCartons =
    toNumber(summaryStats.total_loaded_cartons) ??
    containers.reduce((sum, c) => sum + (Number(c.loaded_carton_count) || 0), 0);
  const totalUnpacked = Math.max(
    0,
    toNumber(summaryStats.total_unpacked_cartons) ??
      unpackedItems.reduce((sum, item) => sum + (Number(item.quantity) || 0), 0),
  );
  const overallHealth = summaryStats.overall_health || healthFromContainers(containers);
  const overallReasons = containers.flatMap((c) =>
    c.health && c.health !== 'green'
      ? (c.health_reasons || []).map((reason) => `${c.container_no}：${reason}`)
      : [],
  );
  const packedLabel = plan ? plan.packed_label || planContainerLabel(plan) || '未装入整柜' : '';
  const strategyKey = plan?.selected_strategy || 'A';
  const strategyLabel = plan?.recommendation?.strategies?.[strategyKey]?.label || `方案 ${strategyKey}`;
  const currency = (plan?.options?.currency || 'USD').trim() || 'USD';

  const cgWarnings = useMemo(
    () =>
      containers.flatMap((c) =>
        (c.cg?.warnings || []).map((warning, idx) => ({
          key: `${c.container_no}-${warning.code || idx}`,
          containerNo: c.container_no,
          code: c.code,
          level: warning.level || 'warning',
          message: warning.message || '',
        })),
      ),
    [containers],
  );

  const healthAlerts = useMemo(
    () =>
      containers
        .filter((c) => c.health && c.health !== 'green')
        .map((c) => ({
          containerNo: c.container_no,
          code: c.code,
          health: c.health,
          label: HEALTH_META[c.health]?.label || c.health,
          reasons: c.health_reasons || [],
        })),
    [containers],
  );

  const unpackedGroups = useMemo(() => {
    const map = {};
    unpackedItems.forEach((item) => {
      const category = UNPACKED_CATEGORY_META[item.category] ? item.category : 'unpacked';
      if (!map[category]) map[category] = [];
      map[category].push(item);
    });
    return UNPACKED_CATEGORY_ORDER.filter((category) => map[category]?.length).map((category) => {
      const items = map[category];
      return {
        category,
        meta: UNPACKED_CATEGORY_META[category],
        items,
        quantity: items.reduce((sum, item) => sum + (Number(item.quantity) || 0), 0),
      };
    });
  }, [unpackedItems]);

  const oversizeItems = useMemo(
    () =>
      unpackedItems.filter((item) => item.category === 'unpackable' || item.is_oversize || /建议.*(拆装|侧装|特殊柜)/.test(item.message || '')),
    [unpackedItems],
  );
  const oversizeMessages = useMemo(() => {
    const msgs = [];
    oversizeItems.forEach((item) => {
      if (item.message && !msgs.includes(item.message)) msgs.push(item.message);
    });
    return msgs;
  }, [oversizeItems]);

  const lclSummary = plan?.lcl_summary || null;
  const lclRecommended = Boolean(lclSummary?.recommended);
  const weightBranch = lclSummary?.weight_branch || null;
  const costSummary = plan?.cost_summary || null;
  const hasCostSummary = Boolean(
    costSummary && (costSummary.containers_cost != null || costSummary.lcl_cost != null || costSummary.estimated_total != null),
  );
  const packLog = Array.isArray(plan?.pack_log) ? plan.pack_log : [];
  const planWarnings = Array.isArray(plan?.warnings) ? plan.warnings : [];

  const supplierLegend = useMemo(() => {
    const map = new Map();
    currentItems.forEach((item) => {
      const key = item.supplier_id ?? item.supplier_name ?? 'unknown';
      if (!map.has(key)) {
        map.set(key, {
          key,
          name: item.supplier_name || '未知供应商',
          color: lookupColor(colorLookup, item.supplier_id, item.supplier_name),
          count: 0,
        });
      }
      map.get(key).count += 1;
    });
    return Array.from(map.values());
  }, [currentItems, colorLookup]);
  const stackConfirmCount = useMemo(
    () => currentItems.filter((item) => item.stack_confirm).length,
    [currentItems],
  );

  // -------------------------------------------------------------------------
  // 交互处理（全部在 hooks 之后、early return 之前定义，父组件已按方案 key 重挂载）
  // -------------------------------------------------------------------------
  const handleSelectStep = (step) => {
    if (!currentItems.length) return;
    setPlaying(false);
    setSelectedStep(step);
    if (step > stepRef.current) {
      stepRef.current = step;
      setCurrentStep(step);
    }
  };

  const handleSelectItemGlobal = (item) => {
    if (!item) return;
    if (!container || item.container_no !== container.container_no) {
      const targetItems = sortItems(allItems, item.container_no);
      const targetMin = targetItems.length ? targetItems[0].step_no : 0;
      const targetMax = targetItems.length ? targetItems[targetItems.length - 1].step_no : 0;
      const step = Math.min(Math.max(item.step_no, targetMin), targetMax);
      setPlaying(false);
      setContainerNo(item.container_no);
      stepRef.current = step;
      setCurrentStep(step);
      setSelectedStep(step);
    } else {
      handleSelectStep(item.step_no);
    }
  };

  const handleContainerChange = (nextNo) => {
    if (!nextNo || nextNo === activeContainerNo) return;
    const nextItems = sortItems(allItems, nextNo);
    setContainerNo(nextNo);
    setPlaying(false);
    const mx = nextItems.length ? nextItems[nextItems.length - 1].step_no : 0;
    stepRef.current = mx;
    setCurrentStep(mx);
    setSelectedStep(null);
  };

  const handleViewChange = (nextView) => {
    if (nextView === view) return;
    if (nextView !== '3d') setPlaying(false);
    setView(nextView);
  };

  const handleTogglePlay = () => {
    if (!currentItems.length) return;
    if (playing) {
      setPlaying(false);
      return;
    }
    if (stepRef.current >= maxStep) {
      const start = Math.max(0, minStep - 1);
      stepRef.current = start;
      setCurrentStep(start);
      setSelectedStep(null);
    }
    setPlaying(true);
  };

  const handlePrev = () => {
    if (!currentItems.length) return;
    setPlaying(false);
    const base = selectedStep ?? currentStep;
    const next = Math.max(Math.max(0, minStep - 1), base - 1);
    stepRef.current = next;
    setCurrentStep(next);
    setSelectedStep(next >= minStep ? next : null);
  };

  const handleNext = () => {
    if (!currentItems.length) return;
    const base = selectedStep ?? currentStep;
    const next = base < minStep ? minStep : Math.min(maxStep, base + 1);
    stepRef.current = next;
    setPlaying(false);
    setCurrentStep(next);
    setSelectedStep(next);
  };

  const handleReset = () => {
    if (!currentItems.length) return;
    setPlaying(false);
    const start = Math.max(0, minStep - 1);
    stepRef.current = start;
    setCurrentStep(start);
    setSelectedStep(null);
  };

  const handleShowAll = () => {
    if (!currentItems.length) return;
    setPlaying(false);
    stepRef.current = maxStep;
    setCurrentStep(maxStep);
    setSelectedStep(null);
  };

  const handleScrub = (value) => {
    if (!currentItems.length) return;
    setPlaying(false);
    const next = Math.min(Math.max(value, Math.max(0, minStep - 1)), maxStep);
    stepRef.current = next;
    setCurrentStep(next);
    setSelectedStep(next >= minStep ? next : null);
  };

  const handleDownload = async (kind) => {
    if (!plan || downloading) return;
    const url =
      kind === 'plan'
        ? `/api/plans/${plan.id}/excel`
        : `/api/shipments/${plan.shipment_id ?? shipment?.id}/unified-excel`;
    setDownloading(kind);
    try {
      await downloadAndSave(url, kind === 'plan' ? '装柜方案.xlsx' : '统一箱单.xlsx');
    } catch (err) {
      notify?.(err?.message || '下载失败，请稍后重试。', 'error');
    } finally {
      setDownloading(null);
    }
  };

  const handleDeletePlan = async () => {
    if (!plan || deletingPlan) return;
    const ok = window.confirm(
      `确定删除方案 #${plan.id}“${plan.name || '装柜方案'}”吗？\n\n` +
        '只会删除这个方案的推荐/装柜结果，批次、货行、上传文件和其他方案不受影响。此操作不可恢复。',
    );
    if (!ok) return;
    setDeletingPlan(true);
    try {
      const result = await apiDelete(`/api/plans/${plan.id}`);
      notify?.(result?.message || '方案已删除。', 'success');
      await onPlanDeleted?.();
    } catch (err) {
      notify?.(`删除方案失败：${err?.message || '未知错误'}`, 'error');
    } finally {
      setDeletingPlan(false);
    }
  };

  if (!plan) {
    return (
      <div className="page-step viewer-step">
        <StepHeading
          eyebrow="STEP 04 · 3D LOADING"
          title="3D 装柜结果与顺序"
          description="完成箱型推荐并按方案执行 3D 装柜后，这里会展示柜型汇总、3D 交互视图、分层俯视图、装柜顺序表与未装入清单。"
        />
        <div className="card card-pad">
          <EmptyState
            icon="cube"
            title="还没有可查看的装柜结果"
            action={
              <button type="button" className="btn btn-primary" onClick={() => goRecommend?.()}>
                <Icon name="arrowRight" size={16} />
                去第三步推荐并装柜
              </button>
            }
          >
            请先在第三步生成推荐方案，然后选择“按方案 A / B 开始 3D 装柜”。
          </EmptyState>
        </div>
      </div>
    );
  }

  if (!hasPacked) {
    return (
      <div className="page-step viewer-step">
        <StepHeading
          eyebrow="STEP 04 · 3D LOADING"
          title="3D 装柜结果与顺序"
          description="当前方案还没有执行 3D 装柜。"
        />
        <div className="card card-pad">
          <EmptyState
            icon="cube"
            title="该方案尚未执行 3D 装柜"
            action={
              <button type="button" className="btn btn-primary" onClick={() => goRecommend?.()}>
                <Icon name="arrowRight" size={16} />
                返回第三步开始装柜
              </button>
            }
          >
            当前方案 #{plan.id} 只有推荐结果，还没有实际摆放坐标。请回到第三步选择方案 A 或 B 执行 3D 装柜。
          </EmptyState>
        </div>
      </div>
    );
  }

  const hasContainers = containers.length > 0;
  const cgAllOk = hasContainers && containers.every((c) => c.cg?.within_limits !== false && !(c.cg?.warnings || []).length);
  const visibleForDisplay = currentItems.filter((item) => item.step_no <= currentStep).length;
  const totalNominal = containers.reduce((sum, c) => sum + (Number(c.nominal_volume_cbm) || 0), 0);
  const totalEffective = containers.reduce((sum, c) => sum + (Number(c.effective_volume_cbm) || 0), 0);
  const totalQuantity = containers.reduce((sum, c) => sum + (Number(c.quantity) || 1), 0);
  const overallVolumeUtil = totalNominal ? totalLoadedVolume / totalNominal : null;
  const overallEffectiveUtil = totalEffective ? totalLoadedVolume / totalEffective : null;
  const stabilityList = containers.map((c) => c.stability || {});
  const hasStability = containers.length > 0 && stabilityList.some((s) => s && s.logic_only);
  const hasStabilityCheck = hasStability && stabilityList.every((s) => s && s.logic_only);
  const dimsAllOk = hasStabilityCheck && stabilityList.every((s) => s.dimensions_ok);
  const antiFallAllOk = hasStabilityCheck && stabilityList.every((s) => s.anti_fall_ok);
  const stabilityMode = plan?.options?.packing_mode || stabilityList.find((s) => s?.packing_mode)?.packing_mode || 'balanced';
  const stabilityModeLabel = {
    balanced: '多策略平衡（层铺稳定 + 紧凑立柱取优）',
    layer_first: '层铺稳定优先（先底层再逐层）',
    compact: '紧凑立柱（靠柜尾集中向上）',
  }[stabilityMode] || stabilityMode;
  const stabilityMinSupport = stabilityList.length
    ? Math.min(...stabilityList.map((s) => Number(s?.min_support_ratio ?? 1)))
    : null;
  const stabilityRequiredSupport = stabilityList.length
    ? Math.max(...stabilityList.map((s) => Number(s?.min_support_ratio_required ?? 0.8)))
    : 0.8;
  const stabilityFloating = stabilityList.reduce((sum, s) => sum + Number(s?.floating_count || 0), 0);
  const stabilityBounds = stabilityList.reduce((sum, s) => sum + Number(s?.out_of_bounds_count || 0), 0);
  const stabilityOverlaps = stabilityList.reduce((sum, s) => sum + Number(s?.overlap_count || 0), 0);
  const stabilityHeavyLight = stabilityList.reduce((sum, s) => sum + Number(s?.heavy_over_light_count || 0), 0);
  const stabilityStackMarks = stabilityList.reduce((sum, s) => sum + Number(s?.stack_confirm_count || 0), 0);
  const stabilityCenterBad = stabilityList.reduce((sum, s) => sum + Number(s?.center_unsupported_count || 0), 0);

  return (
    <div className="page-step viewer-step">
      <StepHeading
        eyebrow="STEP 04 · 3D LOADING"
        title="3D 装柜结果与顺序"
        description="总箱单表格 + 可交互 3D 装柜 + 分层俯视图 + 装柜顺序表联动。金色描边表示当前选中箱体；播放装柜顺序时，只显示 step_no ≤ 当前步骤的箱体。"
      />

      {/* 顶部摘要 */}
      <section className="card card-pad viewer-summary">
        <div className="viewer-summary-main">
          <div>
            <div className="eyebrow-line">PACKED RESULT</div>
            <h3 className="viewer-plan-name">{plan.name || '装柜方案'}</h3>
            <div className="results-meta">
              <span>方案 #{plan.id}</span>
              <span>批次：{plan.shipment_name || shipment?.name || '—'}</span>
              <span>已选 / 实际方案：{strategyLabel}</span>
              <span>装柜时间：{fmtDateTime(plan.packed_at || plan.updated_at)}</span>
            </div>
          </div>
          <div className="viewer-downloads">
            <button
              type="button"
              className="btn btn-copper"
              onClick={() => handleDownload('plan')}
              disabled={Boolean(downloading)}
            >
              {downloading === 'plan' ? <Spinner size={15} /> : <Icon name="download" size={16} />}
              {downloading === 'plan' ? '正在生成…' : '下载装柜Excel'}
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => handleDownload('unified')}
              disabled={Boolean(downloading)}
            >
              {downloading === 'unified' ? <Spinner size={15} /> : <Icon name="download" size={16} />}
              {downloading === 'unified' ? '正在生成…' : '下载统一箱单'}
            </button>
            <button type="button" className="btn btn-ghost" onClick={() => goRecommend?.()}>
              <Icon name="arrowLeft" size={16} />
              返回第三步更换方案
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-danger-text"
              onClick={handleDeletePlan}
              disabled={deletingPlan || Boolean(downloading)}
              title="删除当前方案（不影响批次与货行）"
            >
              {deletingPlan ? <Spinner size={14} /> : null}
              {deletingPlan ? '删除中' : '删除方案'}
            </button>
          </div>
        </div>

        <div className="viewer-summary-stats">
          <div className="summary-highlight">
            <span>装柜结果</span>
            <strong>{packedLabel}</strong>
            <em>actual packed result</em>
          </div>
          <div>
            <span>合计装入体积</span>
            <strong>
              {fmtNum(totalLoadedVolume, 3)}
              <small>CBM</small>
            </strong>
          </div>
          <div>
            <span>合计装入重量</span>
            <strong>
              {fmtNum(totalLoadedWeight, 1)}
              <small>kg</small>
            </strong>
          </div>
          <div>
            <span>合计装入箱数</span>
            <strong>
              {fmtInt(totalLoadedCartons)}
              <small>箱</small>
            </strong>
          </div>
          <div className={totalUnpacked > 0 ? 'has-warn' : ''}>
            <span>未装入合计</span>
            <strong>
              {fmtInt(totalUnpacked)}
              <small>箱</small>
            </strong>
            <em>含 LCL / 未装入 / 不可装 / 受阻</em>
          </div>
          <div>
            <span>整体健康度</span>
            <div className="summary-health">
              <HealthBadge health={overallHealth} reasons={overallReasons} />
            </div>
          </div>
        </div>
      </section>

      {/* 三个硬目标：尺寸边界、纯逻辑防跌落、空间利用率 */}
      {hasStability ? (
        <section className="stability-grid" aria-label="装柜稳定与合规校验">
          <article className={`stability-card ${dimsAllOk ? 'is-ok' : 'is-warn'}`}>
            <header className="stability-head">
              <span className="stability-index">01</span>
              <div>
                <strong>尺寸边界与重叠硬校验</strong>
                <span>外包装尺寸逐一校验：不超柜、不重叠</span>
              </div>
              <span className={`badge ${dimsAllOk ? 'badge-ok' : 'badge-danger'}`}>{dimsAllOk ? '通过' : '异常'}</span>
            </header>
            <div className="stability-metrics">
              <div><span>越出柜内</span><b>{stabilityBounds} 箱</b></div>
              <div><span>箱体相互重叠</span><b>{stabilityOverlaps} 对</b></div>
              <div><span>校验箱数</span><b>{fmtInt(totalLoadedCartons)} 箱</b></div>
            </div>
            <p className="stability-note">
              单箱放入前按内长/内宽/内高逐项校验；尺寸放不下时不会硬塞，而是进入未装入清单并说明原因。当前结果{' '}
              {dimsAllOk ? '全部箱体在柜内、无重叠' : '存在异常，请按下方提示检查'}。
            </p>
          </article>
          <article className={`stability-card ${antiFallAllOk ? 'is-ok' : 'is-warn'}`}>
            <header className="stability-head">
              <span className="stability-index">02</span>
              <div>
                <strong>防跌落稳定 · 纯装柜逻辑</strong>
                <span>不依赖绑带/绳索/网等任何外部加固</span>
              </div>
              <span className={`badge ${antiFallAllOk ? 'badge-ok' : 'badge-danger'}`}>{antiFallAllOk ? '通过' : '异常'}</span>
            </header>
            <div className="stability-metrics">
              <div><span>最小底部支撑率</span><b>{stabilityMinSupport != null ? fmtPct(stabilityMinSupport, 0) : '—'}</b></div>
              <div><span>重心投影不达标</span><b>{stabilityCenterBad} 箱</b></div>
              <div><span>悬空/支撑不足</span><b>{stabilityFloating} 箱</b></div>
              <div><span>重压轻</span><b>{stabilityHeavyLight} 对</b></div>
              <div><span>堆码超限/确认标记</span><b>{stabilityStackMarks} 箱</b></div>
              <div><span>支撑率下限</span><b>{fmtPct(stabilityRequiredSupport, 0)}</b></div>
            </div>
            <p className="stability-note">
              装柜逻辑强制：每个离地箱的重心投影必须落在直接支撑面内、底部支撑率不低于下限、上方箱不得重于下方支撑箱、不可堆叠箱不承压、堆码层数不超上限。摆不下就换排序/换策略/换更大箱型，仍摆不下则列入未装入清单。
            </p>
          </article>
          <article className={`stability-card ${hasStabilityCheck ? 'is-ok' : 'is-warn'}`}>
            <header className="stability-head">
              <span className="stability-index">03</span>
              <div>
                <strong>空间利用率与摆放策略</strong>
                <span>多种排序与摆放方案试算后取优</span>
              </div>
              <span className="badge badge-info">纯逻辑稳定</span>
            </header>
            <div className="stability-metrics">
              <div><span>公称容积利用率</span><b>{overallVolumeUtil != null ? fmtPct(overallVolumeUtil, 1) : '—'}</b></div>
              <div><span>有效容积利用率</span><b>{overallEffectiveUtil != null ? fmtPct(overallEffectiveUtil, 1) : '—'}</b></div>
              <div><span>装入 / 未装入</span><b>{fmtInt(totalLoadedCartons)} / {fmtInt(totalUnpacked)} 箱</b></div>
            </div>
            <p className="stability-note">
              当前摆放策略：<b>{stabilityModeLabel}</b>。求解器按装入箱数、装入体积、堆码限制与支撑率综合取优；勾选卸货港顺序或供应商分区时，仍在各分区内执行同样的稳定硬校验。
            </p>
          </article>
        </section>
      ) : null}

      {/* 重心 / 健康度警告 */}
      {cgWarnings.length ? (
        <section className="cg-warning-card" role="alert">
          <div className="cg-warning-head">
            <span className="cg-warning-icon">
              <Icon name="alert" size={20} />
            </span>
            <div>
              <strong>重心校验提示（{cgWarnings.length} 条）</strong>
              <p>以下柜体重心超出建议范围。请调整上下配重（重货/大箱放底层、轻货放上层）后重新装柜；防跌落由装柜逻辑保证，不依赖外部绑扎。</p>
            </div>
          </div>
          <ul className="cg-warning-list">
            {cgWarnings.map((warning) => (
              <li key={warning.key} className={warning.containerNo === activeContainerNo ? 'is-current' : ''}>
                <button
                  type="button"
                  className="text-link"
                  onClick={() => handleContainerChange(warning.containerNo)}
                  title="切换到该柜查看"
                >
                  {warning.containerNo} · {warning.code}
                </button>
                <span>{warning.message}</span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {healthAlerts.length ? (
        <div className="alert-stack">
          {healthAlerts.map((alert) => (
            <div className={`alert ${alert.health === 'red' ? 'alert-error' : 'alert-warning'}`} key={alert.containerNo} role="status">
              <Icon name="alert" size={18} />
              <div className="alert-body">
                <strong>
                  {alert.containerNo}（{alert.code}）健康度：{alert.label}
                </strong>
                <ul className="plain-list">
                  {alert.reasons.map((reason, idx) => (
                    <li key={idx}>{reason}</li>
                  ))}
                </ul>
              </div>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => handleContainerChange(alert.containerNo)}>
                查看此柜
              </button>
            </div>
          ))}
        </div>
      ) : null}

      {/* 总箱单表格 */}
      <section className="card totals-card">
        <div className="table-card-head">
          <div>
            <div className="eyebrow-line">LOADING SUMMARY</div>
            <h3 className="panel-title">总箱单表格（柜型汇总）</h3>
            <p className="panel-desc">
              每个实际装柜的容器一行；末尾合计行的“未装入箱数”取 plan.summary_stats.total_unpacked_cartons（含 LCL、未装入、不可装与 blocked 行）。
              健康度可悬停或展开查看原因；单柜未装入箱数来自后端分柜统计。
            </p>
          </div>
          <div className="table-card-actions">
            <span className={`badge ${totalUnpacked > 0 ? 'badge-warn' : 'badge-ok'}`}>未装入合计 {fmtInt(totalUnpacked)} 箱</span>
          </div>
        </div>

        {hasContainers ? (
          <div className="table-scroll totals-table-wrap">
            <table className="data-table totals-table">
              <thead>
                <tr>
                  <th>柜号</th>
                  <th>箱型</th>
                  <th className="ta-right">数量</th>
                  <th className="ta-right">公称容积（CBM）</th>
                  <th className="ta-right">有效容积（CBM）</th>
                  <th className="ta-right">实际装入体积（CBM）</th>
                  <th className="ta-right">体积利用率</th>
                  <th className="ta-right">有效容积利用率</th>
                  <th className="ta-right">实际装入重量（kg）</th>
                  <th className="ta-right">重量利用率</th>
                  <th className="ta-right">装入箱数</th>
                  <th className="ta-right">未装入箱数</th>
                  <th>健康度</th>
                  <th>重心校验</th>
                </tr>
              </thead>
              <tbody>
                {containers.map((c) => {
                  const volumeUtil = ratioOr(c.volume_utilization, c.loaded_volume_cbm, c.nominal_volume_cbm);
                  const effectiveUtil = ratioOr(c.effective_utilization, c.loaded_volume_cbm, c.effective_volume_cbm);
                  const weightUtil = ratioOr(c.weight_utilization, c.loaded_weight_kg, c.max_payload_kg);
                  const cg = c.cg || {};
                  const cgWarningsFor = cg.warnings || [];
                  const cgOk = cg.within_limits !== false && cgWarningsFor.length === 0;
                  const cgTitle =
                    cgWarningsFor.length
                      ? cgWarningsFor.map((w) => w.message).join('；')
                      : cg.x_cm != null
                        ? `重心：距柜尾 ${fmtNum(cg.x_cm, 1)} cm（纵向 ${fmtNum(cg.longitudinal_position_pct, 1)}%）、距左侧 ${fmtNum(cg.y_cm, 1)} cm（横向偏差 ${fmtNum(cg.lateral_deviation_pct, 1)}%）、距底面 ${fmtNum(cg.z_cm, 1)} cm`
                        : '重心校验通过';
                  return (
                    <tr key={c.container_no}>
                      <td>
                        <button
                          type="button"
                          className={`container-link ${c.container_no === activeContainerNo ? 'is-active' : ''}`}
                          onClick={() => handleContainerChange(c.container_no)}
                          title="切换到该柜查看 3D"
                        >
                          {c.container_no}
                        </button>
                      </td>
                      <td>
                        <strong>{c.code}</strong>
                        <div className="sub">{c.name || '—'}</div>
                      </td>
                      <td className="num-cell ta-right">{fmtInt(c.quantity ?? 1)}</td>
                      <td className="num-cell ta-right">{fmtNum(c.nominal_volume_cbm, 2)}</td>
                      <td className="num-cell ta-right">{fmtNum(c.effective_volume_cbm, 2)}</td>
                      <td className="num-cell ta-right">
                        <strong>{fmtNum(c.loaded_volume_cbm, 3)}</strong>
                      </td>
                      <td className="num-cell ta-right">{fmtPct(volumeUtil, 1)}</td>
                      <td className="num-cell ta-right">{fmtPct(effectiveUtil, 1)}</td>
                      <td className="num-cell ta-right">{fmtNum(c.loaded_weight_kg, 1)}</td>
                      <td className="num-cell ta-right">{fmtPct(weightUtil, 1)}</td>
                      <td className="num-cell ta-right">{fmtInt(c.loaded_carton_count)}</td>
                      <td className="num-cell ta-right">{fmtInt(c.unpacked_count ?? 0)}</td>
                      <td>
                        <HealthCell health={c.health} reasons={c.health_reasons} />
                      </td>
                      <td>
                        <span className={`cg-flag ${cgOk ? 'is-ok' : 'is-warn'}`} title={cgTitle}>
                          <Icon name={cgOk ? 'check' : 'alert'} size={13} />
                          {cgOk ? '通过' : '需关注'}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
              <tfoot>
                <tr className="totals-row">
                  <td colSpan={2}>
                    <strong>合计 / 未装入</strong>
                    <div className="sub">{containers.length} 个柜 · LCL 阈值 {fmtNum(plan.lcl_threshold_cbm, 2)} CBM</div>
                  </td>
                  <td className="num-cell ta-right">{fmtInt(totalQuantity)}</td>
                  <td className="num-cell ta-right">{fmtNum(totalNominal, 2)}</td>
                  <td className="num-cell ta-right">{fmtNum(totalEffective, 2)}</td>
                  <td className="num-cell ta-right">
                    <strong>{fmtNum(totalLoadedVolume, 3)}</strong>
                  </td>
                  <td className="num-cell ta-right">{fmtPct(overallVolumeUtil, 1)}</td>
                  <td className="num-cell ta-right">{fmtPct(overallEffectiveUtil, 1)}</td>
                  <td className="num-cell ta-right">{fmtNum(totalLoadedWeight, 1)}</td>
                  <td className="num-cell ta-right">—</td>
                  <td className="num-cell ta-right">{fmtInt(totalLoadedCartons)}</td>
                  <td className="num-cell ta-right">
                    <strong className={totalUnpacked > 0 ? 'text-warn' : ''}>{fmtInt(totalUnpacked)}</strong>
                  </td>
                  <td>
                    <HealthBadge health={overallHealth} reasons={overallReasons} />
                  </td>
                  <td>
                    <span className={`cg-flag ${cgAllOk ? 'is-ok' : 'is-warn'}`}>
                      <Icon name={cgAllOk ? 'check' : 'alert'} size={13} />
                      {cgAllOk ? '全部通过' : '需关注'}
                    </span>
                  </td>
                </tr>
              </tfoot>
            </table>
          </div>
        ) : (
          <EmptyState icon="truck" title="没有成功装入任何整柜">
            当前方案没有形成可用的装柜容器，请查看下方未装入清单与自动求解日志，调整参数后返回第三步重新推荐。
          </EmptyState>
        )}
      </section>

      {/* 柜型切换 + 子视图 */}
      <section className="card viewer-workspace-card">
        {hasContainers ? (
          <>
            <div className="container-tabs" role="tablist" aria-label="选择容器">
              {containers.map((c) => (
                <button
                  key={c.container_no}
                  type="button"
                  role="tab"
                  aria-selected={c.container_no === activeContainerNo}
                  className={`container-tab ${c.container_no === activeContainerNo ? 'active' : ''}`}
                  onClick={() => handleContainerChange(c.container_no)}
                >
                  <span className="ctab-no">{c.container_no}</span>
                  <span className="ctab-code">{c.code}</span>
                  <span className="ctab-name">{c.name || ''}</span>
                  <HealthBadge health={c.health} showLabel={false} reasons={c.health_reasons} />
                  {c.stack_confirm_count ? <span className="ctab-warn">需确认堆码 {c.stack_confirm_count}</span> : null}
                </button>
              ))}
            </div>

            <div className="subview-bar">
              <div className="subview-tabs" role="tablist" aria-label="视图切换">
                <button
                  type="button"
                  role="tab"
                  aria-selected={view === '3d'}
                  className={view === '3d' ? 'active' : ''}
                  onClick={() => handleViewChange('3d')}
                >
                  <Icon name="cube" size={16} />
                  3D 装柜
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={view === 'top'}
                  className={view === 'top' ? 'active' : ''}
                  onClick={() => handleViewChange('top')}
                >
                  <Icon name="layers" size={16} />
                  分层俯视图
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={view === 'order'}
                  className={view === 'order' ? 'active' : ''}
                  onClick={() => handleViewChange('order')}
                >
                  <Icon name="list" size={16} />
                  顺序表
                </button>
              </div>
              <div className="subview-info">
                {container ? (
                  <>
                    <span>
                      当前柜 <strong>{container.container_no}</strong> · {container.code}
                    </span>
                    <span>实际装入 {fmtNum(container.loaded_volume_cbm, 3)} CBM</span>
                    <span>{fmtNum(container.loaded_weight_kg, 1)} kg</span>
                    <span>{fmtInt(container.loaded_carton_count)} 箱</span>
                    <span>
                      健康度：<HealthBadge health={container.health} reasons={container.health_reasons} />
                    </span>
                  </>
                ) : null}
              </div>
            </div>

            {view === '3d' ? (
              <div className="viewer-workspace with-side">
                <div className="viewer-main">
                  <ThreeViewer
                    key={`${plan.id}-${container.container_no}`}
                    container={container}
                    items={currentItems}
                    colorLookup={colorLookup}
                    currentStep={currentStep}
                    selectedStep={selectedStep}
                    onSelectStep={handleSelectStep}
                    playing={playing}
                    speed={speed}
                    onTogglePlay={handleTogglePlay}
                    onPrev={handlePrev}
                    onNext={handleNext}
                    onReset={handleReset}
                    onShowAll={handleShowAll}
                    onSpeedChange={setSpeed}
                    onScrub={handleScrub}
                  />
                </div>
                <aside className="viewer-side">
                  <SelectionCard item={selectedItem || currentStepItem} mode={detailMode} playing={playing} hasItems={currentItems.length > 0} view="3d" colorLookup={colorLookup} />
                  <MiniOrderList
                    items={currentItems}
                    currentStep={currentStep}
                    selectedStep={selectedStep}
                    onSelect={handleSelectStep}
                    colorLookup={colorLookup}
                  />
                  <div className="side-card legend-card">
                    <div className="eyebrow-line">LEGEND</div>
                    <h4>供应商图例</h4>
                    <div className="legend-list">
                      {supplierLegend.map((item) => (
                        <span key={item.key}>
                          <span className="supplier-dot" style={{ backgroundColor: item.color }} />
                          {item.name}
                          <small>{item.count} 箱</small>
                        </span>
                      ))}
                    </div>
                    <div className="legend-notes">
                      <span>
                        <i className="legend-swatch swatch-gold" /> 金色描边 / 罩层 = 当前高亮箱体
                      </span>
                      <span className="muted">顶部数字 = 全局装柜步骤号（step_no）；短名 = 供应商。</span>
                      {stackConfirmCount ? (
                        <span className="legend-stack-warn">
                          <Icon name="alert" size={13} /> 本柜有 {stackConfirmCount} 箱需确认堆码强度（见顺序表）
                        </span>
                      ) : null}
                    </div>
                  </div>
                </aside>
              </div>
            ) : null}

            {view === 'top' ? (
              <div className="viewer-workspace with-side">
                <div className="viewer-main">
                  <TopView
                    container={container}
                    items={currentItems}
                    selectedStep={selectedStep}
                    onSelectStep={handleSelectStep}
                    colorLookup={colorLookup}
                  />
                </div>
                <aside className="viewer-side">
                  <SelectionCard item={selectedItem || currentStepItem} mode={detailMode} playing={playing} hasItems={currentItems.length > 0} view="top" colorLookup={colorLookup} />
                  <div className="side-card legend-card">
                    <div className="eyebrow-line">LEGEND</div>
                    <h4>供应商图例</h4>
                    <div className="legend-list">
                      {supplierLegend.map((item) => (
                        <span key={item.key}>
                          <span className="supplier-dot" style={{ backgroundColor: item.color }} />
                          {item.name}
                          <small>{item.count} 箱</small>
                        </span>
                      ))}
                    </div>
                    <div className="legend-notes">
                      <span>
                        <i className="legend-swatch swatch-gold" /> 金色描边 = 当前选中
                      </span>
                      <span className="muted">切换上方层号可查看不同堆码层；悬停箱体可看完整信息。</span>
                    </div>
                  </div>
                </aside>
              </div>
            ) : null}

            {view === 'order' ? (
              <OrderTable
                containers={containers}
                items={allItems}
                containerNo={container.container_no}
                selectedStep={selectedStep}
                onSelectItem={handleSelectItemGlobal}
                colorLookup={colorLookup}
              />
            ) : null}
          </>
        ) : (
          <div className="card-pad">
            <EmptyState icon="layers" title="没有可展示的柜内视图">
              当前方案没有装入任何箱体，因此没有 3D 场景、俯视图或顺序表。请查看下方“未装入 / LCL 清单”和求解日志。
            </EmptyState>
          </div>
        )}
      </section>

      {/* 未装入 / LCL 清单 */}
      <section className="card card-pad unpacked-card">
        <div className="panel-head">
          <div>
            <div className="eyebrow-line">UNLOADED &amp; LCL</div>
            <h3 className="panel-title">未装入 / LCL 清单与建议</h3>
            <p className="panel-desc">
              未装入的货物不会消失：按 LCL、未装入、不可装（尺寸/重量超限）、待处理（blocked）分类列出。单箱尺寸超限会特别给出侧装 / 拆装 / 特殊柜建议。
            </p>
          </div>
          <div className="panel-head-actions">
            <span className={`badge ${totalUnpacked > 0 ? 'badge-warn' : 'badge-ok'}`}>未装入合计 {fmtInt(totalUnpacked)} 箱</span>
            {lclSummary ? <span className="badge badge-neutral">LCL 阈值 {fmtNum(lclSummary.threshold_cbm ?? plan.lcl_threshold_cbm, 2)} CBM</span> : null}
          </div>
        </div>

        <div className="lcl-grid">
          {lclSummary ? (
            lclRecommended ? (
              <div className="lcl-summary-box">
                <div className="lcl-summary-head">
                  <div>
                    <div className="mini-label">LCL 建议</div>
                    <p className="lcl-message">{lclSummary.message || '剩余货物建议走 LCL。'}</p>
                  </div>
                  <span className="badge badge-warn">建议转 LCL</span>
                </div>
                <div className="lcl-metrics">
                  <div>
                    <span>剩余体积</span>
                    <strong>
                      {fmtNum(lclSummary.volume_cbm, 3)}
                      <small>CBM</small>
                    </strong>
                  </div>
                  <div>
                    <span>剩余重量</span>
                    <strong>
                      {fmtNum(lclSummary.weight_kg, 1)}
                      <small>kg</small>
                    </strong>
                  </div>
                  <div>
                    <span>箱数</span>
                    <strong>
                      {fmtInt(lclSummary.carton_count)}
                      <small>箱</small>
                    </strong>
                  </div>
                  <div>
                    <span>计费体积</span>
                    <strong>
                      {fmtNum(lclSummary.chargeable_cbm, 2)}
                      <small>CBM</small>
                    </strong>
                  </div>
                  <div>
                    <span>货物密度</span>
                    <strong>{lclSummary.density_kg_per_cbm != null ? fmtNum(lclSummary.density_kg_per_cbm, 1) : '—'}</strong>
                  </div>
                  <div>
                    <span>LCL 单价</span>
                    <strong>
                      {lclSummary.lcl_unit_price != null ? `${fmtNum(lclSummary.lcl_unit_price, 2)}` : '未填'}
                      {lclSummary.lcl_unit_price != null ? <small>{currency}/CBM</small> : null}
                    </strong>
                  </div>
                  <div>
                    <span>LCL 估算费用</span>
                    <strong className="cost-strong">{fmtMoney(lclSummary.estimated_cost, currency, '未填单价')}</strong>
                  </div>
                </div>
                {lclSummary.chargeable_basis ? (
                  <p className="lcl-basis">
                    <Icon name="info" size={14} /> 计费依据：{lclSummary.chargeable_basis}
                  </p>
                ) : null}
              </div>
            ) : (
              <div className="lcl-summary-box lcl-empty">
                <div className="lcl-summary-head">
                  <div>
                    <div className="mini-label">LCL 建议</div>
                    <p className="lcl-message">{lclSummary.message || '全部已确认货物均已装入，无 LCL 剩余。'}</p>
                  </div>
                  <span className="badge badge-ok">无 LCL 剩余</span>
                </div>
              </div>
            )
          ) : null}

          {hasCostSummary ? (
            <div className="cost-summary-box">
              <div className="cost-summary-head">
                <div className="mini-label">费用估算（粗略）</div>
                <span className="rough-tag">币种 {currency} · 粗略估算</span>
              </div>
              <dl className="cost-list">
                <div>
                  <dt>整柜费用</dt>
                  <dd>{fmtMoney(costSummary.containers_cost, currency, '未填 / 不完整')}</dd>
                </div>
                <div>
                  <dt>LCL 费用</dt>
                  <dd>{fmtMoney(costSummary.lcl_cost, currency, '未填 / 不适用')}</dd>
                </div>
                <div className="cost-total">
                  <dt>估算总额</dt>
                  <dd>{fmtMoney(costSummary.estimated_total, currency, '未填价格，不做推断')}</dd>
                </div>
              </dl>
              {costSummary.missing_container_prices?.length ? (
                <p className="rough-note">缺少包箱价：{costSummary.missing_container_prices.join('、')}，相关费用未计入。</p>
              ) : null}
            </div>
          ) : null}
        </div>

        {weightBranch ? (
          <div className="viewer-weight-branch">
            <WeightBranchCard branch={weightBranch} currency={currency} />
          </div>
        ) : null}

        {oversizeMessages.length ? (
          <div className="oversize-callout" role="alert">
            <span className="oversize-icon">
              <Icon name="alert" size={20} />
            </span>
            <div>
              <strong>超尺寸 / 超重特别提示 · 建议侧装 / 拆装 / 特殊柜</strong>
              <ul>
                {oversizeMessages.map((msg, idx) => (
                  <li key={idx}>{msg}</li>
                ))}
              </ul>
              <p>这些货物不会静默丢弃，已明确列入下方“无法装入（超限）”清单；请与供应商确认能否拆装、侧装或改用特殊柜。</p>
            </div>
          </div>
        ) : null}

        {unpackedGroups.length ? (
          <div className="unpacked-groups">
            {unpackedGroups.map((group) => (
              <div className={`unpacked-group tone-${group.meta.tone}`} key={group.category}>
                <div className="unpacked-group-head">
                  <h4>
                    <span className={`cat-dot cat-${group.category}`} />
                    {group.meta.label}
                    <span className="count-badge">
                      {group.items.length} 项 / {fmtInt(group.quantity)} 箱
                    </span>
                  </h4>
                  <p>{group.meta.hint}</p>
                </div>
                <div className="table-scroll">
                  <table className="data-table unpacked-table">
                    <thead>
                      <tr>
                        <th>供应商</th>
                        <th>产品</th>
                        <th className="ta-right">数量</th>
                        <th>单箱尺寸（cm）</th>
                        <th className="ta-right">重量（kg）</th>
                        <th className="ta-right">体积（CBM）</th>
                        <th>说明 / 建议</th>
                      </tr>
                    </thead>
                    <tbody>
                      {group.items.map((item, idx) => (
                        <tr key={item.id ?? `${group.category}-${idx}`}>
                          <td>{item.supplier_name || '—'}</td>
                          <td>
                            <strong>{item.product_name || '未命名产品'}</strong>
                            <div className="sub">
                              {item.item_no || '无货号'}
                              {item.carton_no ? ` · 箱号 ${item.carton_no}` : ''}
                            </div>
                          </td>
                          <td className="num-cell ta-right">{fmtInt(item.quantity)} 箱</td>
                          <td>{unpackedDims(item.dimensions_cm)}</td>
                          <td className="num-cell ta-right">{item.weight_kg != null ? fmtNum(item.weight_kg, 1) : '—'}</td>
                          <td className="num-cell ta-right">{item.volume_cbm != null ? fmtNum(item.volume_cbm, 3) : '—'}</td>
                          <td className={`unpacked-message-cell ${group.category === 'unpackable' ? 'is-strong' : ''}`}>
                            {item.message || '—'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="all-clear-panel">
            <Icon name="check" size={18} />
            <span>没有未装入或待处理的货物：全部已确认货行均已装入整柜，且无 LCL 剩余。</span>
          </div>
        )}

        {unpackedGroups.length === 0 && lclRecommended ? null : null}
      </section>

      {/* 求解日志 */}
      <section className="card card-pad packlog-card">
        <div className="panel-head">
          <div>
            <div className="eyebrow-line">SOLVER LOG</div>
            <h3 className="panel-title">自动追加 / 重新求解日志</h3>
            <p className="panel-desc">
              记录装柜求解从初始尝试到自动追加整柜并重算的全过程；即使没有触发自动追加，也会保留初始求解记录。
            </p>
          </div>
          <div className="panel-head-actions">
            <span className="badge badge-neutral">{packLog.length} 条日志</span>
          </div>
        </div>
        {packLog.length ? (
          <ol className="packlog-list">
            {packLog.map((entry, idx) => (
              <li key={`${entry.iteration ?? idx}-${entry.action ?? idx}-${idx}`}>
                <div className="packlog-head">
                  <span className="packlog-iter">第 {entry.iteration ?? idx} 轮</span>
                  <span className="packlog-action">{PACK_LOG_LABEL[entry.action] || entry.action || '求解'}</span>
                  {entry.appended_code ? <span className="badge badge-warn">追加 1×{entry.appended_code}</span> : null}
                </div>
                <p>{entry.message || '—'}</p>
                {entry.reason ? <p className="sub">触发原因：{entry.reason}</p> : null}
              </li>
            ))}
          </ol>
        ) : (
          <p className="muted">本次装柜没有返回求解日志；通常表示初始求解已完成。</p>
        )}

        {planWarnings.length ? (
          <details className="plan-warnings">
            <summary>
              <Icon name="info" size={15} />
              方案提示（{planWarnings.length} 条）
              <Icon name="chevronDown" size={15} className="details-chevron" />
            </summary>
            <ul>
              {planWarnings.map((warning, idx) => (
                <li key={warning.code || idx} className={`tone-${warning.level || 'warning'}`}>
                  {warning.message}
                </li>
              ))}
            </ul>
          </details>
        ) : null}
      </section>

      <p className="viewer-footnote">
        <Icon name="info" size={14} />
        所有体量、重量与利用率按当前装柜结果计算；金额均为按你输入单价计算的粗略估算（币种 {currency}），未计目的港费用、最低计费与附加费。
      </p>
    </div>
  );
}
