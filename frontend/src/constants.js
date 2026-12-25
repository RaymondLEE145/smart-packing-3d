// 共享常量、字典与纯函数工具。所有键名与后端 schemas / serializers 保持一致。

export const PRODUCT_NAME = '多供应商箱单智能识别与3D装柜规划系统';
export const PRODUCT_SUBTITLE = 'GlobalVertical 箱单智能识别 · 统一箱单 · 3D装柜';

export const ROLLING_ORDER = ['20GP', '40GP', '40HQ'];

/** 供应商字段别名映射可选标准字段（严格对应后端 parsing.DEFAULT_ALIASES 的 key） */
export const FIELD_META = [
  { key: 'product_name', label: '产品名称', placeholder: '如：Product Name, 品名, Description of Goods' },
  { key: 'item_no', label: '货号/型号', placeholder: '如：Item No, Model, SKU, 货号' },
  { key: 'pcs_per_carton', label: '每箱件数', placeholder: '如：PCS/CTN, 每箱数量, Qty per Carton' },
  { key: 'carton_count', label: '箱数', placeholder: '如：CTNS, Cartons, 总箱数' },
  { key: 'total_pcs', label: '总件数', placeholder: '如：Total Pcs, Total Qty, 总数量' },
  { key: 'dimensions', label: '单箱尺寸（长×宽×高）', placeholder: '如：Carton Size, Meas., 外箱尺寸' },
  { key: 'length_cm', label: '单箱长（cm）', placeholder: '如：Length, L, 箱长' },
  { key: 'width_cm', label: '单箱宽（cm）', placeholder: '如：Width, W, 箱宽' },
  { key: 'height_cm', label: '单箱高（cm）', placeholder: '如：Height, H, 箱高' },
  { key: 'gross_weight_kg', label: '单箱毛重（kg）', placeholder: '如：G.W., Gross Weight, 毛重' },
  { key: 'line_volume_cbm', label: '行总体积（CBM）', placeholder: '如：Total CBM, Volume, 总体积' },
  { key: 'line_weight_kg', label: '行总重量（kg）', placeholder: '如：Total G.W., Total Weight, 总毛重' },
  { key: 'stackable', label: '是否可堆叠', placeholder: '如：Stackable, 可堆码' },
  { key: 'allow_rotate_90', label: '是否允许水平旋转90°', placeholder: '如：Rotatable, 可旋转, 可横放' },
  { key: 'allow_invert', label: '是否可倒置', placeholder: '如：Invertible, 可倒置, 可翻转' },
  { key: 'unload_port', label: '卸货港', placeholder: '如：POD, Destination, 目的港' },
  { key: 'carton_no', label: '箱号', placeholder: '如：Carton No, CTN No, 箱号范围' },
];
export const FIELD_LABEL = Object.fromEntries(FIELD_META.map((f) => [f.key, f.label]));
FIELD_LABEL.dimensions_short = '尺寸';

export const FIELD_KEYS = FIELD_META.map((f) => f.key);

/** 展示 21 列统一货行时，低置信度字段的分组映射 */
export const LOW_FIELD_GROUPS = {
  supplier: [],
  product_name: ['product_name'],
  item_no: ['item_no'],
  carton_no: ['carton_no'],
  pcs_per_carton: ['pcs_per_carton', 'total_pcs'],
  carton_count: ['carton_count'],
  dimensions: ['length_cm', 'width_cm', 'height_cm', 'dimensions'],
  gross_weight_kg: ['gross_weight_kg'],
  volume: ['line_volume_cbm', 'declared_volume_cbm', 'volume_basis'],
  weight: ['line_weight_kg', 'declared_weight_kg', 'weight_basis'],
};

export const STAGE_LABEL = {
  pending: '排队中',
  parsing: '解析中',
  retrying: '重试中',
  normalizing: '标准化中',
  done: '已完成',
  failed: '失败',
};

export const FILE_TYPE_LABEL = {
  excel: 'Excel',
  pdf: 'PDF',
  image: '图片',
};

export const FILE_STATUS_LABEL = {
  pending: '排队中',
  parsing: '解析中',
  normalizing: '标准化中',
  done: '已完成',
  failed: '失败',
};

export const SHIPMENT_STATUS_LABEL = {
  open: '收集中',
  ready: '已识别',
  planned: '已推荐方案',
  packed: '已装柜',
};

