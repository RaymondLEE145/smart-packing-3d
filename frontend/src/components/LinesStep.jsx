import { Fragment, useMemo, useState } from 'react';
import { apiDelete, apiPatch, downloadAndSave } from '../api.js';
import {
  FIELD_LABEL,
  fmtInt,
  fmtNum,
  fmtPct,
  getBlockingReasons,
  hexToRgba,
  isLineLow,
  lowFieldsText,
  makeColorLookup,
  lookupColor,
  sourceInfo,
  toNumber,
} from '../constants.js';
import { Icon } from './Icons.jsx';
import LineEditModal from './LineEditModal.jsx';
import { EmptyState, Modal, Spinner, StepHeading } from './ui.jsx';

function fmtDim(value) {
  const n = toNumber(value);
  if (n === null) return '—';
  return Number.isInteger(n) ? String(n) : String(Math.round(n * 100) / 100);
}

function SourceBadge({ source, conflict }) {
  if (conflict) return <span className="badge badge-danger">冲突</span>;
  const map = {
    declared: { label: '标注', cls: 'badge-source-declared' },
    derived: { label: '推算', cls: 'badge-source-derived' },
    none: { label: '缺失', cls: 'badge-danger' },
  };
  const item = map[source] || { label: source || '—', cls: 'badge-neutral' };
  return <span className={`badge source-badge ${item.cls}`}>{item.label}</span>;
}

function ConfidenceBadge({ value }) {
  const n = toNumber(value);
  if (n === null) return <span className="muted">—</span>;
  const tone = n >= 0.9 ? 'badge-ok' : n >= 0.75 ? 'badge-warn' : 'badge-danger';
  return <span className={`badge ${tone}`}>{fmtPct(n, 1)}</span>;
}

