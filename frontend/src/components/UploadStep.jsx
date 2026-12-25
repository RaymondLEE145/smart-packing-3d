import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { apiDelete, apiForm, apiGet, apiPatch, apiPost } from '../api.js';
import {
  ALLOWED_UPLOAD_EXTENSIONS,
  FILE_STATUS_LABEL,
  FILE_TYPE_LABEL,
  MAX_FILES_PER_UPLOAD,
  MAX_UPLOAD_MB,
  STAGE_LABEL,
  UPLOAD_ACCEPT,
  fmtDateTime,
  fmtPct,
  fmtSize,
  shipmentStatusLabel,
} from '../constants.js';
import { Icon } from './Icons.jsx';
import MappingPanel from './MappingPanel.jsx';
import { EmptyState, Spinner, StepHeading } from './ui.jsx';

function extOf(filename) {
  const name = String(filename || '');
  const idx = name.lastIndexOf('.');
  return idx >= 0 ? name.slice(idx + 1).toLowerCase() : '';
}

function taskBadgeClass(status) {
  if (status === 'done') return 'badge-ok';
  if (status === 'failed') return 'badge-danger';
  if (status === 'parsing' || status === 'normalizing' || status === 'retrying') return 'badge-info';
  return 'badge-neutral';
}

function statusBadgeClass(status) {
  if (status === 'done') return 'badge-ok';
  if (status === 'failed') return 'badge-danger';
  if (status === 'parsing' || status === 'normalizing') return 'badge-info';
  return 'badge-neutral';
}

/**
 * 单个解析任务：SSE 接收 progress 事件；连接异常时回退到轮询 GET /api/tasks/{id}。
 */
