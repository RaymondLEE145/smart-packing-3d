import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { apiDelete, apiGet } from './api.js';
import { PRODUCT_NAME, PRODUCT_SUBTITLE, shipmentStatusLabel } from './constants.js';
import { BrandMark, Icon } from './components/Icons.jsx';
import { Spinner } from './components/ui.jsx';
import UploadStep from './components/UploadStep.jsx';
import LinesStep from './components/LinesStep.jsx';
import RecommendStep from './components/RecommendStep.jsx';
import ViewerStep from './components/ViewerStep.jsx';

const STEPS = [
  { id: 1, label: '上传箱单', short: '上传' },
  { id: 2, label: '统一货行', short: '货行' },
  { id: 3, label: '推荐方案', short: '推荐' },
  { id: 4, label: '3D 装柜', short: '3D' },
];

function syncUrlShipment(id) {
  const url = new URL(window.location.href);
  if (id) url.searchParams.set('shipment', String(id));
  else url.searchParams.delete('shipment');
  window.history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
}

function hasPackedResult(plan) {
  return Boolean(plan && (plan.status === 'packed' || plan.containers?.length || plan.packed_items?.length));
}

export default function App() {
  const [booting, setBooting] = useState(true);
  const [bootError, setBootError] = useState('');
  const [settings, setSettings] = useState(null);
  const [suppliers, setSuppliers] = useState([]);
  const [shipments, setShipments] = useState([]);
  const [containerTypes, setContainerTypes] = useState([]);
  const [shipment, setShipment] = useState(null);
  const [plan, setPlan] = useState(null);
  const [step, setStep] = useState(1);
  const [busyShipment, setBusyShipment] = useState(false);
  const [uploadEpoch, setUploadEpoch] = useState(0);
  const [toasts, setToasts] = useState([]);

  const revRef = useRef(0);
  const refreshSeqRef = useRef(0);
  const currentIdRef = useRef(null);
  const shipmentsSeqRef = useRef(0);
  const toastSeqRef = useRef(0);
  const toastTimersRef = useRef(new Map());
  const bootStartedRef = useRef(false);

  // ------------------------------ toasts ------------------------------
  const dismissToast = useCallback((id) => {
    const timer = toastTimersRef.current.get(id);
    if (timer) {
      window.clearTimeout(timer);
      toastTimersRef.current.delete(id);
    }
    setToasts((prev) => prev.filter((toast) => toast.id !== id));
  }, []);

  const notify = useCallback((message, type = 'info', timeout) => {
    const text = String(message || '').trim();
    if (!text) return;
    const id = ++toastSeqRef.current;
    setToasts((prev) => [...prev.slice(-3), { id, message: text, type }]);
    const ms = timeout ?? (type === 'error' ? 7000 : type === 'success' ? 4200 : 5200);
    const timer = window.setTimeout(() => {
      toastTimersRef.current.delete(id);
      setToasts((prev) => prev.filter((toast) => toast.id !== id));
    }, ms);
    toastTimersRef.current.set(id, timer);
  }, []);

  useEffect(
    () => () => {
      toastTimersRef.current.forEach((timer) => window.clearTimeout(timer));
      toastTimersRef.current.clear();
    },
    [],
  );

  // ------------------------------ data helpers ------------------------------
  const refreshShipmentsList = useCallback(
    async ({ silent = true } = {}) => {
      const seq = ++shipmentsSeqRef.current;
      try {
        const list = await apiGet('/api/shipments');
        if (seq === shipmentsSeqRef.current && Array.isArray(list)) setShipments(list);
        return list;
      } catch (err) {
        if (!silent) notify(`刷新批次列表失败：${err?.message || '未知错误'}`, 'error');
        return null;
      }
    },
    [notify],
  );

  const refreshShipmentById = useCallback(
    async (id, { quiet = true } = {}) => {
      if (!id) return null;
      const numericId = Number(id);
      const seq = ++refreshSeqRef.current;
      const revAtStart = revRef.current;
      try {
        const data = await apiGet(`/api/shipments/${numericId}`);
        // 若请求期间发生了本地修改或切换批次，则丢弃这个可能过期的响应。
        if (revAtStart !== revRef.current) return null;
        if (seq !== refreshSeqRef.current) return null;
        if (currentIdRef.current !== numericId) return null;
        setShipment(data);
        refreshShipmentsList({ silent: true });
        return data;
      } catch (err) {
        if (!quiet) notify(`刷新批次详情失败：${err?.message || '未知错误'}`, 'error');
        throw err;
      }
    },
    [notify, refreshShipmentsList],
  );

  const fetchAndRestoreShipment = useCallback(async (id) => {
    const data = await apiGet(`/api/shipments/${id}`);
    let loadedPlan = null;
    if (data.latest_plan_id) {
      try {
        const candidate = await apiGet(`/api/plans/${data.latest_plan_id}`);
        if (candidate && candidate.shipment_id === data.id) loadedPlan = candidate;
      } catch {
        /* 历史方案读取失败不影响批次本身 */
      }
    }
    return { shipment: data, plan: loadedPlan };
  }, []);

  const initialLoad = useCallback(async () => {
    setBooting(true);
    setBootError('');
    try {
      const [settingsData, suppliersData, shipmentsData, containerTypeData] = await Promise.all([
        apiGet('/api/settings'),
        apiGet('/api/suppliers'),
        apiGet('/api/shipments'),
        apiGet('/api/container-types'),
      ]);
      const safeSettings = settingsData && typeof settingsData === 'object' ? settingsData : {};
      const safeSuppliers = Array.isArray(suppliersData) ? suppliersData : [];
      const safeShipments = Array.isArray(shipmentsData) ? shipmentsData : [];
      const safeTypes = Array.isArray(containerTypeData) ? containerTypeData : [];
      setSettings(safeSettings);
      setSuppliers(safeSuppliers);
      setShipments(safeShipments);
      setContainerTypes(safeTypes);

      const params = new URLSearchParams(window.location.search);
      let urlId = Number(params.get('shipment'));
      if (!Number.isFinite(urlId) || urlId <= 0) urlId = null;

      let result = null;
      if (urlId) {
        try {
          result = await fetchAndRestoreShipment(urlId);
        } catch (err) {
          notify(`URL 中指定的批次无法加载：${err?.message || '未知错误'}，已改为加载最近批次。`, 'error');
        }
      }
      if (!result && safeShipments.length) {
        try {
          result = await fetchAndRestoreShipment(safeShipments[0].id);
        } catch (err) {
          notify(`加载最近批次失败：${err?.message || '未知错误'}`, 'error');
        }
      }

      if (result) {
        revRef.current += 1;
        refreshSeqRef.current += 1;
        currentIdRef.current = result.shipment.id;
        setShipment(result.shipment);
        setPlan(result.plan);
        syncUrlShipment(result.shipment.id);
        if (result.plan?.status === 'packed') setStep(4);
        else if (result.plan?.recommendation) setStep(3);
        else setStep(result.shipment.lines?.length ? 2 : 1);
      } else {
        revRef.current += 1;
        currentIdRef.current = null;
        setShipment(null);
        setPlan(null);
        setStep(1);
        syncUrlShipment(null);
      }
    } catch (err) {
      setBootError(err?.message || '初始化加载失败，请确认后端服务已启动。');
    } finally {
      setBooting(false);
    }
  }, [fetchAndRestoreShipment, notify]);

  useEffect(() => {
    if (bootStartedRef.current) return;
    bootStartedRef.current = true;
    initialLoad();
  }, [initialLoad]);

  const loadShipment = useCallback(
    async (id, { restorePlan = false, manual = false } = {}) => {
      if (!id) return null;
      setBusyShipment(true);
      try {
        let loadedPlan = null;
        let data;
        if (restorePlan) {
          const result = await fetchAndRestoreShipment(id);
          data = result.shipment;
          loadedPlan = result.plan;
        } else {
          data = await apiGet(`/api/shipments/${id}`);
        }
        revRef.current += 1;
        refreshSeqRef.current += 1;
        currentIdRef.current = data.id;
        setShipment(data);
        setPlan(loadedPlan);
        if (loadedPlan?.status === 'packed') setStep(4);
        else if (loadedPlan?.recommendation) setStep(3);
        else setStep(data.lines?.length ? 2 : 1);
        syncUrlShipment(data.id);
        refreshShipmentsList({ silent: true });
        return data;
      } catch (err) {
        notify(`加载批次失败：${err?.message || '未知错误'}`, 'error');
        if (manual) return null;
        return null;
      } finally {
        setBusyShipment(false);
      }
    },
    [fetchAndRestoreShipment, notify, refreshShipmentsList],
  );

  // ------------------------------ handlers ------------------------------
  const handleShipmentSelect = async (value) => {
    if (busyShipment) return;
    setUploadEpoch((v) => v + 1);
    if (!value) {
      revRef.current += 1;
      refreshSeqRef.current += 1;
      currentIdRef.current = null;
      setShipment(null);
      setPlan(null);
      setStep(1);
      syncUrlShipment(null);
      return;
    }
    await loadShipment(Number(value), { restorePlan: false, manual: true });
  };

  const clearCurrentBatch = useCallback(() => {
    revRef.current += 1;
    refreshSeqRef.current += 1;
    currentIdRef.current = null;
    setShipment(null);
    setPlan(null);
    setStep(1);
    syncUrlShipment(null);
    refreshShipmentsList({ silent: true });
  }, [refreshShipmentsList]);

  // After deleting a file / line / supplier / batch: re-read the batch list, reload the current
  // batch (if it still exists) and drop any stale plan. If the batch disappeared, reset to upload.
  const refreshAfterDeletion = useCallback(
    async (shipmentId) => {
      const list = await refreshShipmentsList({ silent: true });
      const targetId = shipmentId != null ? Number(shipmentId) : currentIdRef.current ? Number(currentIdRef.current) : null;
      const exists = targetId != null && list?.some((s) => Number(s.id) === targetId);
      if (!exists) {
        if (targetId == null || Number(currentIdRef.current) === targetId) {
          clearCurrentBatch();
        }
        return null;
      }
      if (Number(currentIdRef.current) === targetId) {
        revRef.current += 1;
        refreshSeqRef.current += 1;
        try {
          const detail = await apiGet(`/api/shipments/${targetId}`);
          setShipment(detail);
          setPlan(null);
          return detail;
        } catch (err) {
          if (err?.status === 404) clearCurrentBatch();
          else throw err;
        }
      }
      return null;
    },
    [clearCurrentBatch, refreshShipmentsList],
  );

  const handleSuppliersChanged = useCallback(async () => {
    try {
      const list = await apiGet('/api/suppliers');
      if (Array.isArray(list)) setSuppliers(list);
    } catch {
      /* keep current list on transient error */
    }
    await refreshShipmentsList({ silent: true });
    const id = currentIdRef.current;
    if (!id) return;
    try {
      const detail = await apiGet(`/api/shipments/${id}`);
      revRef.current += 1;
      refreshSeqRef.current += 1;
      setShipment(detail);
      if (plan?.id) {
        // supplier rename is propagated to saved packed-item snapshots; re-read the plan
        // so labels in the 3D/order view are not stale until a full page refresh
        try {
          const updatedPlan = await apiGet(`/api/plans/${plan.id}`);
          setPlan(updatedPlan);
        } catch {
          /* keep current plan; it may have just been removed or still loading */
        }
      }
    } catch (err) {
      if (err?.status === 404) clearCurrentBatch();
    }
  }, [clearCurrentBatch, plan?.id, refreshShipmentsList]);

  const handleDeleteCurrentShipment = useCallback(async () => {
    const current = currentIdRef.current ? shipment : null;
    if (!current || busyShipment) return;
    const ok = window.confirm(
      `确定删除批次“${current.name}”吗？\n\n` +
        '该批次的所有上传文件、识别/合并货行、全部方案和原文件都会删除，此操作不可恢复。供应商档案会保留，可继续用于新批次。',
    );
    if (!ok) return;
    setBusyShipment(true);
    try {
      const result = await apiDelete(`/api/shipments/${current.id}`);
      notify?.(result?.message || '批次已删除。', 'success');
      setUploadEpoch((v) => v + 1);
      await refreshAfterDeletion(null);
      setStep(1);
    } catch (err) {
      notify(`删除批次失败：${err?.message || '未知错误'}`, 'error');
    } finally {
      setBusyShipment(false);
    }
  }, [busyShipment, notify, refreshAfterDeletion, shipment]);

  const handleSupplierCreated = useCallback(async (created) => {
    setSuppliers((prev) => {
      if (!created?.id) return prev;
      if (prev.some((item) => item.id === created.id)) return prev;
      return [...prev, created].sort((a, b) => Number(a.id) - Number(b.id));
    });
    try {
      const list = await apiGet('/api/suppliers');
      if (Array.isArray(list)) setSuppliers(list);
    } catch {
      /* 本地已追加，后台刷新失败不阻塞 */
    }
  }, []);

  const handleUploadActivity = useCallback(
    async (data) => {
      try {
        try {
          const supplierList = await apiGet('/api/suppliers');
          if (Array.isArray(supplierList)) setSuppliers(supplierList);
        } catch {
          /* ignore */
        }
        await refreshShipmentsList({ silent: true });
        if (data?.shipment_id) {
          const detail = await apiGet(`/api/shipments/${data.shipment_id}`);
          revRef.current += 1;
          refreshSeqRef.current += 1;
          currentIdRef.current = detail.id;
          setShipment(detail);
          setPlan(null);
          setStep(1);
          syncUrlShipment(detail.id);
        }
      } catch (err) {
        notify(`上传成功，但刷新批次数据失败：${err?.message || '未知错误'}。可稍后点击批次下拉框重新加载。`, 'error');
      }
    },
    [notify, refreshShipmentsList],
  );

  const openLines = useCallback(
    async (shipmentId) => {
      if (!shipmentId) return;
      setBusyShipment(true);
      try {
        const detail = await apiGet(`/api/shipments/${shipmentId}`);
        revRef.current += 1;
        refreshSeqRef.current += 1;
        currentIdRef.current = detail.id;
        setShipment(detail);
        setPlan(null);
        syncUrlShipment(detail.id);
        setStep(2);
        refreshShipmentsList({ silent: true });
        return true;
      } catch (err) {
        notify(`无法打开统一货行：${err?.message || '未知错误'}`, 'error');
        throw err;
      } finally {
        setBusyShipment(false);
      }
    },
    [notify, refreshShipmentsList],
  );

  const applyLineUpdate = useCallback((updated) => {
    if (!updated?.id) return;
    revRef.current += 1;
    setShipment((prev) => {
      if (!prev) return prev;
      if (updated.shipment_id != null && prev.id !== updated.shipment_id) return prev;
      return {
        ...prev,
        lines: (prev.lines || []).map((line) => (line.id === updated.id ? updated : line)),
      };
    });
  }, []);

  const refreshCurrentShipment = useCallback(async () => {
    const id = currentIdRef.current;
    if (!id) return null;
    return refreshShipmentById(id, { quiet: true });
  }, [refreshShipmentById]);

  const goRecommendFromLines = useCallback(async () => {
    const id = currentIdRef.current;
    if (!id) return;
    try {
      await refreshShipmentById(id, { quiet: true });
    } catch (err) {
      notify(`刷新批次汇总失败：${err?.message || '未知错误'}。仍将前往推荐步骤。`, 'error');
    }
    setStep(3);
  }, [notify, refreshShipmentById]);

  const handlePlanRecommended = useCallback(
    async (created) => {
      if (!created?.id) return;
      revRef.current += 1;
      setPlan(created);
      try {
        await refreshShipmentsList({ silent: true });
      } catch {
        /* ignore */
      }
    },
    [refreshShipmentsList],
  );

  const handlePlanUpdated = useCallback(
    async (updated) => {
      if (!updated?.id) return;
      revRef.current += 1;
      setPlan(updated);
      refreshShipmentsList({ silent: true });
    },
    [refreshShipmentsList],
  );

  const handlePlanPacked = useCallback(
    async (packed) => {
      if (!packed?.id) return;
      revRef.current += 1;
      setPlan(packed);
      setStep(4);
      try {
        await refreshShipmentsList({ silent: true });
      } catch {
        /* ignore */
      }
    },
    [refreshShipmentsList],
  );

  const handlePlanDeleted = useCallback(async () => {
    if (!shipment?.id) {
      revRef.current += 1;
      setPlan(null);
      setStep(2);
      return;
    }
    await refreshAfterDeletion(shipment.id);
    setPlan(null);
    setStep(2);
  }, [refreshAfterDeletion, shipment]);

  const handleContainerTypeUpdated = useCallback((updated) => {
    if (!updated?.id) return;
    setContainerTypes((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
  }, []);

  const canOpenStep = (target) => {
    if (target === 1) return true;
    if (!shipment) return false;
    if (target === 2) return true;
    if (target === 3) return Boolean((shipment.lines || []).length || plan);
    if (target === 4) return hasPackedResult(plan) || Boolean(plan && plan.status === 'packed');
    return false;
  };

  const handleStepClick = (target) => {
    if (target === step) return;
    if (!canOpenStep(target)) return;
    setStep(target);
  };

  const stepDisabledReason = (target) => {
    if (target === 2 && !shipment) return '请先选择批次或上传箱单';
    if (target === 3 && !shipment) return '请先选择批次';
    if (target === 3 && !(shipment?.lines || []).length && !plan) return '请先上传箱单并确认统一货行';
    if (target === 4 && !hasPackedResult(plan) && plan?.status !== 'packed') return '请先在第三步执行 3D 装柜';
    return '';
  };

  const shipmentOptions = useMemo(() => {
    const list = Array.isArray(shipments) ? [...shipments] : [];
    if (shipment && !list.some((item) => item.id === shipment.id)) {
      list.unshift({ id: shipment.id, name: shipment.name, status: shipment.status });
    }
    return list;
  }, [shipments, shipment]);

  const stepDone = (target) => {
    if (target === 1) return Boolean(shipment && (shipment.files || []).length);
    if (target === 2) return Boolean((shipment?.lines || []).length);
    if (target === 3) return Boolean(plan?.recommendation);
    if (target === 4) return hasPackedResult(plan);
    return false;
  };

  // ------------------------------ boot screens ------------------------------
  if (booting) {
    return (
      <div className="boot-screen">
        <div className="boot-card">
          <BrandMark size={58} />
          <div className="eyebrow-line">GLOBALVERTICAL · SMART PACKING</div>
          <h1>{PRODUCT_NAME}</h1>
          <p>{PRODUCT_SUBTITLE}</p>
          <Spinner size={22} label="正在加载系统设置、供应商、批次与箱型基础数据…" />
        </div>
      </div>
    );
  }

  if (bootError) {
    return (
      <div className="boot-screen">
        <div className="boot-card boot-error-card">
          <BrandMark size={58} />
          <div className="eyebrow-line">CONNECTION ERROR</div>
          <h1>暂时无法加载系统</h1>
          <p className="boot-error-text">{bootError}</p>
          <p className="boot-error-hint">
            请确认后端服务已启动（本地开发默认 http://127.0.0.1:8000，并通过 Vite 代理 /api），然后重试。
          </p>
          <button type="button" className="btn btn-primary btn-lg" onClick={() => initialLoad()}>
            <Icon name="refresh" size={17} />
            重新加载
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand-row">
            <a
              className="brand"
              href="/"
              onClick={(event) => {
                event.preventDefault();
                handleStepClick(1);
              }}
            >
              <BrandMark size={50} />
              <div className="brand-copy">
                <div className="eyebrow">GLOBALVERTICAL · SMART PACKING</div>
                <h1>{PRODUCT_NAME}</h1>
                <p className="brand-sub">{PRODUCT_SUBTITLE}</p>
              </div>
            </a>
            <nav className="quick-links" aria-label="快捷链接">
              <a className="quick-link" href="/api/templates/blank" title="下载空白箱单模板 /api/templates/blank（不含参考数据）">
                <Icon name="download" size={14} />
                <span>空白箱单模板</span>
              </a>
              <a className="quick-link" href="/api/templates/unified" title="下载我的统一箱单模板 /api/templates/unified">
                <Icon name="download" size={14} />
                <span>我的统一箱单模板</span>
              </a>
              <a className="quick-link" href="/docs" target="_blank" rel="noreferrer" title="接口文档 /docs">
                <Icon name="file" size={14} />
                <span>接口文档</span>
                <Icon name="external" size={12} />
              </a>
              <a className="quick-link" href="/readme" target="_blank" rel="noreferrer" title="README /readme">
                <Icon name="list" size={14} />
                <span>README</span>
                <Icon name="external" size={12} />
              </a>
            </nav>
          </div>

          <div className="batch-bar">
            <nav className="step-nav" aria-label="工作流程">
              {STEPS.map((item) => {
                const disabled = !canOpenStep(item.id) && item.id !== step;
                const active = item.id === step;
                const done = stepDone(item.id);
                return (
                  <button
                    key={item.id}
                    type="button"
                    className={`step-tab ${active ? 'active' : ''} ${done && !active ? 'done' : ''}`.trim()}
                    onClick={() => handleStepClick(item.id)}
                    disabled={disabled || active}
                    aria-current={active ? 'step' : undefined}
                    title={disabled ? stepDisabledReason(item.id) : `第 ${item.id} 步：${item.label}`}
                  >
                    <span className="step-num">{item.id}</span>
                    <span className="step-label">
                      <span className="step-label-full">{item.label}</span>
                      <span className="step-label-short">{item.short}</span>
                    </span>
                    {done && !active ? <Icon name="check" size={14} className="step-check" /> : null}
                  </button>
                );
              })}
            </nav>

            <div className="batch-picker">
              <div className="batch-picker-head">
                <span className="batch-picker-label">当前批次</span>
                {shipment ? (
                  <span className={`status-chip status-${shipment.status || 'open'}`}>
                    <span className="status-dot" />
                    {shipmentStatusLabel(shipment.status)}
                  </span>
                ) : (
                  <span className="status-chip status-none">未选择</span>
                )}
                {busyShipment ? <Spinner size={13} /> : null}
              </div>
              <div className="batch-select-wrap">
                <select
                  className="select batch-select"
                  value={shipment?.id ?? ''}
                  onChange={(event) => handleShipmentSelect(event.target.value)}
                  disabled={busyShipment}
                  aria-label="切换当前批次"
                >
                  <option value="">{shipmentOptions.length ? '— 选择批次 —' : '暂无批次（请先上传）'}</option>
                  {shipmentOptions.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name} · {shipmentStatusLabel(item.status)}
                    </option>
                  ))}
                </select>
                <Icon name="chevronDown" size={15} className="batch-select-arrow" />
              </div>
              {shipment ? (
                <div className="batch-picker-meta">
                  {shipment.line_count != null ? <span>{shipment.line_count} 行</span> : null}
                  {shipment.file_count != null ? <span>{shipment.file_count} 个文件</span> : null}
                  {shipment.supplier_count != null ? <span>{shipment.supplier_count} 家供应商</span> : null}
                  <span>批次 #{shipment.id}</span>
                  <button
                    type="button"
                    className="batch-delete-btn"
                    onClick={handleDeleteCurrentShipment}
                    disabled={busyShipment}
                    title="删除当前批次及其文件、货行和方案"
                  >
                    删除批次
                  </button>
                </div>
              ) : (
                <div className="batch-picker-meta">
                  <span>上传第一份箱单后会自动创建批次</span>
                </div>
              )}
            </div>
          </div>
        </div>
      </header>

      <main className="page-content">
        {step === 1 ? (
          <UploadStep
            key={`upload-${uploadEpoch}`}
            suppliers={suppliers}
            shipments={shipments}
            shipment={shipment}
            settings={settings}
            notify={notify}
            onSupplierCreated={handleSupplierCreated}
            onSuppliersChanged={handleSuppliersChanged}
            onUploadActivity={handleUploadActivity}
            refreshShipmentById={refreshShipmentById}
            refreshAfterDeletion={refreshAfterDeletion}
            openLines={openLines}
          />
        ) : null}

        {step === 2 ? (
          shipment ? (
            <LinesStep
              key={`lines-${shipment.id}`}
              shipment={shipment}
              suppliers={suppliers}
              notify={notify}
              onLinePatched={applyLineUpdate}
              refreshShipment={refreshCurrentShipment}
              refreshAfterDeletion={refreshAfterDeletion}
              goRecommend={goRecommendFromLines}
              goUpload={() => setStep(1)}
            />
          ) : (
            <NoBatchCard onGoUpload={() => setStep(1)} />
          )
        ) : null}

        {step === 3 ? (
          shipment ? (
            <RecommendStep
              key={`recommend-${shipment.id}`}
              shipment={shipment}
              settings={settings}
              containerTypes={containerTypes}
              plan={plan}
              notify={notify}
              onPlanRecommended={handlePlanRecommended}
              onPlanUpdated={handlePlanUpdated}
              onPlanPacked={handlePlanPacked}
              onContainerTypeUpdated={handleContainerTypeUpdated}
            />
          ) : (
            <NoBatchCard onGoUpload={() => setStep(1)} />
          )
        ) : null}

        {step === 4 ? (
          shipment ? (
            <ViewerStep
              key={`viewer-${shipment.id}-${plan?.id || 'none'}-${plan?.packed_at || plan?.updated_at || 'none'}`}
              shipment={shipment}
              plan={plan}
              suppliers={suppliers}
              notify={notify}
              goRecommend={() => setStep(3)}
              onPlanDeleted={handlePlanDeleted}
            />
          ) : (
            <NoBatchCard onGoUpload={() => setStep(1)} />
          )
        ) : null}
      </main>

      <footer className="app-footer">
        <div className="app-footer-inner">
          <span>GlobalVertical · {PRODUCT_NAME}</span>
          <span>全部业务数据由后端统一持久化，页面刷新后可按批次与最近方案恢复；本页面不使用 localStorage / sessionStorage。</span>
        </div>
      </footer>

      {busyShipment ? (
        <div className="busy-overlay" role="status" aria-live="polite">
          <div className="busy-overlay-card">
            <Spinner size={22} />
            <span>正在加载批次与方案数据…</span>
          </div>
        </div>
      ) : null}

      <div className="toast-viewport" aria-live="polite" aria-atomic="false">
        {toasts.map((toast) => {
          const icon = toast.type === 'success' ? 'check' : toast.type === 'error' ? 'alert' : 'info';
          return (
            <div key={toast.id} className={`toast toast-${toast.type}`} role={toast.type === 'error' ? 'alert' : 'status'}>
              <span className="toast-icon">
                <Icon name={icon} size={17} />
              </span>
              <span className="toast-message">{toast.message}</span>
              <button type="button" className="toast-close" onClick={() => dismissToast(toast.id)} aria-label="关闭通知">
                <Icon name="close" size={15} />
              </button>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function NoBatchCard({ onGoUpload }) {
  return (
    <div className="page-step">
      <div className="card card-pad">
        <div className="empty-state">
          <span className="empty-icon">
            <Icon name="box" size={28} />
          </span>
          <h3>还没有选择批次</h3>
          <div className="empty-copy">请先在第一步上传箱单，或从顶部“当前批次”下拉框选择一个已有批次。</div>
          <div className="empty-action">
            <button type="button" className="btn btn-primary" onClick={onGoUpload}>
              <Icon name="upload" size={16} />
              去上传箱单
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