export default function LinesStep({
  shipment,
  suppliers,
  notify,
  onLinePatched,
  refreshShipment,
  refreshAfterDeletion,
  goRecommend,
  goUpload,
}) {
  const [busyKey, setBusyKey] = useState(null);
  const [bulk, setBulk] = useState(null);
  const [actionError, setActionError] = useState('');
  const [editLine, setEditLine] = useState(null);
  const [confirmGo, setConfirmGo] = useState(false);
  const [goBusy, setGoBusy] = useState(false);
  const [downloading, setDownloading] = useState(false);

  const lines = useMemo(
    () =>
      [...(shipment.lines || [])].sort(
        (a, b) => Number(a.supplier_id) - Number(b.supplier_id) || Number(a.id) - Number(b.id),
      ),
    [shipment.lines],
  );

  const colorLookup = useMemo(
    () => makeColorLookup(suppliers, shipment.suppliers || []),
    [suppliers, shipment.suppliers],
  );

  const supplierNameMap = useMemo(() => {
    const map = {};
    (shipment.suppliers || []).forEach((item) => {
      if (item.supplier_id != null) map[item.supplier_id] = item.supplier_name;
    });
    (suppliers || []).forEach((item) => {
      if (item.id != null && !map[item.id]) map[item.id] = item.name;
    });
    return map;
  }, [shipment.suppliers, suppliers]);

  const supplierCards = useMemo(() => {
    const groups = new Map();
    lines.forEach((line) => {
      const key = line.supplier_id ?? `name:${line.supplier_name || '未知'}`;
      if (!groups.has(key)) {
        const name = line.supplier_name || supplierNameMap[line.supplier_id] || `供应商 ${line.supplier_id ?? ''}`;
        groups.set(key, {
          key,
          supplierId: line.supplier_id,
          name,
          color: lookupColor(colorLookup, line.supplier_id, name),
          lineCount: 0,
          cartons: 0,
          volume: 0,
          weight: 0,
          blocked: 0,
          issues: 0,
        });
      }
      const g = groups.get(key);
      g.lineCount += 1;
      g.cartons += Number(line.carton_count) || 0;
      g.volume += Number(line.line_volume_cbm) || 0;
      g.weight += Number(line.line_weight_kg) || 0;
      if (getBlockingReasons(line).length) g.blocked += 1;
      if (line.needs_review) g.issues += 1;
    });
    return Array.from(groups.values());
  }, [lines, colorLookup, supplierNameMap]);

  const totals = useMemo(() => {
    const blockedLines = lines.filter((line) => getBlockingReasons(line).length > 0);
    return {
      lineCount: lines.length,
      cartons: lines.reduce((sum, l) => sum + (Number(l.carton_count) || 0), 0),
      volume: lines.reduce((sum, l) => sum + (Number(l.line_volume_cbm) || 0), 0),
      weight: lines.reduce((sum, l) => sum + (Number(l.line_weight_kg) || 0), 0),
      issues: lines.filter((line) => line.needs_review).length,
      blockedLines,
      blockedCount: blockedLines.length,
      packableCount: lines.length - blockedLines.length,
    };
  }, [lines]);

  const bulkCandidates = useMemo(
    () =>
      lines.filter((line) => {
        const reasons = getBlockingReasons(line);
        return (
          line.carton_count_inferred &&
          !line.carton_count_confirmed &&
          (Number(line.carton_count) || 0) > 0 &&
          reasons.every((reason) => reason.code === 'carton_unconfirmed')
        );
      }),
    [lines],
  );

  const locked = busyKey !== null || Boolean(bulk) || goBusy || downloading;

  const refreshAfterChange = async () => {
    try {
      await refreshShipment?.();
    } catch (err) {
      notify?.(`修改已保存，但刷新批次汇总失败：${err?.message || '未知错误'}`, 'error');
    }
  };

  const doPatch = async (line, payload, busy, successMessage) => {
    setActionError('');
    setBusyKey(busy);
    try {
      const updated = await apiPatch(`/api/lines/${line.id}`, payload);
      onLinePatched?.(updated);
      await refreshAfterChange();
      notify?.(successMessage, 'success');
      return updated;
    } catch (err) {
      const message = err?.message || '更新货行失败';
      setActionError(message);
      notify?.(message, 'error');
      return null;
    } finally {
      setBusyKey(null);
    }
  };

  const handleConfirmCartons = async (line) => {
    if ((Number(line.carton_count) || 0) <= 0) {
      setEditLine(line);
      notify?.('箱数必须大于 0 才能确认，请先在编辑弹窗里补录箱数。', 'info');
      return;
    }
    await doPatch(
      line,
      { carton_count_confirmed: true },
      `confirm:${line.id}`,
      `“${line.product_name}”的箱数已确认。`,
    );
  };

  const handleBasis = async (line, field, basis) => {
    const isVolume = field === 'volume_basis';
    const label = isVolume ? `行总体积采用${basis === 'declared' ? '标注值' : '推算值'}` : `行总重量采用${basis === 'declared' ? '标注值' : '推算值'}`;
    await doPatch(line, { [field]: basis }, `basis:${line.id}:${field}:${basis}`, `${label}。`);
  };

  const handleDeleteLine = async (line) => {
    if (locked) return;
    const ok = window.confirm(
      `确定删除货行“${line.product_name || `#${line.id}`}”吗？\n\n` +
        '该行货量会从统一箱单和推荐中移除；当前批次的旧方案会同步删除（3D/Excel 不能继续引用已删货物），需要重新推荐。此操作不可恢复。',
    );
    if (!ok) return;
    setActionError('');
    setBusyKey(`delete:${line.id}`);
    try {
      const result = await apiDelete(`/api/lines/${line.id}`);
      notify?.(result?.message || '货行已删除。', 'success');
      if (refreshAfterDeletion) await refreshAfterDeletion(shipment.id);
      else await refreshAfterChange();
    } catch (err) {
      const message = err?.message || '删除货行失败';
      setActionError(message);
      notify?.(message, 'error');
    } finally {
      setBusyKey(null);
    }
  };

  const handleBulkConfirm = async () => {
    if (!bulkCandidates.length || locked) return;
    setActionError('');
    const candidates = bulkCandidates;
    setBulk({ running: true, done: 0, total: candidates.length });
    let ok = 0;
    const failures = [];
    for (const line of candidates) {
      try {
        const updated = await apiPatch(`/api/lines/${line.id}`, { carton_count_confirmed: true });
        onLinePatched?.(updated);
        ok += 1;
        setBulk({ running: true, done: ok, total: candidates.length });
      } catch (err) {
        failures.push(`${line.product_name || `行 #${line.id}`}：${err?.message || '确认失败'}`);
      }
    }
    await refreshAfterChange();
    setBulk(null);
    if (failures.length) {
      const message = `已确认 ${ok} 行；${failures.length} 行失败：${failures[0]}`;
      setActionError(message);
      notify?.(message, 'error');
    } else {
      notify?.(`已确认 ${ok} 行推断箱数。`, 'success');
    }
  };

  const handleModalSave = async (payload) => {
    const updated = await apiPatch(`/api/lines/${editLine.id}`, payload);
    onLinePatched?.(updated);
    setActionError('');
    setEditLine(null);
    await refreshAfterChange();
    notify?.(`货行“${updated.product_name}”已更新，批次汇总已刷新。`, 'success');
  };

  const handleDownloadUnified = async () => {
    if (downloading) return;
    setDownloading(true);
    try {
      await downloadAndSave(`/api/shipments/${shipment.id}/unified-excel`, '统一箱单.xlsx');
    } catch (err) {
      notify?.(err?.message || '下载统一箱单失败', 'error');
    } finally {
      setDownloading(false);
    }
  };

  const goNow = async () => {
    setConfirmGo(false);
    if (goBusy) return;
    setGoBusy(true);
    try {
      await goRecommend?.();
    } catch (err) {
      notify?.(err?.message || '无法进入推荐步骤', 'error');
    } finally {
      setGoBusy(false);
    }
  };

  const handleGoRecommendClick = () => {
    if (!lines.length || goBusy) return;
    if (totals.blockedCount > 0) setConfirmGo(true);
    else goNow();
  };

  const supplierColor = (line) => lookupColor(colorLookup, line.supplier_id, line.supplier_name);
  const supplierName = (line) => line.supplier_name || supplierNameMap[line.supplier_id] || `供应商 ${line.supplier_id ?? ''}`;
  const lowTitle = (line, group) =>
    isLineLow(line, group) ? `低置信度字段，请人工核对：${lowFieldsText(line) || '请核对本字段'}` : undefined;
  const cellLow = (line, group) => (isLineLow(line, group) ? 'cell-low' : '');

  const empty = lines.length === 0;

  return (
    <div className="page-step lines-step">
      <StepHeading
        eyebrow="STEP 02 · UNIFIED LINES"
        title="我的统一货行"
        description="所有供应商的箱单在同一批次内统一为同一套字段并按供应商分组展示。核对低置信度字段、确认推断箱数、解决标注/推算冲突后，才能进入 3D 装柜。"
      >
        <div className="heading-actions">
          <button
            type="button"
            className="btn btn-copper"
            onClick={handleDownloadUnified}
            disabled={empty || downloading}
          >
            {downloading ? <Spinner size={15} /> : <Icon name="download" size={16} />}
            {downloading ? '正在生成…' : '下载统一箱单（我的格式）Excel'}
          </button>
          <button
            type="button"
            className="btn btn-primary btn-lg"
            onClick={handleGoRecommendClick}
            disabled={empty || goBusy}
          >
            {goBusy ? <Spinner size={16} /> : <Icon name="arrowRight" size={17} />}
            {goBusy ? '正在刷新批次…' : '确认完成，去推荐箱型'}
          </button>
        </div>
      </StepHeading>

      <div className="info-strip">
        <Icon name="info" size={16} />
        <span>
          同一供应商的多份箱单已按规则叠加汇总；<strong>不同供应商严格隔离</strong>。灰色单元格 = 低置信度字段（人工修正后自动消失）；
          黄色“待确认箱数”必须人工确认；体积/重量冲突必须显式选择采用标注值或推算值。
        </span>
      </div>

      {actionError ? (
        <div className="alert alert-error" role="alert">
          <Icon name="alert" size={18} />
          <div className="alert-body">
            <strong>操作未完全成功</strong>
            <span>{actionError}</span>
          </div>
          <button type="button" className="icon-btn" onClick={() => setActionError('')} aria-label="关闭提示">
            <Icon name="close" size={16} />
          </button>
        </div>
      ) : null}

      {empty ? (
        <section className="card card-pad">
          <EmptyState
            icon="box"
            title="当前批次还没有统一货行"
            action={
              <button type="button" className="btn btn-primary" onClick={() => goUpload?.()}>
                <Icon name="upload" size={16} />
                去上传箱单
              </button>
            }
          >
            上传供应商箱单并识别完成后，这里会按供应商汇总并展示全部统一货行。
          </EmptyState>
        </section>
      ) : (
        <>
          <section className="summary-section" aria-label="供应商汇总">
            <div className="summary-grid">
              {supplierCards.map((card) => (
                <article
                  className="supplier-summary-card"
                  key={card.key}
                  style={{ '--sup-color': card.color, '--sup-soft': hexToRgba(card.color, 0.07) }}
                >
                  <div className="supplier-card-head">
                    <span className="supplier-dot" style={{ backgroundColor: card.color }} />
                    <h3 title={card.name}>{card.name}</h3>
                    <span className="supplier-lines">{card.lineCount} 行</span>
                  </div>
                  <div className="supplier-stats">
                    <div>
                      <span>总箱数</span>
                      <strong>{fmtInt(card.cartons)}</strong>
                    </div>
                    <div>
                      <span>总体积</span>
                      <strong>
                        {fmtNum(card.volume, 3)}
                        <small>CBM</small>
                      </strong>
                    </div>
                    <div>
                      <span>总重量</span>
                      <strong>
                        {fmtNum(card.weight, 2)}
                        <small>kg</small>
                      </strong>
                    </div>
                  </div>
                  <div className="supplier-card-foot">
                    <span className="badge badge-neutral">供应商 {card.supplierId ?? '—'}</span>
                    {card.blocked ? <span className="badge badge-danger">{card.blocked} 行不可装柜</span> : <span className="badge badge-ok">无阻塞行</span>}
                    {card.issues ? <span className="badge badge-warn">{card.issues} 行待核对</span> : null}
                  </div>
                </article>
              ))}

              <article className="supplier-summary-card total-card">
                <div className="supplier-card-head">
                  <span className="total-mark">
                    <Icon name="layers" size={16} />
                  </span>
                  <h3>全部供应商合计</h3>
                  <span className="supplier-lines">{totals.lineCount} 行</span>
                </div>
                <div className="supplier-stats">
                  <div>
                    <span>总箱数</span>
                    <strong>{fmtInt(totals.cartons)}</strong>
                  </div>
                  <div>
                    <span>总体积</span>
                    <strong>
                      {fmtNum(totals.volume, 3)}
                      <small>CBM</small>
                    </strong>
                  </div>
                  <div>
                    <span>总重量</span>
                    <strong>
                      {fmtNum(totals.weight, 2)}
                      <small>kg</small>
                    </strong>
                  </div>
                </div>
                <div className="supplier-card-foot">
                  <span className="badge badge-neutral">{supplierCards.length} 家供应商</span>
                  <span className="badge badge-ok">可装柜 {totals.packableCount} 行</span>
                  {totals.issues ? <span className="badge badge-warn">问题行 {totals.issues}</span> : null}
                  {totals.blockedCount ? <span className="badge badge-danger">不可装柜 {totals.blockedCount}</span> : <span className="badge badge-ok">无不可装柜行</span>}
                </div>
              </article>
            </div>
          </section>

          {totals.blockedCount > 0 ? (
            <section className="card card-pad blocked-panel" aria-label="无法进入装柜的货行">
              <div className="panel-head">
                <div>
                  <div className="eyebrow-line">BLOCKING REASONS</div>
                  <h3 className="panel-title">以下 {totals.blockedCount} 行暂不能进入 3D 装柜</h3>
                  <p className="panel-desc">逐项处理后即可进入推荐；未处理的行会在推荐接口中跳过，并列入 blocked_lines，不会静默进入装柜。</p>
                </div>
              </div>
              <div className="blocked-list">
                {totals.blockedLines.map((line) => {
                  const color = supplierColor(line);
                  return (
                    <div className="blocked-row" key={line.id}>
                      <div className="blocked-product">
                        <span className="supplier-dot" style={{ backgroundColor: color }} />
                        <div>
                          <strong>{line.product_name || '未命名产品'}</strong>
                          <span>
                            {supplierName(line)} · {line.item_no || '无货号'} · {fmtInt(line.carton_count)} 箱
                          </span>
                        </div>
                      </div>
                      <div className="blocked-reasons">
                        {getBlockingReasons(line).map((reason) => (
                          <span className="badge badge-danger" key={reason.code}>
                            {reason.message}
                          </span>
                        ))}
                      </div>
                      <button type="button" className="btn btn-secondary btn-sm" onClick={() => setEditLine(line)} disabled={locked || Boolean(bulk)}>
                        <Icon name="edit" size={14} />
                        编辑修复
                      </button>
                    </div>
                  );
                })}
              </div>
            </section>
          ) : (
            <div className="alert alert-success all-clear">
              <Icon name="check" size={17} />
              <div className="alert-body">
                <span>全部 {lines.length} 行都已满足进入 3D 装柜的前置条件（箱数已确认、无冲突、尺寸完整）。</span>
              </div>
            </div>
          )}

          <section className="card table-card">
            <div className="table-card-head">
              <div>
                <div className="eyebrow-line">LINE ITEMS</div>
                <h3 className="panel-title">统一货行明细</h3>
                <div className="overview-flags">
                  <span className="badge badge-neutral">共 {totals.lineCount} 行</span>
                  <span className={`badge ${totals.issues ? 'badge-warn' : 'badge-soft'}`}>问题行 {totals.issues}</span>
                  <span className={`badge ${totals.blockedCount ? 'badge-danger' : 'badge-soft'}`}>不可装柜 {totals.blockedCount}</span>
                  <span className="badge badge-ok">可装柜 {totals.packableCount}</span>
                  {totals.issues > 0 ? <span className="legend-inline">问题行 = 需要人工核对的行（低置信度 / 待确认 / 冲突 / 缺失）</span> : null}
                </div>
              </div>
              <div className="table-card-actions">
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={handleBulkConfirm}
                  disabled={!bulkCandidates.length || locked}
                  title={
                    bulkCandidates.length
                      ? '只确认“仅缺箱数确认、其他条件已满足”的推断箱数行；不会替用户解决体积/重量冲突。'
                      : '当前没有可一键确认的推断箱数行（冲突行、缺尺寸行不会被自动确认）'
                  }
                >
                  {bulk ? <Spinner size={14} /> : <Icon name="check" size={15} />}
                  {bulk ? `确认中 ${bulk.done}/${bulk.total}…` : `一键确认所有可装柜的推断箱数${bulkCandidates.length ? `（${bulkCandidates.length}）` : ''}`}
                </button>
              </div>
            </div>

            <div className="table-scroll lines-table-wrap">
              <table className="data-table lines-table">
                <thead>
                  <tr>
                    <th className="col-index">序号</th>
                    <th>供应商</th>
                    <th>产品名称</th>
                    <th>货号</th>
                    <th>箱号</th>
                    <th className="ta-right">每箱件数</th>
                    <th className="ta-right">箱数</th>
                    <th>单箱尺寸（cm）</th>
                    <th className="ta-right">单箱毛重（kg）</th>
                    <th>行总体积 / 来源</th>
                    <th>行总重量 / 来源</th>
                    <th>来源文件 / 行号</th>
                    <th>置信度</th>
                    <th>状态 / 操作</th>
                  </tr>
                </thead>
                <tbody>
                  {lines.map((line, index) => {
                    const color = supplierColor(line);
                    const reasons = getBlockingReasons(line);
                    const blocked = reasons.length > 0;
                    const lowSet = line.low_confidence_fields || [];
                    const groupStart = index === 0 || lines[index - 1].supplier_id !== line.supplier_id;
                    const dimsComplete = [line.length_cm, line.width_cm, line.height_cm].every(
                      (v) => typeof toNumber(v) === 'number' && toNumber(v) > 0,
                    );
                    const source = sourceInfo(line);
                    const hasVolumeConflict = Boolean(line.volume_conflict);
                    const hasWeightConflict = Boolean(line.weight_conflict);
                    const inferredUnconfirmed = line.carton_count_inferred && !line.carton_count_confirmed;
                    const countConfirmBusy = busyKey === `confirm:${line.id}`;
                    const manualFields = (line.manual_fields || [])
                      .filter((f) => !['volume_basis', 'weight_basis', 'carton_count_confirmed'].includes(f))
                      .map((f) => FIELD_LABEL[f] || f);
                    return (
                      <Fragment key={line.id}>
                        <tr
                          className={`line-row ${groupStart ? 'group-start' : ''} ${blocked ? 'row-blocked' : ''}`.trim()}
                          style={{ '--sup-color': color, '--tint': hexToRgba(color, groupStart ? 0.07 : 0.028) }}
                        >
                          <td className="num-cell col-index">{index + 1}</td>
                          <td>
                            <span className="supplier-tag" title={supplierName(line)}>
                              <span className="supplier-dot" style={{ backgroundColor: color }} />
                              {supplierName(line)}
                            </span>
                          </td>
                          <td className={`${cellLow(line, 'product_name')} product-cell`} title={lowTitle(line, 'product_name')}>
                            <div className="cell-strong">{line.product_name || <span className="text-danger">缺少产品名称</span>}</div>
                            <div className="cell-badges">
                              {line.manual_corrected ? (
                                <span
                                  className="badge badge-manual"
                                  title={manualFields.length ? `人工修正字段：${manualFields.join('、')}` : '人工修正或已人工确认/选择采用值'}
                                >
                                  人工修正
                                </span>
                              ) : null}
                              {lowSet.length ? <span className="badge badge-low">低置信度 {lowSet.length} 项</span> : null}
                            </div>
                            {line.warnings?.length && (line.volume_source === 'none' || line.weight_source === 'none') ? (
                              <div className="cell-note text-warn">
                                {line.warnings.filter((w) => w.code === 'volume_missing' || w.code === 'weight_missing').map((w) => w.message).join('；')}
                              </div>
                            ) : null}
                            {(line.warnings || []).some((w) => w.code === 'unit_assumed_cm') ? (
                              <div className="cell-note text-warn">
                                {(line.warnings || []).find((w) => w.code === 'unit_assumed_cm')?.message}
                              </div>
                            ) : null}
                          </td>
                          <td className={cellLow(line, 'item_no')} title={lowTitle(line, 'item_no')}>
                            {line.item_no || <span className="muted">—</span>}
                          </td>
                          <td className={cellLow(line, 'carton_no')} title={lowTitle(line, 'carton_no')}>
                            {line.carton_no || <span className="muted">—</span>}
                          </td>
                          <td className={`num-cell ta-right ${cellLow(line, 'pcs_per_carton')}`} title={lowTitle(line, 'pcs_per_carton')}>
                            {line.pcs_per_carton != null ? fmtNum(line.pcs_per_carton, 0, '—') : <span className="muted">—</span>}
                          </td>
                          <td
                            className={`num-cell ta-right carton-cell ${cellLow(line, 'carton_count')}`}
                            title={lowTitle(line, 'carton_count')}
                          >
                            <div className="carton-number">{fmtInt(line.carton_count)}</div>
                            <div className="cell-badges end">
                              {line.carton_count_confirmed ? (
                                <span className="badge badge-ok">已确认</span>
                              ) : inferredUnconfirmed ? (
                                <span className="badge badge-warn" title="箱数由总件数/每箱件数等关系推断，必须人工确认后才能进入 3D 装柜。">
                                  待确认箱数
                                </span>
                              ) : (
                                <span className="badge badge-warn">箱数未确认</span>
                              )}
                              {line.carton_count_inferred ? <span className="badge badge-neutral">推断</span> : null}
                            </div>
                          </td>
                          <td className={cellLow(line, 'dimensions')} title={lowTitle(line, 'dimensions')}>
                            {dimsComplete ? (
                              <span className="num dims-value">
                                {fmtDim(line.length_cm)} × {fmtDim(line.width_cm)} × {fmtDim(line.height_cm)}
                              </span>
                            ) : (
                              <span className="text-danger missing-mark">
                                <Icon name="alert" size={13} />
                                尺寸缺失
                              </span>
                            )}
                          </td>
                          <td className={`num-cell ta-right ${cellLow(line, 'gross_weight_kg')}`} title={lowTitle(line, 'gross_weight_kg')}>
                            {toNumber(line.gross_weight_kg) != null && Number(line.gross_weight_kg) > 0 ? (
                              fmtNum(line.gross_weight_kg, 2)
                            ) : (
                              <span className="text-danger">未填</span>
                            )}
                          </td>
                          <td className={`totals-cell ${cellLow(line, 'volume')}`} title={lowTitle(line, 'volume')}>
                            <div className="total-value">
                              {line.line_volume_cbm != null ? (
                                <>
                                  <span className="num">{fmtNum(line.line_volume_cbm, 4)}</span>
                                  <small>CBM</small>
                                </>
                              ) : (
                                <span className="text-danger">缺失</span>
                              )}
                            </div>
                            <SourceBadge source={line.volume_source} conflict={hasVolumeConflict} />
                          </td>
                          <td className={`totals-cell ${cellLow(line, 'weight')}`} title={lowTitle(line, 'weight')}>
                            <div className="total-value">
                              {line.line_weight_kg != null ? (
                                <>
                                  <span className="num">{fmtNum(line.line_weight_kg, 2)}</span>
                                  <small>kg</small>
                                </>
                              ) : (
                                <span className="text-danger">缺失</span>
                              )}
                            </div>
                            <SourceBadge source={line.weight_source} conflict={hasWeightConflict} />
                          </td>
                          <td className="source-cell">
                            <div className="source-file" title={source.file}>
                              {source.file}
                            </div>
                            <div className="sub">{source.position}</div>
                          </td>
                          <td>
                            <ConfidenceBadge value={line.confidence} />
                          </td>
                          <td className="status-action-cell">
                            <div className="cell-badges">
                              {blocked ? (
                                <span className="badge badge-danger">不可装柜</span>
                              ) : (
                                <span className="badge badge-ok">可装柜</span>
                              )}
                              {line.needs_review && !blocked ? <span className="badge badge-warn">待核对</span> : null}
                            </div>
                            {blocked ? (
                              <ul className="inline-reasons">
                                {reasons.map((reason) => (
                                  <li key={reason.code}>{reason.message}</li>
                                ))}
                              </ul>
                            ) : null}
                            <div className="row-actions">
                              {!line.carton_count_confirmed ? (
                                <button
                                  type="button"
                                  className="btn btn-copper btn-xs"
                                  onClick={() => handleConfirmCartons(line)}
                                  disabled={locked || Boolean(bulk)}
                                >
                                  {countConfirmBusy ? <Spinner size={12} /> : null}
                                  {countConfirmBusy ? '确认中…' : '确认箱数'}
                                </button>
                              ) : null}
                              <button
                                type="button"
                                className="btn btn-secondary btn-xs"
                                onClick={() => setEditLine(line)}
                                disabled={locked || Boolean(bulk)}
                              >
                                <Icon name="edit" size={13} />
                                编辑
                              </button>
                              <button
                                type="button"
                                className="btn btn-danger btn-xs"
                                onClick={() => handleDeleteLine(line)}
                                disabled={locked || Boolean(bulk)}
                              >
                                {busyKey === `delete:${line.id}` ? <Spinner size={12} /> : null}
                                {busyKey === `delete:${line.id}` ? '删除中' : '删除'}
                              </button>
                            </div>
                          </td>
                        </tr>

                        {hasVolumeConflict || hasWeightConflict ? (
                          <tr className="conflict-row">
                            <td />
                            <td colSpan={13}>
                              <div className="conflict-stack">
                                {hasVolumeConflict ? (
                                  <div className="conflict-item">
                                    <div className="conflict-text">
                                      <strong>
                                        <Icon name="alert" size={15} />
                                        行总体积冲突：标注 vs 推算
                                      </strong>
                                      <span>
                                        标注值 <b>{fmtNum(line.declared_volume_cbm, 4)} CBM</b>
                                        <em>vs</em>
                                        推算值 <b>{fmtNum(line.derived_volume_cbm, 4)} CBM</b>
                                        <small>未选择采用值前，该行不可进入 3D 装柜</small>
                                      </span>
                                    </div>
                                    <div className="conflict-actions">
                                      <button
                                        type="button"
                                        className="btn btn-primary btn-sm"
                                        onClick={() => handleBasis(line, 'volume_basis', 'declared')}
                                        disabled={locked || Boolean(bulk) || line.declared_volume_cbm == null}
                                      >
                                        {busyKey === `basis:${line.id}:volume_basis:declared` ? <Spinner size={13} /> : null}
                                        采用标注值
                                      </button>
                                      <button
                                        type="button"
                                        className="btn btn-secondary btn-sm"
                                        onClick={() => handleBasis(line, 'volume_basis', 'derived')}
                                        disabled={locked || Boolean(bulk) || line.derived_volume_cbm == null}
                                      >
                                        {busyKey === `basis:${line.id}:volume_basis:derived` ? <Spinner size={13} /> : null}
                                        采用推算值
                                      </button>
                                    </div>
                                  </div>
                                ) : null}
                                {hasWeightConflict ? (
                                  <div className="conflict-item">
                                    <div className="conflict-text">
                                      <strong>
                                        <Icon name="alert" size={15} />
                                        行总重量冲突：标注 vs 推算
                                      </strong>
                                      <span>
                                        标注值 <b>{fmtNum(line.declared_weight_kg, 2)} kg</b>
                                        <em>vs</em>
                                        推算值 <b>{fmtNum(line.derived_weight_kg, 2)} kg</b>
                                        <small>未选择采用值前，该行不可进入 3D 装柜</small>
                                      </span>
                                    </div>
                                    <div className="conflict-actions">
                                      <button
                                        type="button"
                                        className="btn btn-primary btn-sm"
                                        onClick={() => handleBasis(line, 'weight_basis', 'declared')}
                                        disabled={locked || Boolean(bulk) || line.declared_weight_kg == null}
                                      >
                                        {busyKey === `basis:${line.id}:weight_basis:declared` ? <Spinner size={13} /> : null}
                                        采用标注值
                                      </button>
                                      <button
                                        type="button"
                                        className="btn btn-secondary btn-sm"
                                        onClick={() => handleBasis(line, 'weight_basis', 'derived')}
                                        disabled={locked || Boolean(bulk) || line.derived_weight_kg == null}
                                      >
                                        {busyKey === `basis:${line.id}:weight_basis:derived` ? <Spinner size={13} /> : null}
                                        采用推算值
                                      </button>
                                    </div>
                                  </div>
                                ) : null}
                              </div>
                            </td>
                          </tr>
                        ) : null}
                      </Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <div className="table-foot-legend">
              <span>
                <i className="legend-swatch swatch-low" /> 灰色底 = 低置信度字段
              </span>
              <span>
                <i className="legend-swatch swatch-warn" /> 黄色徽标 = 推断箱数待确认
              </span>
              <span>
                <i className="legend-swatch swatch-danger" /> 警示色 = 尺寸/重量缺失
              </span>
              <span>
                <i className="legend-swatch swatch-conflict" /> 冲突行需要显式选择采用值
              </span>
              <span className="legend-tail">横向滚动可查看全部 14 列 →</span>
            </div>
          </section>
        </>
      )}

      {editLine ? (
        <LineEditModal
          line={editLine}
          onClose={() => setEditLine(null)}
          onSubmit={handleModalSave}
          onOpenRecommend={goRecommend}
        />
      ) : null}

      <Modal
        open={confirmGo}
        title="有货行暂时无法进入 3D 装柜"
        subtitle="继续前请确认"
        onClose={() => setConfirmGo(false)}
        width={660}
        footer={
          <div className="modal-actions-between">
            <span className="muted small">可装柜 {totals.packableCount} 行 · 不可装柜 {totals.blockedCount} 行</span>
            <div className="modal-actions">
              <button type="button" className="btn btn-secondary" onClick={() => setConfirmGo(false)}>
                返回处理
              </button>
              <button type="button" className="btn btn-primary" onClick={goNow} disabled={goBusy}>
                {goBusy ? <Spinner size={15} /> : <Icon name="arrowRight" size={16} />}
                {goBusy ? '正在前往…' : '仍然去推荐'}
              </button>
            </div>
          </div>
        }
      >
        <div className="alert alert-warning">
          <Icon name="alert" size={18} />
          <div className="alert-body">
            <strong>推荐接口会跳过以下 {totals.blockedCount} 行，并在结果中列入 blocked_lines</strong>
            <span>这些行不会进入推荐与 3D 装柜。你可以现在继续，也可以先返回处理。</span>
          </div>
        </div>
        {totals.packableCount === 0 ? (
          <div className="alert alert-error">
            <Icon name="alert" size={18} />
            <div className="alert-body">
              <span>当前所有货行都不能装柜；继续前往推荐可能因“没有可进入 3D 装柜的货行”而失败。建议先修复至少一行。</span>
            </div>
          </div>
        ) : null}
        <ul className="modal-blocked-list">
          {totals.blockedLines.map((line) => (
            <li key={line.id}>
              <div>
                <strong>{line.product_name || '未命名产品'}</strong>
                <span>
                  {supplierName(line)} · {fmtInt(line.carton_count)} 箱
                </span>
              </div>
              <div className="blocked-reasons">
                {getBlockingReasons(line).map((reason) => (
                  <span className="badge badge-danger" key={reason.code}>
                    {reason.message}
                  </span>
                ))}
              </div>
            </li>
          ))}
        </ul>
      </Modal>
    </div>
  );
}