function TaskRow({ row, onUpdate, onFinished, onGoLines, goBusyId }) {
  const [fallback, setFallback] = useState(false);
  const updateRef = useRef(onUpdate);
  const finishedRef = useRef(onFinished);
  updateRef.current = onUpdate;
  finishedRef.current = onFinished;

  useEffect(() => {
    if (!row.taskId) return undefined;
    if (row.status === 'done' || row.status === 'failed') return undefined;

    let stopped = false;
    let es = null;
    let pollTimer = null;
    let pollStarted = false;
    let pollInFlight = false;
    let pollFailures = 0;

    const closeStream = () => {
      if (es) {
        try {
          es.close();
        } catch {
          /* ignore */
        }
        es = null;
      }
    };
    const stopAll = () => {
      closeStream();
      if (pollTimer) {
        window.clearInterval(pollTimer);
        pollTimer = null;
      }
    };

    const applyTask = (task) => {
      if (stopped || !task || typeof task !== 'object') return;
      updateRef.current?.(row.key, task);
      if (task.status === 'done' || task.status === 'failed') {
        stopped = true;
        stopAll();
        finishedRef.current?.(row, task);
      }
    };

    const pollOnce = async () => {
      if (stopped || pollInFlight) return;
      pollInFlight = true;
      try {
        const task = await apiGet(`/api/tasks/${encodeURIComponent(row.taskId)}`);
        pollFailures = 0;
        applyTask(task);
      } catch (err) {
        pollFailures += 1;
        if (err?.status === 404) {
          applyTask({
            status: 'failed',
            stage: 'failed',
            progress: 0,
            message: '任务不存在或已过期',
            error: err.message || '任务不存在',
          });
        } else if (pollFailures >= 6 && !stopped) {
          updateRef.current?.(row.key, {
            message: '后端暂时无法访问，正在继续重试轮询…',
          });
        }
      } finally {
        pollInFlight = false;
      }
    };

    const startPolling = () => {
      if (stopped || pollStarted) return;
      pollStarted = true;
      setFallback(true);
      closeStream();
      pollOnce();
      pollTimer = window.setInterval(pollOnce, 1500);
    };

    try {
      const url = `/api/tasks/${encodeURIComponent(row.taskId)}/events`;
      es = new EventSource(url);
      es.addEventListener('progress', (event) => {
        try {
          applyTask(JSON.parse(event.data));
        } catch {
          /* 单条事件解析失败不终止流 */
        }
      });
      // 既包括网络断开，也包括服务端发送的 event: error；统一降级为轮询。
      es.onerror = () => {
        if (!stopped) startPolling();
      };
    } catch {
      startPolling();
    }

    return () => {
      stopped = true;
      stopAll();
    };
    // 仅按任务 ID 建立一次流；row 通过 ref 读取最新值。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [row.taskId]);

  const status = row.status || 'pending';
  const terminal = status === 'done' || status === 'failed';
  const progress = Math.max(0, Math.min(100, Number(row.progress) || 0));
  const result = row.result || {};
  const confidence = result.confidence ?? row.confidence ?? null;
  const templateReused = Boolean(result.template_reused);
  const busy = String(goBusyId || '') === String(row.shipmentId || '');

  return (
    <div className={`task-row task-${status}`}>
      <div className="task-top">
        <div className="task-file">
          <span className="task-file-icon">
            <Icon name="file" size={15} />
          </span>
          <strong title={row.filename}>{row.filename || '未命名文件'}</strong>
        </div>
        <div className="task-badges">
          {templateReused ? <span className="badge badge-info">复用供应商映射</span> : null}
          {fallback && !terminal ? <span className="badge badge-neutral">轮询兜底</span> : null}
          <span className={`badge ${taskBadgeClass(status)}`}>{STAGE_LABEL[status] || status}</span>
        </div>
      </div>
      {!terminal ? (
        <div className="progress-track" aria-hidden="true">
          <div className={`progress-fill stage-${status}`} style={{ width: `${progress}%` }} />
        </div>
      ) : null}
      <div className="task-meta">
        <span className="task-message">{row.message || STAGE_LABEL[status] || ''}</span>
        {!terminal ? <span className="task-percent">{Math.round(progress)}%</span> : null}
      </div>
      {status === 'done' ? (
        <div className="task-result">
          <span>
            置信度 <strong>{confidence != null ? fmtPct(confidence, 1) : '—'}</strong>
          </span>
          <span>识别 {result.lines_parsed ?? '—'} 行</span>
          <span>新建 {result.lines_created ?? '—'} 行</span>
          <span>合并 {result.lines_merged ?? '—'} 行</span>
          <button
            type="button"
            className="btn btn-primary btn-sm task-go"
            onClick={() => onGoLines?.(row.shipmentId)}
            disabled={busy}
          >
            {busy ? <Spinner size={13} /> : null}
            查看统一货行
            <Icon name="arrowRight" size={14} />
          </button>
        </div>
      ) : null}
      {status === 'failed' ? (
        <div className="task-error" role="alert">
          <Icon name="alert" size={15} />
          <span>{row.error || row.message || '解析失败，请检查文件内容或稍后重试。'}</span>
        </div>
      ) : null}
    </div>
  );
}

export default function UploadStep({
  suppliers,
  shipments,
  shipment,
  onSupplierCreated,
  onSuppliersChanged,
  onUploadActivity,
  refreshShipmentById,
  refreshAfterDeletion,
  openLines,
  notify,
}) {
  const firstSupplierId = suppliers[0]?.id != null ? String(suppliers[0].id) : '';
  const initialShipmentId = shipment?.id ? String(shipment.id) : '';
  const [selectedSupplierId, setSelectedSupplierId] = useState(firstSupplierId);
  const [mappingSupplierId, setMappingSupplierId] = useState(firstSupplierId);
  const [showNewSupplier, setShowNewSupplier] = useState(false);
  const [newSupplierName, setNewSupplierName] = useState('');
  const [supplierError, setSupplierError] = useState('');
  const [creatingSupplier, setCreatingSupplier] = useState(false);
  const [showEditSupplier, setShowEditSupplier] = useState(false);
  const [editSupplier, setEditSupplier] = useState({ name: '', code: '', contact: '', color: '#122A44', notes: '' });
  const [savingSupplier, setSavingSupplier] = useState(false);
  const [deletingSupplier, setDeletingSupplier] = useState(false);
  const [busyFileId, setBusyFileId] = useState(null);

  const [batchMode, setBatchMode] = useState(initialShipmentId ? 'existing' : 'new');
  const [existingShipmentId, setExistingShipmentId] = useState(initialShipmentId);
  const [newShipmentName, setNewShipmentName] = useState('');

  const [files, setFiles] = useState([]);
  const [dragActive, setDragActive] = useState(false);
  const [formError, setFormError] = useState('');
  const [uploading, setUploading] = useState(false);
  const [notice, setNotice] = useState('');
  const [duplicates, setDuplicates] = useState([]);
  const [taskRows, setTaskRows] = useState([]);
  const [lastUploadShipmentId, setLastUploadShipmentId] = useState(null);
  const [mappingVersion, setMappingVersion] = useState(0);
  const [goBusyId, setGoBusyId] = useState(null);

  const fileInputRef = useRef(null);
  const taskRowsRef = useRef(taskRows);
  taskRowsRef.current = taskRows;

  // 当前批次在页面其他区域发生变化时，上传表单的批次选择同步到该批次。
  useEffect(() => {
    if (shipment?.id) {
      setBatchMode('existing');
      setExistingShipmentId(String(shipment.id));
    }
  }, [shipment?.id]);

  // 若已有批次列表更新而选中的批次已不存在，修正为当前批次或最新批次。
  useEffect(() => {
    if (batchMode !== 'existing') return;
    if (!shipments.length) return;
    if (shipments.some((item) => String(item.id) === String(existingShipmentId))) return;
    setExistingShipmentId(shipment?.id ? String(shipment.id) : String(shipments[0].id));
  }, [batchMode, existingShipmentId, shipment?.id, shipments]);

  // 供应商新增/改名/删除后，保证“上传供应商”“映射供应商”仍然有效。
  useEffect(() => {
    if (!suppliers.length) {
      if (selectedSupplierId) setSelectedSupplierId('');
      if (mappingSupplierId) setMappingSupplierId('');
      return;
    }
    if (!suppliers.some((s) => String(s.id) === String(selectedSupplierId))) {
      setSelectedSupplierId(String(suppliers[0].id));
    }
    if (!suppliers.some((s) => String(s.id) === String(mappingSupplierId))) {
      setMappingSupplierId(String(suppliers[0].id));
    }
  }, [suppliers, selectedSupplierId, mappingSupplierId]);

  const activeTaskCount = useMemo(
    () => taskRows.filter((row) => row.status !== 'done' && row.status !== 'failed').length,
    [taskRows],
  );
  const doneTaskCount = useMemo(() => taskRows.filter((row) => row.status === 'done').length, [taskRows]);
  const failedTaskCount = useMemo(() => taskRows.filter((row) => row.status === 'failed').length, [taskRows]);

  const addFiles = (incomingList) => {
    const incoming = Array.from(incomingList || []);
    if (!incoming.length) return;
    setFormError('');
    const errors = [];
    const next = [...files];
    let skippedDuplicate = 0;
    let tooMany = 0;
    incoming.forEach((file) => {
      const ext = extOf(file.name);
      if (!ALLOWED_UPLOAD_EXTENSIONS.includes(ext)) {
        errors.push(`“${file.name}”类型不支持`);
        return;
      }
      if (file.size === 0) {
        errors.push(`“${file.name}”是空文件`);
        return;
      }
      if (file.size > MAX_UPLOAD_MB * 1024 * 1024) {
        errors.push(`“${file.name}”超过 ${MAX_UPLOAD_MB}MB 上限`);
        return;
      }
      const dup = next.some(
        (item) => item.name === file.name && item.size === file.size && item.lastModified === file.lastModified,
      );
      if (dup) {
        skippedDuplicate += 1;
        return;
      }
      if (next.length >= MAX_FILES_PER_UPLOAD) {
        tooMany += 1;
        return;
      }
      next.push(file);
    });
    setFiles(next);
    const messages = [...errors];
    if (skippedDuplicate) messages.push(`${skippedDuplicate} 个重复选择的文件已忽略`);
    if (tooMany) messages.push(`最多 ${MAX_FILES_PER_UPLOAD} 个文件，另有 ${tooMany} 个未加入`);
    if (messages.length) setFormError(messages.join('；'));
  };

  const handleFileInput = (event) => {
    addFiles(event.target.files);
    event.target.value = '';
  };

  const removeFile = (index) => {
    setFiles((prev) => prev.filter((_, idx) => idx !== index));
  };

  const handleDrop = (event) => {
    event.preventDefault();
    event.stopPropagation();
    setDragActive(false);
    if (uploading) return;
    addFiles(event.dataTransfer?.files);
  };

  const handleCreateSupplier = async () => {
    setSupplierError('');
    const name = newSupplierName.trim();
    if (!name) {
      setSupplierError('请输入供应商名称。');
      return;
    }
    setCreatingSupplier(true);
    try {
      const created = await apiPost('/api/suppliers', { name });
      await onSupplierCreated?.(created);
      setSelectedSupplierId(String(created.id));
      setMappingSupplierId(String(created.id));
      setNewSupplierName('');
      setShowNewSupplier(false);
      notify?.(`供应商“${created.name}”已创建并选中。`, 'success');
    } catch (err) {
      setSupplierError(err?.message || '新建供应商失败');
    } finally {
      setCreatingSupplier(false);
    }
  };

  const handleSupplierSelect = (value) => {
    setSelectedSupplierId(value);
    if (value) setMappingSupplierId(value);
  };

  const selectedSupplier = useMemo(
    () => suppliers.find((s) => String(s.id) === String(selectedSupplierId)) || null,
    [suppliers, selectedSupplierId],
  );

  const openSupplierEdit = () => {
    if (!selectedSupplier) return;
    setSupplierError('');
    setEditSupplier({
      name: selectedSupplier.name || '',
      code: selectedSupplier.code || '',
      contact: selectedSupplier.contact || '',
      color: selectedSupplier.color || '#122A44',
      notes: selectedSupplier.notes || '',
    });
    setShowEditSupplier(true);
    setShowNewSupplier(false);
  };

  const handleSaveSupplier = async () => {
    if (!selectedSupplier) return;
    setSupplierError('');
    const name = String(editSupplier.name || '').trim();
    if (!name) {
      setSupplierError('供应商名称不能为空。');
      return;
    }
    setSavingSupplier(true);
    try {
      await apiPatch(`/api/suppliers/${selectedSupplier.id}`, {
        name,
        code: editSupplier.code.trim() || null,
        contact: editSupplier.contact.trim() || null,
        color: editSupplier.color || null,
        notes: editSupplier.notes.trim() || null,
      });
      await onSuppliersChanged?.();
      setShowEditSupplier(false);
      notify?.(`供应商“${name}”资料已保存。`, 'success');
    } catch (err) {
      setSupplierError(err?.message || '保存供应商失败');
    } finally {
      setSavingSupplier(false);
    }
  };

  const handleDeleteSupplier = async () => {
    if (!selectedSupplier) return;
    const ok = window.confirm(
      `确定删除供应商“${selectedSupplier.name}”吗？\n\n` +
        '它名下的上传文件、识别/合并货行、字段别名模板，以及依赖这些货物的旧方案都会被删除；同一批次里其他供应商的数据和文件会保留。此操作不可恢复。',
    );
    if (!ok) return;
    setSupplierError('');
    setDeletingSupplier(true);
    try {
      const result = await apiDelete(`/api/suppliers/${selectedSupplier.id}`);
      await onSuppliersChanged?.();
      setShowEditSupplier(false);
      notify?.(result?.message || '供应商及其名下数据已删除。', 'success');
    } catch (err) {
      setSupplierError(err?.message || '删除供应商失败');
    } finally {
      setDeletingSupplier(false);
    }
  };

  const handleDeleteUploadFile = async (file) => {
    if (!file?.id) return;
    const ok = window.confirm(
      `确定删除文件“${file.original_filename}”吗？\n\n` +
        '该文件识别出的货行或合并进该文件的货行会被移除，当前批次的旧方案也会全部删除（避免 3D/Excel 继续引用已删货物），需要重新推荐。文件原文件也会从服务器磁盘删除。',
    );
    if (!ok) return;
    setBusyFileId(file.id);
    setFormError('');
    try {
      const result = await apiDelete(`/api/files/${file.id}`);
      notify?.(result?.message || '文件已删除。', 'success');
      if (result?.deleted?.shipment_deleted) {
        await refreshAfterDeletion?.(null);
      } else {
        await refreshAfterDeletion?.(shipment?.id);
      }
      setMappingVersion((v) => v + 1);
    } catch (err) {
      setFormError(err?.message || '删除文件失败');
    } finally {
      setBusyFileId(null);
    }
  };

  const handleTaskUpdate = useCallback((key, task) => {
    setTaskRows((prev) =>
      prev.map((row) => {
        if (row.key !== key) return row;
        return {
          ...row,
          ...task,
          key: row.key,
          taskId: row.taskId,
          uploadFileId: row.uploadFileId,
          filename: row.filename,
          shipmentId: row.shipmentId,
          supplierId: row.supplierId,
        };
      }),
    );
  }, []);

  const handleTaskFinished = useCallback(
    (row, task) => {
      if (task?.status === 'done') setMappingVersion((v) => v + 1);
      if (row?.shipmentId) refreshShipmentById?.(row.shipmentId, { quiet: true });
      if (row?.supplierId && String(row.supplierId) === String(mappingSupplierId)) {
        // 映射列表通过 mappingVersion 自动刷新
      }
      if (task?.status === 'failed') {
        notify?.(`文件“${row.filename}”解析失败：${task.error || task.message || '未知错误'}`, 'error');
      }
    },
    [mappingSupplierId, notify, refreshShipmentById],
  );

  const handleUpload = async () => {
    setFormError('');
    setNotice('');
    if (!selectedSupplierId) {
      setFormError('请先选择或新建一个供应商。');
      return;
    }
    if (!files.length) {
      setFormError('请至少选择一个箱单文件（Excel / PDF / 图片）。');
      return;
    }
    if (batchMode === 'existing' && !existingShipmentId) {
      setFormError('请选择一个要加入的已有批次，或切换为“新建批次”。');
      return;
    }
    setUploading(true);
    setDuplicates([]);
    try {
      const formData = new FormData();
      files.forEach((file) => formData.append('files', file, file.name));
      formData.append('supplier_id', selectedSupplierId);
      if (batchMode === 'existing') formData.append('shipment_id', existingShipmentId);
      else if (newShipmentName.trim()) formData.append('shipment_name', newShipmentName.trim());

      const data = await apiForm('/api/files/upload', formData);
      const failureMap = new Map((data.task_failures || []).map((item) => [item.task_id, item.error]));
      const newRows = (data.files || [])
        .filter((item) => !item.duplicate && item.task_id)
        .map((item) => {
          const failedByDispatch = failureMap.has(item.task_id);
          return {
            key: `${item.task_id}:${item.upload_file_id ?? ''}`,
            taskId: item.task_id,
            uploadFileId: item.upload_file_id,
            filename: item.filename,
            shipmentId: data.shipment_id,
            supplierId: data.supplier_id,
            status: failedByDispatch ? 'failed' : 'pending',
            stage: failedByDispatch ? 'failed' : 'pending',
            progress: 0,
            message: failedByDispatch
              ? `异步队列派发失败：${failureMap.get(item.task_id) || ''}`
              : '已提交，等待后端解析…',
            error: failedByDispatch ? `异步队列派发失败：${failureMap.get(item.task_id) || ''}` : '',
          };
        });

      if (newRows.length) setTaskRows((prev) => [...newRows, ...prev]);
      setDuplicates(Array.isArray(data.duplicates) ? data.duplicates : []);
      setLastUploadShipmentId(data.shipment_id);
      setBatchMode('existing');
      setExistingShipmentId(String(data.shipment_id));
      setFiles([]);
      setNewShipmentName('');
      if (newRows.length) {
        setNotice(
          `已接收 ${newRows.length} 个文件，正在后台识别解析。系统会按内容哈希自动去重，并在下方实时显示每个文件的进度。`,
        );
      } else {
        setNotice('文件内容哈希重复，已跳过解析；当前批次中已存在相同内容。');
      }

      await onUploadActivity?.(data);
      setMappingVersion((v) => v + 1);
    } catch (err) {
      setFormError(err?.message || '上传失败，请稍后重试。');
    } finally {
      setUploading(false);
    }
  };

  const handleGoLines = async (shipmentId) => {
    const target = shipmentId || lastUploadShipmentId || shipment?.id;
    if (!target || goBusyId) return;
    setGoBusyId(target);
    try {
      await openLines?.(target);
    } catch (err) {
      notify?.(err?.message || '无法打开统一货行', 'error');
    } finally {
      setGoBusyId(null);
    }
  };

  const clearFinishedTasks = () => {
    setTaskRows((prev) => prev.filter((row) => row.status !== 'done' && row.status !== 'failed'));
  };

  const batchFiles = shipment?.files || [];
  const suppliersById = useMemo(() => {
    const map = {};
    (suppliers || []).forEach((item) => {
      map[item.id] = item;
    });
    return map;
  }, [suppliers]);

  const canSubmit = Boolean(selectedSupplierId && files.length && !uploading && (batchMode === 'new' || existingShipmentId));
  const allDone = taskRows.length > 0 && activeTaskCount === 0;
  const latestUploadDone = allDone && doneTaskCount > 0;
  const currentTaskShipmentId = lastUploadShipmentId || shipment?.id;

  return (
    <div className="page-step upload-step">
      <StepHeading
        eyebrow="STEP 01 · UPLOAD"
        title="上传供应商箱单"
        description="支持 Excel、PDF 扫描件与图片 OCR 混合上传。选择供应商与批次后，后端会异步解析、标准化为统一货行，并实时推送每个文件的进度。"
      />

      <div className="upload-layout">
        <div className="upload-main">
          <section className="card card-pad upload-form-card">
            <div className="card-section-head">
              <span className="section-index">01</span>
              <div>
                <h3 className="panel-title">选择供应商与批次</h3>
                <p className="panel-desc">同一供应商的箱单会叠加汇总；不同供应商的数据严格隔离，不会合并。</p>
              </div>
            </div>

            {formError ? (
              <div className="alert alert-error" role="alert">
                <Icon name="alert" size={17} />
                <div className="alert-body">
                  <span>{formError}</span>
                </div>
              </div>
            ) : null}

            <div className="form-row supplier-row">
              <div className="field field-grow">
                <label htmlFor="upload-supplier">供应商</label>
                <div className="input-with-action">
                  <select
                    id="upload-supplier"
                    className="select"
                    value={selectedSupplierId}
                    onChange={(event) => handleSupplierSelect(event.target.value)}
                    disabled={uploading}
                  >
                    {!suppliers.length ? <option value="">暂无供应商，请先新建</option> : null}
                    {suppliers.map((supplier) => (
                      <option key={supplier.id} value={supplier.id}>
                        {supplier.name}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => {
                      setShowNewSupplier((v) => !v);
                      setShowEditSupplier(false);
                      setSupplierError('');
                    }}
                    disabled={uploading}
                  >
                    <Icon name="plus" size={15} />
                    {showNewSupplier ? '收起' : '新建供应商'}
                  </button>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => (showEditSupplier ? setShowEditSupplier(false) : openSupplierEdit())}
                    disabled={!selectedSupplier || uploading || deletingSupplier}
                  >
                    <Icon name="edit" size={14} />
                    {showEditSupplier ? '收起编辑' : '编辑 / 删除'}
                  </button>
                </div>
                {!suppliers.length ? (
                  <div className="field-hint">
                    还没有供应商。点击“新建供应商”，输入名称后即可上传第一份箱单。系统会自动分配供应商颜色。
                  </div>
                ) : (
                  <div className="field-hint">当前选择：{suppliers.find((s) => String(s.id) === String(selectedSupplierId))?.name || '未选择'}</div>
                )}
              </div>
              {showNewSupplier ? (
                <div className="new-supplier-box">
                  <label htmlFor="new-supplier-name">新建供应商</label>
                  <div className="inline-input-group">
                    <input
                      id="new-supplier-name"
                      className="input"
                      value={newSupplierName}
                      maxLength={160}
                      placeholder="请输入你实际使用的供应商名称"
                      onChange={(event) => setNewSupplierName(event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key === 'Enter' && !creatingSupplier) handleCreateSupplier();
                      }}
                      disabled={creatingSupplier || uploading}
                    />
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      onClick={handleCreateSupplier}
                      disabled={creatingSupplier || uploading}
                    >
                      {creatingSupplier ? <Spinner size={14} /> : <Icon name="check" size={15} />}
                      {creatingSupplier ? '保存中' : '保存并选中'}
                    </button>
                  </div>
                  {supplierError ? (
                    <div className="field-error" role="alert">
                      {supplierError}
                    </div>
                  ) : (
                    <div className="field-hint">新建后会自动选中，并用该供应商保存字段别名映射。</div>
                  )}
                </div>
              ) : null}
              {showEditSupplier && selectedSupplier ? (
                <div className="supplier-edit-box">
                  <div className="supplier-edit-head">
                    <strong>编辑供应商 · {selectedSupplier.name}</strong>
                    <span className="field-hint">修改会同步到该供应商的货行显示和后续推荐</span>
                  </div>
                  <div className="supplier-edit-grid">
                    <div className="field">
                      <label htmlFor="edit-supplier-name">供应商名称 *</label>
                      <input
                        id="edit-supplier-name"
                        className="input"
                        value={editSupplier.name}
                        maxLength={160}
                        onChange={(event) => setEditSupplier((prev) => ({ ...prev, name: event.target.value }))}
                        disabled={savingSupplier || deletingSupplier}
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="edit-supplier-code">供应商编码 / 简称</label>
                      <input
                        id="edit-supplier-code"
                        className="input"
                        value={editSupplier.code}
                        maxLength={64}
                        onChange={(event) => setEditSupplier((prev) => ({ ...prev, code: event.target.value }))}
                        disabled={savingSupplier || deletingSupplier}
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="edit-supplier-contact">联系人 / 联系方式</label>
                      <input
                        id="edit-supplier-contact"
                        className="input"
                        value={editSupplier.contact}
                        maxLength={200}
                        onChange={(event) => setEditSupplier((prev) => ({ ...prev, contact: event.target.value }))}
                        disabled={savingSupplier || deletingSupplier}
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="edit-supplier-color">识别颜色</label>
                      <div className="supplier-color-row">
                        <input
                          id="edit-supplier-color"
                          type="color"
                          className="color-input"
                          value={editSupplier.color || '#122A44'}
                          onChange={(event) => setEditSupplier((prev) => ({ ...prev, color: event.target.value }))}
                          disabled={savingSupplier || deletingSupplier}
                        />
                        <span className="field-hint">3D 箱体与表格供应商标签使用此颜色</span>
                      </div>
                    </div>
                    <div className="field supplier-edit-notes">
                      <label htmlFor="edit-supplier-notes">备注</label>
                      <textarea
                        id="edit-supplier-notes"
                        className="input textarea"
                        rows={2}
                        value={editSupplier.notes}
                        onChange={(event) => setEditSupplier((prev) => ({ ...prev, notes: event.target.value }))}
                        disabled={savingSupplier || deletingSupplier}
                      />
                    </div>
                  </div>
                  <div className="supplier-edit-actions">
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      onClick={handleSaveSupplier}
                      disabled={savingSupplier || deletingSupplier}
                    >
                      {savingSupplier ? <Spinner size={13} /> : <Icon name="check" size={14} />}
                      {savingSupplier ? '保存中' : '保存修改'}
                    </button>
                    <button
                      type="button"
                      className="btn btn-danger btn-sm"
                      onClick={handleDeleteSupplier}
                      disabled={savingSupplier || deletingSupplier || uploading}
                    >
                      {deletingSupplier ? <Spinner size={13} /> : null}
                      {deletingSupplier ? '删除中' : '删除供应商及其数据'}
                    </button>
                    <span className="field-hint">删除供应商会一并删除它的模板、文件、货行和旧方案；其他供应商数据保留。</span>
                  </div>
                  {supplierError ? (
                    <div className="field-error" role="alert">
                      {supplierError}
                    </div>
                  ) : null}
                </div>
              ) : null}
            </div>

            <div className="form-row batch-row">
              <div className="field field-grow">
                <label>批次</label>
                <div className="segmented" role="radiogroup" aria-label="批次方式">
                  <button
                    type="button"
                    role="radio"
                    aria-checked={batchMode === 'existing'}
                    className={batchMode === 'existing' ? 'active' : ''}
                    onClick={() => setBatchMode('existing')}
                    disabled={!shipments.length || uploading}
                  >
                    加入已有批次
                  </button>
                  <button
                    type="button"
                    role="radio"
                    aria-checked={batchMode === 'new'}
                    className={batchMode === 'new' ? 'active' : ''}
                    onClick={() => setBatchMode('new')}
                    disabled={uploading}
                  >
                    新建批次
                  </button>
                </div>
              </div>
              {batchMode === 'existing' ? (
                <div className="field field-grow">
                  <label htmlFor="upload-existing-batch">选择已有批次</label>
                  <select
                    id="upload-existing-batch"
                    className="select"
                    value={existingShipmentId}
                    onChange={(event) => setExistingShipmentId(event.target.value)}
                    disabled={uploading || !shipments.length}
                  >
                    {!shipments.length ? <option value="">暂无已有批次</option> : null}
                    {shipments.map((item) => (
                      <option key={item.id} value={item.id}>
                        {item.name} · {shipmentStatusLabel(item.status)}
                      </option>
                    ))}
                  </select>
                  <div className="field-hint">新文件识别出的货行会叠加到该批次，并按供应商隔离。</div>
                </div>
              ) : (
                <div className="field field-grow">
                  <label htmlFor="upload-new-batch">新批次名称（可选）</label>
                  <input
                    id="upload-new-batch"
                    className="input"
                    value={newShipmentName}
                    maxLength={200}
                    placeholder="请输入批次名称；留空将自动命名"
                    onChange={(event) => setNewShipmentName(event.target.value)}
                    disabled={uploading}
                  />
                  <div className="field-hint">同一批次可以继续上传其他供应商的箱单，最终统一汇总与装柜。</div>
                </div>
              )}
            </div>

            <div className="card-divider" />

            <div className="card-section-head">
              <span className="section-index">02</span>
              <div>
                <h3 className="panel-title">添加箱单文件</h3>
                <p className="panel-desc">
                  支持 Excel（.xlsx / .xls / .xlsm）、PDF、图片（.png / .jpg / .jpeg / .bmp / .tif / .tiff / .webp）；单文件 ≤{MAX_UPLOAD_MB}MB，单次最多 {MAX_FILES_PER_UPLOAD} 个。
                </p>
              </div>
            </div>

            <div
              className={`dropzone ${dragActive ? 'is-drag' : ''} ${files.length ? 'has-files' : ''}`.trim()}
              role="button"
              tabIndex={0}
              aria-label="拖拽或点击选择箱单文件"
              onClick={() => {
                if (!uploading) fileInputRef.current?.click();
              }}
              onKeyDown={(event) => {
                if ((event.key === 'Enter' || event.key === ' ') && !uploading) {
                  event.preventDefault();
                  fileInputRef.current?.click();
                }
              }}
              onDragEnter={(event) => {
                event.preventDefault();
                if (!uploading) setDragActive(true);
              }}
              onDragOver={(event) => {
                event.preventDefault();
                if (!uploading) setDragActive(true);
              }}
              onDragLeave={(event) => {
                event.preventDefault();
                if (!event.currentTarget.contains(event.relatedTarget)) setDragActive(false);
              }}
              onDrop={handleDrop}
            >
              <input
                ref={fileInputRef}
                type="file"
                multiple
                accept={UPLOAD_ACCEPT}
                className="visually-hidden"
                tabIndex={-1}
                onChange={handleFileInput}
                disabled={uploading}
              />
              <span className="dropzone-icon">
                <Icon name={dragActive ? 'download' : 'upload'} size={26} />
              </span>
              <div className="dropzone-copy">
                <strong>{dragActive ? '松开鼠标，添加这些文件' : files.length ? '继续添加文件' : '拖拽文件到这里，或点击选择文件'}</strong>
                <span>
                  {files.length
                    ? `已选择 ${files.length} / ${MAX_FILES_PER_UPLOAD} 个文件，可继续添加或直接上传。`
                    : `可一次选择多个文件混合上传 · 每个文件不超过 ${MAX_UPLOAD_MB}MB`}
                </span>
              </div>
              <span className="btn btn-secondary btn-sm dropzone-button">
                <Icon name="plus" size={14} />
                选择文件
              </span>
            </div>

            {files.length ? (
              <div className="file-picked-list">
                <div className="file-picked-head">
                  <span>已选文件</span>
                  <span className="muted">
                    {files.length} / {MAX_FILES_PER_UPLOAD} 个
                  </span>
                </div>
                {files.map((file, index) => (
                  <div className="file-picked-row" key={`${file.name}-${file.size}-${file.lastModified}-${index}`}>
                    <span className="file-type-pill">{extOf(file.name).toUpperCase()}</span>
                    <span className="file-picked-name" title={file.name}>
                      {file.name}
                    </span>
                    <span className="file-picked-size">{fmtSize(file.size)}</span>
                    <button
                      type="button"
                      className="icon-btn"
                      onClick={(event) => {
                        event.stopPropagation();
                        removeFile(index);
                      }}
                      aria-label={`移除 ${file.name}`}
                      disabled={uploading}
                    >
                      <Icon name="close" size={15} />
                    </button>
                  </div>
                ))}
              </div>
            ) : null}

            <div className="upload-submit-row">
              <button type="button" className="btn btn-primary btn-lg" onClick={handleUpload} disabled={!canSubmit}>
                {uploading ? <Spinner size={16} /> : <Icon name="upload" size={18} />}
                {uploading ? '正在上传，请稍候…' : `上传并开始识别${files.length ? `（${files.length} 个文件）` : ''}`}
              </button>
              <span className="upload-submit-hint">
                上传后由后端异步解析；同一批次内相同供应商、相同内容哈希的文件会自动跳过。
              </span>
            </div>
          </section>

          <section className="card card-pad task-card">
            <div className="panel-head">
              <div>
                <div className="eyebrow-line">LIVE PROGRESS</div>
                <h3 className="panel-title">识别进度</h3>
                <p className="panel-desc">
                  每个文件一个任务：SSE 实时推送 pending → parsing → normalizing → done / failed；连接异常时自动回退为轮询。
                </p>
              </div>
              <div className="panel-head-actions">
                {taskRows.length ? (
                  <span className="task-summary">
                    <span className="badge badge-ok">完成 {doneTaskCount}</span>
                    {activeTaskCount ? <span className="badge badge-info">进行中 {activeTaskCount}</span> : null}
                    {failedTaskCount ? <span className="badge badge-danger">失败 {failedTaskCount}</span> : null}
                  </span>
                ) : null}
                {doneTaskCount + failedTaskCount > 0 ? (
                  <button type="button" className="btn btn-ghost btn-sm" onClick={clearFinishedTasks}>
                    清除已结束记录
                  </button>
                ) : null}
              </div>
            </div>

            {notice ? (
              <div className="alert alert-info" role="status">
                <Icon name="info" size={17} />
                <div className="alert-body">
                  <span>{notice}</span>
                </div>
              </div>
            ) : null}

            {duplicates.length ? (
              <div className="alert alert-warning" role="status">
                <Icon name="alert" size={17} />
                <div className="alert-body">
                  <strong>内容哈希重复已跳过（{duplicates.length} 个）</strong>
                  <ul className="plain-list">
                    {duplicates.map((dup, idx) => (
                      <li key={`${dup.filename}-${idx}`}>
                        {dup.filename}
                        {dup.existing_filename && dup.existing_filename !== dup.filename
                          ? `（与已存在的“${dup.existing_filename}”内容一致）`
                          : '（与批次内已有文件内容一致）'}
                      </li>
                    ))}
                  </ul>
                  <span>{duplicates[0]?.message || '相同供应商 + 同一批次内，内容哈希一致的文件不会重复解析。'}</span>
                </div>
              </div>
            ) : null}

            {latestUploadDone || allDone ? (
              <div className="alert alert-success finish-banner">
                <Icon name="check" size={18} />
                <div className="alert-body">
                  <strong>识别完成</strong>
                  <span>
                    {failedTaskCount
                      ? `${doneTaskCount} 个文件解析成功，${failedTaskCount} 个失败。可先处理失败文件，或直接查看统一货行。`
                      : '文件已解析并写入统一货行，可以查看并核对汇总结果。'}
                  </span>
                </div>
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => handleGoLines(currentTaskShipmentId)}
                  disabled={Boolean(goBusyId) || !currentTaskShipmentId}
                >
                  {goBusyId ? <Spinner size={15} /> : null}
                  查看统一货行
                  <Icon name="arrowRight" size={16} />
                </button>
              </div>
            ) : null}

            {taskRows.length ? (
              <div className="task-list">
                {taskRows.map((row) => (
                  <TaskRow
                    key={row.key}
                    row={row}
                    onUpdate={handleTaskUpdate}
                    onFinished={handleTaskFinished}
                    onGoLines={handleGoLines}
                    goBusyId={goBusyId}
                  />
                ))}
              </div>
            ) : (
              <div className="task-empty">
                <Icon name="clock" size={18} />
                <span>还没有解析任务。选择文件并点击“上传并开始识别”后，这里会显示每个文件的实时进度、置信度和错误信息。</span>
              </div>
            )}
          </section>

          <section className="card card-pad files-card">
            <div className="panel-head">
              <div>
                <div className="eyebrow-line">BATCH FILES</div>
                <h3 className="panel-title">当前批次已上传文件</h3>
                <p className="panel-desc">
                  {shipment
                    ? `批次“${shipment.name}”共 ${batchFiles.length} 个文件${shipment.file_count != null ? `（后端统计 ${shipment.file_count} 个）` : ''}。`
                    : '尚未选择批次。上传成功后，这里会显示该批次的全部文件与解析结果。'}
                </p>
              </div>
              <div className="panel-head-actions">
                {shipment ? (
                  <span className="badge badge-info">
                    {shipment.name} · {shipmentStatusLabel(shipment.status)}
                  </span>
                ) : null}
              </div>
            </div>

            {batchFiles.length ? (
              <div className="table-scroll">
                <table className="data-table files-table">
                  <thead>
                    <tr>
                      <th>文件名</th>
                      <th>供应商</th>
                      <th>类型</th>
                      <th>大小</th>
                      <th>状态</th>
                      <th>置信度</th>
                      <th>解析引擎 / OCR</th>
                      <th>失败原因</th>
                      <th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {batchFiles.map((file) => {
                      const meta = file.parse_meta || {};
                      const supplierName =
                        file.supplier_name ||
                        shipment?.suppliers?.find((s) => s.supplier_id === file.supplier_id)?.supplier_name ||
                        suppliersById[file.supplier_id]?.name ||
                        `供应商 ${file.supplier_id}`;
                      return (
                        <tr key={file.id}>
                          <td>
                            <div className="file-cell">
                              <span className="file-type-pill">{String(file.extension || '').replace('.', '').toUpperCase() || 'FILE'}</span>
                              <div>
                                <strong className="file-name">{file.original_filename}</strong>
                                <div className="sub">{fmtDateTime(file.created_at)}</div>
                              </div>
                            </div>
                          </td>
                          <td>{supplierName}</td>
                          <td>{FILE_TYPE_LABEL[file.file_type] || file.file_type || '—'}</td>
                          <td className="num-cell">{fmtSize(file.size_bytes)}</td>
                          <td>
                            <span className={`badge ${statusBadgeClass(file.parse_status)}`}>
                              {FILE_STATUS_LABEL[file.parse_status] || file.parse_status || '未知'}
                            </span>
                            {file.duplicate ? <span className="badge badge-neutral">重复已跳过</span> : null}
                          </td>
                          <td className="num-cell">{file.confidence != null ? fmtPct(file.confidence, 1) : '—'}</td>
                          <td>
                            <div className="engine-cell">
                              <span className="badge badge-neutral">{meta.engine || '—'}</span>
                              {meta.ocr_used ? <span className="badge badge-warn">OCR</span> : null}
                              {meta.template_reused ? <span className="badge badge-info">复用映射</span> : null}
                            </div>
                          </td>
                          <td className={file.error ? 'text-danger cell-message' : 'muted cell-message'}>
                            {file.error || '—'}
                          </td>
                          <td>
                            <button
                              type="button"
                              className="btn btn-danger btn-xs"
                              onClick={() => handleDeleteUploadFile(file)}
                              disabled={busyFileId === file.id || activeTaskCount > 0}
                              title={activeTaskCount > 0 ? '有解析任务进行中，完成后再删除文件' : '删除该上传文件及其识别/合并货行和旧方案'}
                            >
                              {busyFileId === file.id ? <Spinner size={12} /> : null}
                              {busyFileId === file.id ? '删除中' : '删除'}
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            ) : (
              <EmptyState icon="file" title={shipment ? '该批次还没有已上传文件' : '上传后，文件会出现在这里'}>
                {shipment
                  ? '在上方选择供应商和文件并开始识别，文件列表会随任务完成自动刷新。'
                  : '先完成一次上传，系统会自动创建或加入批次，并在此展示文件名、解析状态、置信度和 OCR 标记。'}
              </EmptyState>
            )}
          </section>
        </div>

        <aside className="upload-aside">
          <div className="isolation-callout">
            <span className="isolation-icon">
              <Icon name="shield" size={20} />
            </span>
            <div>
              <strong>同一供应商可传多份格式不同的箱单，系统会识别并叠加汇总；不同供应商严格隔离。</strong>
              <p>同供应商的品名/货号+箱号一致且规格一致的行会合并叠加；不同供应商即使品名相同也不会合并。</p>
            </div>
          </div>

          <section className="card card-pad guide-card">
            <div className="eyebrow-line">BEFORE YOU UPLOAD</div>
            <h3 className="panel-title">上传前，请确认</h3>
            <ul className="guide-list">
              <li>
                <span className="guide-bullet">1</span>
                <div>
                  <strong>文件格式与大小</strong>
                  <p>
                    支持 Excel、PDF 扫描件、图片（PNG/JPG/BMP/TIFF/WebP）混合选择；单文件 ≤{MAX_UPLOAD_MB}MB，单次最多{' '}
                    {MAX_FILES_PER_UPLOAD} 个。
                  </p>
                </div>
              </li>
              <li>
                <span className="guide-bullet">2</span>
                <div>
                  <strong>多份箱单叠加汇总</strong>
                  <p>同一供应商可以持续上传格式不同、列名不同的箱单；系统会识别后并入同一批次的统一货行。</p>
                </div>
              </li>
              <li>
                <span className="guide-bullet">3</span>
                <div>
                  <strong>内容哈希去重</strong>
                  <p>同一供应商、同一批次中，内容完全相同的重复文件会直接跳过，不重复解析。</p>
                </div>
              </li>
              <li>
                <span className="guide-bullet">4</span>
                <div>
                  <strong>自动学习字段别名</strong>
                  <p>识别成功后会保存该供应商的表头别名映射，下次优先复用；可在页面下方手工补充或修改。</p>
                </div>
              </li>
              <li>
                <span className="guide-bullet">5</span>
                <div>
                  <strong>先核对，再装柜</strong>
                  <p>低置信度字段会标灰，箱数需要确认，体积/重量冲突必须显式选择；这些都会在“统一货行”里处理。</p>
                </div>
              </li>
            </ul>
            <div className="guide-links">
              <a className="btn btn-copper btn-sm" href="/api/templates/blank">
                <Icon name="download" size={15} />
                下载空白箱单模板
              </a>
              <a className="btn btn-secondary btn-sm" href="/api/templates/unified">
                <Icon name="download" size={15} />
                下载我的统一箱单模板
              </a>
            </div>
            <p className="guide-note">空白模板只有表头与填写说明，不含任何参考数据；可按你的供应商实际列名直接上传原始箱单，系统会学习字段别名。</p>
          </section>

          <section className="card card-pad pipeline-card">
            <div className="eyebrow-line">PIPELINE</div>
            <h3 className="panel-title">识别之后会发生什么</h3>
            <ol className="mini-pipeline">
              <li>
                <span>解析</span>
                <p>按文件类型选择 openpyxl / xlrd / PyMuPDF / OCR 引擎，自动换算单位。</p>
              </li>
              <li>
                <span>标准化</span>
                <p>映射到统一字段：品名、货号、箱数、尺寸、毛重、行总体积/重量等。</p>
              </li>
              <li>
                <span>校验</span>
                <p>标注值与推算值不一致时显式报冲突；推断箱数标记“待确认”。</p>
              </li>
              <li>
                <span>叠加</span>
                <p>同供应商合并、跨文件叠加；不同供应商严格隔离，生成统一箱单汇总。</p>
              </li>
            </ol>
          </section>
        </aside>
      </div>

      <MappingPanel
        suppliers={suppliers}
        supplierId={mappingSupplierId}
        onSupplierChange={setMappingSupplierId}
        reloadKey={mappingVersion}
        notify={notify}
      />
    </div>
  );
}
