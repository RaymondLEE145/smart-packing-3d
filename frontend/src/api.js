// 同源 fetch 封装：错误统一提取 FastAPI 的 detail（字符串或校验错误数组）。

export class ApiError extends Error {
  constructor(message, status = 0, data = null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.data = data;
  }
}

function describeDetail(detail) {
  if (detail === null || detail === undefined) return '';
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (item === null || item === undefined) return '';
        if (typeof item === 'string') return item;
        const loc = Array.isArray(item.loc) ? item.loc.filter((x) => x !== 'body').join('.') : '';
        const msg = item.msg || item.message || JSON.stringify(item);
        return loc ? `${loc}：${msg}` : msg;
      })
      .filter(Boolean)
      .join('；');
  }
  if (typeof detail === 'object') {
    return detail.message || detail.msg || detail.detail || JSON.stringify(detail);
  }
  return String(detail);
}

export function extractErrorMessage(payload, status = 0, fallback = '请求失败') {
  let text = '';
  if (typeof payload === 'string') {
    // 后端通常返回 JSON；若拿到 HTML/纯文本，只保留可读片段。
    const trimmed = payload.trim();
    if (trimmed && trimmed.length <= 300 && !trimmed.startsWith('<')) text = trimmed;
  } else if (payload && typeof payload === 'object') {
    text = describeDetail(payload.detail ?? payload.message ?? payload.error);
  }
  if (text) return text;
  if (status) return `${fallback}（HTTP ${status}）`;
  return fallback;
}

/**
 * 通用 JSON API 请求。
 * @param {string} path 同源路径，如 /api/shipments
 * @param {{method?: string, body?: any, signal?: AbortSignal, headers?: Record<string,string>}} options
 */
export async function api(path, { method = 'GET', body, signal, headers: extraHeaders } = {}) {
  const headers = { Accept: 'application/json', ...(extraHeaders || {}) };
  let payload;
  if (body instanceof FormData) {
    payload = body;
  } else if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
    payload = JSON.stringify(body);
  }

  let res;
  try {
    res = await fetch(path, { method, headers, body: payload, signal });
  } catch (err) {
    if (err?.name === 'AbortError') throw err;
    throw new ApiError('无法连接后端服务，请确认服务已启动，或本地 Vite 代理 /api 已正确指向 http://127.0.0.1:8000。', 0, null);
  }

  const text = await res.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }

  if (!res.ok) {
    throw new ApiError(extractErrorMessage(data, res.status, res.statusText || '请求失败'), res.status, data);
  }
  return data;
}

export const apiGet = (path, options = {}) => api(path, { ...options, method: 'GET' });
export const apiPost = (path, body, options = {}) => api(path, { ...options, method: 'POST', body });
export const apiPatch = (path, body, options = {}) => api(path, { ...options, method: 'PATCH', body });
export const apiDelete = (path, options = {}) => api(path, { ...options, method: 'DELETE' });
export const apiForm = (path, formData, options = {}) => api(path, { ...options, method: 'POST', body: formData });

function parseDownloadFilename(disposition, fallbackName) {
  if (!disposition) return fallbackName;
  const star = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(disposition);
  if (star && star[1]) {
    try {
      return decodeURIComponent(star[1].trim().replace(/^"|"$/g, ''));
    } catch {
      /* ignore */
    }
  }
  const plain = /filename\s*=\s*"?([^";]+)"?/i.exec(disposition);
  if (plain && plain[1]) {
    try {
      return decodeURIComponent(plain[1].trim());
    } catch {
      return plain[1].trim();
    }
  }
  return fallbackName;
}

/** 下载文件并返回 { blob, filename }，用于在下载失败时也能显示后端的中文错误 */
export async function fetchDownload(url, fallbackName = 'download') {
  let res;
  try {
    res = await fetch(url, { method: 'GET', headers: { Accept: '*/*' } });
  } catch {
    throw new ApiError('无法连接后端服务，下载失败。', 0, null);
  }
  if (!res.ok) {
    const text = await res.text();
    let data = text;
    try {
      data = JSON.parse(text);
    } catch {
      /* keep text */
    }
    throw new ApiError(extractErrorMessage(data, res.status, '下载失败'), res.status, data);
  }
  const blob = await res.blob();
  const filename = parseDownloadFilename(res.headers.get('Content-Disposition') || '', fallbackName);
  return { blob, filename };
}

export function saveBlob(blob, filename) {
  const objectUrl = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = objectUrl;
  a.download = filename || 'download';
  a.style.display = 'none';
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 2000);
}

/** 以下载链接下载；失败时抛出 ApiError，由调用方显示中文提示 */
export async function downloadAndSave(url, fallbackName = 'download') {
  const { blob, filename } = await fetchDownload(url, fallbackName);
  saveBlob(blob, filename);
  return filename;
}

/** 直接使用临时 <a> 下载（同源 GET，不经过 fetch） */
export function directDownload(url) {
  const a = document.createElement('a');
  a.href = url;
  a.style.display = 'none';
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
}