export const UNPACKED_CATEGORY_META = {
  lcl: { label: '转 LCL', short: 'LCL', tone: 'amber', hint: '低于 LCL 阈值，建议剩余货物走 LCL（不计入已装柜）' },
  unpacked: { label: '未装入', short: '未装入', tone: 'amber', hint: '未装入且不属于 LCL / 尺寸超限的货物' },
  unpackable: { label: '无法装入（超限）', short: '无法装入', tone: 'red', hint: '单箱尺寸/重量超过所有箱型，已明确列出，不会静默丢弃' },
  blocked: { label: '待处理货行（未进入装柜）', short: '待处理', tone: 'neutral', hint: '存在未确认箱数、未解决冲突或尺寸缺失' },
};
export const UNPACKED_CATEGORY_ORDER = ['lcl', 'unpacked', 'unpackable', 'blocked'];

export const TRACE_ACTION_LABEL = {
  start: '开始',
  locks: '锁定箱型',
  lock_try: '试装锁定柜',
  lock_done: '锁定柜装入',
  lock_fail: '锁定柜跳过',
  lock_skip: '锁定柜未使用',
  lcl_check: 'LCL 阈值检查',
  try: '尝试箱型',
  select: '选定箱型',
  reject: '门限拒绝',
  partial: '部分装入',
  single: '单柜候选',
  partial_choose: '部分柜选择',
  stop: '停止滚动',
  lcl: '转 LCL',
  unplaced: '未装入',
  weight_branch: '重货分支',
  max_containers: '最大柜数',
};

export const PACK_LOG_LABEL = {
  initial_solve: '初始求解',
  lcl_threshold_stop: 'LCL 阈值停止',
  auto_append_and_resolve: '自动追加并重算',
  auto_append_stalled: '追加停滞',
};

export const HEALTH_META = {
  green: { label: '健康', tone: 'green' },
  yellow: { label: '需关注', tone: 'yellow' },
  red: { label: '异常', tone: 'red' },
  none: { label: '无整柜', tone: 'neutral' },
};

export const SUPPLIER_FALLBACK_COLORS = [
  '#A46B2A',
  '#122A44',
  '#2E6F5E',
  '#7A4E8C',
  '#B24C3D',
  '#3D6FA3',
  '#8A7A3B',
  '#5B6C8F',
];

export const MAX_UPLOAD_MB = 25;
export const MAX_FILES_PER_UPLOAD = 20;
export const ALLOWED_UPLOAD_EXTENSIONS = ['xlsx', 'xls', 'xlsm', 'pdf', 'png', 'jpg', 'jpeg', 'bmp', 'tif', 'tiff', 'webp'];
export const UPLOAD_ACCEPT = '.xlsx,.xls,.xlsm,.pdf,.png,.jpg,.jpeg,.bmp,.tif,.tiff,.webp';

// ---------------------------------------------------------------------------
// 颜色工具
// ---------------------------------------------------------------------------
export function normalizeHex(hex, fallback = '#A46B2A') {
  if (typeof hex !== 'string') return fallback;
  let h = hex.trim();
  if (/^#[0-9a-fA-F]{3}$/.test(h)) {
    h = `#${h[1]}${h[1]}${h[2]}${h[2]}${h[3]}${h[3]}`;
  }
  return /^#[0-9a-fA-F]{6}$/.test(h) ? h.toUpperCase() : fallback;
}

export function hexToRgb(hex) {
  const h = normalizeHex(hex).slice(1);
  return {
    r: parseInt(h.slice(0, 2), 16),
    g: parseInt(h.slice(2, 4), 16),
    b: parseInt(h.slice(4, 6), 16),
  };
}

export function mixHex(hex, target = '#FFFFFF', amount = 0.5) {
  const a = hexToRgb(hex);
  const b = hexToRgb(target);
  const t = Math.max(0, Math.min(1, amount));
  const toHex = (v) => Math.round(v).toString(16).padStart(2, '0');
  return `#${toHex(a.r + (b.r - a.r) * t)}${toHex(a.g + (b.g - a.g) * t)}${toHex(a.b + (b.b - a.b) * t)}`.toUpperCase();
}

