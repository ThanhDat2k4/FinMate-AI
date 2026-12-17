import { apiUrl, readSession } from './auth.js';

const messages = {
  UNAUTHORIZED: 'Phiên đăng nhập đã hết hạn. Hãy đăng nhập lại.',
  QUOTA_EXCEEDED: 'Hôm nay bạn đã dùng hết lượt nhập AI.',
  OFFLINE: 'Thiết bị đang mất kết nối.',
  NETWORK: 'Không nhận được phản hồi. Hãy kiểm tra kết nối rồi thử lại.',
};

export class ApiError extends Error {
  constructor(code, message, status = 0) {
    super(messages[code] || message || 'FinMate chưa thể xử lý yêu cầu. Hãy thử lại.');
    this.code = code;
    this.status = status;
  }
}

export function makeApi(owner, expired) {
  return async (path, { method = 'GET', query, body, key, signal, csv = false } = {}) => {
    if (!navigator.onLine) throw new ApiError('OFFLINE');
    const session = await readSession().catch(() => null);
    signal?.throwIfAborted();
    if (!session || session.sub !== owner) {
      expired();
      throw new ApiError('UNAUTHORIZED', null, 401);
    }
    const url = new URL(apiUrl + path, location.origin);
    for (const [name, value] of Object.entries(query || {})) {
      if (value !== '' && value != null) url.searchParams.set(name, value);
    }
    let response;
    try {
      response = await fetch(url, {
        method, signal, cache: 'no-store',
        headers: {
          Authorization: 'Bearer ' + session.jwt,
          ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
          ...(key ? { 'Idempotency-Key': key } : {}),
        },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch (error) {
      if (signal?.aborted) throw error;
      // Fetch có thể thất bại sau khi máy chủ đã nhận yêu cầu.
      throw new ApiError('NETWORK');
    }
    if (response.ok && csv) return response.blob();
    const data = await response.json().catch(() => null);
    if (response.ok) {
      if (data == null) throw new ApiError('NETWORK');
      return data;
    }
    if (response.status === 401) expired();
    const defaults = { 400: 'VALIDATION_ERROR', 401: 'UNAUTHORIZED', 404: 'NOT_FOUND', 409: 'CONFLICT', 429: 'QUOTA_EXCEEDED' };
    throw new ApiError(defaults[response.status] || data?.error?.code || 'INTERNAL',
      data?.error?.message, response.ok ? 0 : response.status);
  };
}

export const expensePath = (sk) => '/expenses/' + encodeURIComponent(sk);
export const jobPath = (id) => '/jobs/' + encodeURIComponent(id);