export function hexToRgba(hex, alpha = 1) {
  const { r, g, b } = hexToRgb(hex);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

export function relativeLuminance(hex) {
  const { r, g, b } = hexToRgb(hex);
  const f = (v) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
}

export function hashString(str) {
  let h = 0;
  const s = String(str ?? '');
  for (let i = 0; i < s.length; i += 1) {
    h = (h * 31 + s.charCodeAt(i)) | 0;
  }
  return Math.abs(h);
}

/** 供应商短名：用于 3D 顶面纹理和紧凑徽标 */
export function supplierShortName(name) {
  const s = String(name ?? '').replace(/[\s·•\-_/]+/g, ' ').trim();
  if (!s) return 'SUP';
  if (/[\u3400-\u9fff]/.test(s)) return s.replace(/\s+/g, '').slice(0, 4);
  const words = s.split(' ').filter(Boolean);
  if (words.length > 1) return words.map((w) => w[0]).join('').slice(0, 4).toUpperCase();
  return s.slice(0, 5).toUpperCase();
}

/** 由供应商列表（全局 + 批次）构建 id/name → 颜色 的查找表 */
export function makeColorLookup(suppliers = [], shipmentSuppliers = []) {
  const byId = {};
  const byName = {};
  const all = [...(suppliers || []), ...(shipmentSuppliers || [])];
  all.forEach((s, index) => {
    const color = normalizeHex(s?.color, SUPPLIER_FALLBACK_COLORS[index % SUPPLIER_FALLBACK_COLORS.length]);
    if (s?.id != null) byId[s.id] = color;
    if (s?.name) byName[s.name] = color;
  });
  return { byId, byName };
}

export function lookupColor(lookup, id, name) {
  if (lookup) {
    if (id != null && lookup.byId[id]) return lookup.byId[id];
    if (name && lookup.byName[name]) return lookup.byName[name];
  }
  const seed = id != null && Number.isFinite(Number(id)) ? Number(id) : hashString(name || 'supplier');
  return SUPPLIER_FALLBACK_COLORS[seed % SUPPLIER_FALLBACK_COLORS.length];
}

// ---------------------------------------------------------------------------
// 数字 / 日期格式化
// ---------------------------------------------------------------------------
export function toNumber(value) {
  if (value === null || value === undefined || value === '') return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

export function fmtNum(value, digits = 2, empty = '—') {
  const n = toNumber(value);
  if (n === null) return empty;
  return n.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function fmtCompact(value, digits = 2, empty = '—') {
  const n = toNumber(value);
  if (n === null) return empty;
  return n.toLocaleString('zh-CN', { maximumFractionDigits: digits });
}

export function fmtInt(value, empty = '—') {
  const n = toNumber(value);
  if (n === null) return empty;
  return Math.round(n).toLocaleString('zh-CN');
}

export function fmtPct(ratio, digits = 1, empty = '—') {
  const n = toNumber(ratio);
  if (n === null) return empty;
  return `${(n * 100).toFixed(digits)}%`;
}

export function fmtMoney(amount, currency = 'USD', empty = '未填价格') {
  const n = toNumber(amount);
  if (n === null) return empty;
  const cur = (currency || '').trim();
  const formatted = n.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return cur ? `${cur} ${formatted}` : formatted;
}

export function fmtSize(bytes) {
  const n = toNumber(bytes);
  if (n === null) return '—';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(2)} MB`;
}

export function fmtDateTime(iso) {
  if (!iso) return '—';
  let text = String(iso).trim();
  // 后端 SQLite 取出的 UTC 时间常不带时区后缀；补上 Z，避免被浏览器误当成本地时间。
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(text) && !/(Z|[+-]\d{2}:?\d{2})$/i.test(text)) text += 'Z';
  const d = new Date(text);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

export function fmtCentimeter(value) {
  const n = toNumber(value);
  if (n === null) return '—';
  return Number.isInteger(n) ? String(n) : n.toFixed(1).replace(/\.0$/, '');
}

/** 将数字输入框的字符串转成数字或 null（不抛错，由调用方校验） */
export function parseOptionalNumber(raw) {
  if (raw === null || raw === undefined) return null;
  const s = String(raw).trim();
  if (s === '') return null;
  const n = Number(s);
  return Number.isFinite(n) ? n : NaN;
}

export function splitList(text) {
  return String(text ?? '')
    .split(/[,，、;；\n\r→>]+/)
    .map((x) => x.trim())
    .filter(Boolean)
    .filter((x, i, arr) => arr.indexOf(x) === i);
}

// ---------------------------------------------------------------------------
// 业务辅助
// ---------------------------------------------------------------------------
export function getBlockingReasons(line) {
  if (Array.isArray(line?.blocking_reasons)) return line.blocking_reasons;
  return [];
}

export function isHardBlockedLine(line) {
  return getBlockingReasons(line).some((r) => ['dimension_missing', 'volume_conflict', 'weight_conflict'].includes(r.code));
}

export function isLineLow(line, group) {
  const keys = LOW_FIELD_GROUPS[group] || [];
  const low = line?.low_confidence_fields || [];
  return keys.some((k) => low.includes(k));
}

export function lowFieldsText(line) {
  const keys = line?.low_confidence_fields || [];
  return keys.map((k) => FIELD_LABEL[k] || k).join('、');
}

/** 来源文件 + 原始行号/位置（source_refs 可包含 sheet / page / table / row_no） */
export function sourceInfo(line) {
  const refs = Array.isArray(line?.source_refs) ? line.source_refs : [];
  const files = [];
  const positions = [];
  refs.forEach((ref) => {
    if (ref?.file_name && !files.includes(ref.file_name)) files.push(ref.file_name);
    const parts = [];
    if (ref?.sheet) parts.push(`${ref.sheet}`);
    if (ref?.page) parts.push(`第${ref.page}页`);
    if (ref?.table) parts.push(`表${ref.table}`);
    if (ref?.row_no !== undefined && ref?.row_no !== null && ref?.row_no !== '') parts.push(`第${ref.row_no}行`);
    if (parts.length) {
      const pos = parts.join(' ');
      if (!positions.includes(pos)) positions.push(pos);
    }
  });
  if (!files.length) {
    const fallbackFiles = line?.source_files?.length ? line.source_files : [line?.source_file].filter(Boolean);
    files.push(...fallbackFiles);
  }
  if (!positions.length && line?.source_row_no) positions.push(`第${line.source_row_no}行`);
  return {
    file: files.length ? files.join('、') : '—',
    position: positions.length ? positions.join('；') : '—',
  };
}

export function healthFromContainers(containers) {
  if (!Array.isArray(containers) || containers.length === 0) return 'none';
  if (containers.some((c) => c.health === 'red')) return 'red';
  if (containers.some((c) => c.health === 'yellow')) return 'yellow';
  return 'green';
}

export function strategyHealth(strategy) {
  return healthFromContainers(strategy?.containers);
}

export function strategyContainerLabel(strategy) {
  if (!strategy) return '—';
  const seq = Array.isArray(strategy.sequence) && strategy.sequence.length ? strategy.sequence : strategy.containers || [];
  if (!seq.length) return '0 个整柜';
  const counts = {};
  seq.forEach((c) => {
    const code = c.code || c.container_code || '柜';
    counts[code] = (counts[code] || 0) + 1;
  });
  const order = [...ROLLING_ORDER, ...Object.keys(counts).filter((c) => !ROLLING_ORDER.includes(c))];
  return order
    .filter((c) => counts[c])
    .map((c) => `${counts[c]}×${c}`)
    .join(' + ');
}

export function planContainerLabel(plan) {
  if (!plan) return '';
  if (plan.packed_label) return plan.packed_label;
  const counts = plan.summary_stats?.container_type_counts || {};
  if (Object.keys(counts).length) {
    const order = [...ROLLING_ORDER, ...Object.keys(counts).filter((c) => !ROLLING_ORDER.includes(c))];
    return order
      .filter((c) => counts[c])
      .map((c) => `${counts[c]}×${c}`)
      .join(' + ');
  }
  return strategyContainerLabel(plan.recommendation?.strategies?.[plan.selected_strategy]);
}

export function shipmentStatusLabel(status) {
  return SHIPMENT_STATUS_LABEL[status] || status || '未知状态';
}

export function selectLabel(select) {
  if (!select?.name) return '';
  return select.name.replace(/\s+/g, ' ').slice(0, 60);
}

/** 统一把 API 的时间字符串转成 input[type=datetime-local] 可用格式 */
export function toLocalInput(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function uniqueBy(arr, keyFn) {
  const seen = new Set();
  return (arr || []).filter((item) => {
    const key = keyFn(item);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}
