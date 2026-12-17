import { useCallback, useEffect, useRef, useState } from 'react';
import { CloudDownload, Trash2 } from 'lucide-react';
import { claimEntry, newEntry, pending, removeEntry, storeEntry } from './services/outbox.js';
import { Notice, money } from './ui.jsx';

const routes = { text: '/expenses/text', expense: '/expenses', income: '/income' };
const dedupeWindow = 7 * 86400000;

export function useQueue(owner, api, online, onJob, saved) {
  const [entries, setEntries] = useState([]);
  const [error, setError] = useState('');
  const [working, setWorking] = useState(false);
  const active = useRef(null);
  const syncing = useRef(false);
  const purging = useRef(false);

  const reload = useCallback(async () => {
    const rows = await pending(owner);
    if (active.current && !active.current.signal.aborted) setEntries(rows);
    return rows;
  }, [owner]);

  useEffect(() => {
    const controller = new AbortController();
    active.current = controller;
    reload().catch(() => setError('Không thể mở bản nháp trên thiết bị.'));
    return () => controller.abort();
  }, [reload]);

  const send = useCallback(async (entry, openJob) => {
    if (!navigator.onLine) throw new Error('Kết nối mạng để gửi bản nháp.');
    const signal = active.current.signal;
    const acquired = await claimEntry(entry, entry.state);
    if (!acquired) return false;
    try {
      const result = await api(routes[entry.kind], { method: 'POST', body: entry.data, key: entry.id, signal });
      signal.throwIfAborted();
      if (entry.kind === 'text') onJob(result.jobId, 'text', false, openJob);
    } catch (issue) {
      const unknown = signal.aborted || issue.code === 'NETWORK' || issue.status >= 500
        || (entry.kind === 'text' && (issue.status === 409 || !issue.code));
      const state = unknown ? 'uncertain' : issue.code === 'OFFLINE' || issue.status === 401 ? 'pending' : 'paused';
      if (!purging.current) await storeEntry({ ...entry, state, message: issue.message || '' });
      throw issue;
    }
    await removeEntry(entry.id);
    if (entry.kind !== 'text') saved('Đã lưu giao dịch.', entry.data.spentDate.slice(0, 7));
    return true;
  }, [api, onJob, saved]);

  const run = useCallback(async (callback) => {
    if (syncing.current) return false;
    setWorking(true);
    setError('');
    syncing.current = true;
    try {
      return await callback();
    } finally {
      syncing.current = false;
      if (!active.current.signal.aborted) {
        setWorking(false);
        await reload().catch(() => setError('Không thể đọc hàng đợi trên thiết bị.'));
      }
    }
  }, [reload]);

  const sync = useCallback(async () => {
    if (!navigator.onLine) return;
    try {
      await run(async () => {
        for (const entry of await pending(owner)) {
          if (active.current.signal.aborted || entry.kind !== 'text' || entry.state !== 'pending') break;
          if (!(await send(entry, false))) break;
        }
      });
    } catch (issue) {
      if (!active.current.signal.aborted) setError(issue.message);
    }
  }, [owner, run, send]);

  useEffect(() => {
    if (online) sync();
  }, [online, sync]);

  async function submit(kind, data) {
    const entry = newEntry(owner, kind, data);
    if (navigator.onLine && syncing.current) throw new Error('Đang gửi bản nháp trước. Hãy thử lại sau ít giây.');
    try {
      await storeEntry(entry);
    } catch {
      throw new Error('Không lưu được bản nháp trên thiết bị. Hãy kiểm tra quyền lưu trữ của trình duyệt.');
    }
    if (!navigator.onLine) {
      await reload();
      if (kind !== 'text') saved('Đã giữ bản nháp trên thiết bị. Khi có mạng, chọn Gửi bản nháp.', undefined, false);
      return true;
    }
    try {
      await run(() => send(entry, true));
    } catch (issue) {
      if ([400, 404, 429].includes(issue.status)) {
        await removeEntry(entry.id);
        await reload();
        throw issue;
      }
      if (kind === 'text') {
        setError(issue.message);
        return true;
      }
      saved('Đã giữ bản nháp. Hãy kiểm tra hàng đợi và lịch sử trước khi gửi tiếp.', undefined, false);
    }
    return false;
  }

  async function retry(entry) {
    try {
      await run(() => send(entry, true));
      await sync();
    } catch (issue) {
      setError(issue.message);
    }
  }

  async function discard(entry) {
    try {
      await removeEntry(entry.id);
      await reload();
      await sync();
    } catch (issue) {
      setError(issue.message);
    }
  }

  async function clear() {
    purging.current = true;
    active.current?.abort();
    for (const entry of await pending(owner)) await removeEntry(entry.id);
  }

  return { entries, error, working, submit, retry, discard, clear };
}

export default function Queue({ queue, online }) {
  const { entries, error, working, retry, discard } = queue;
  if (!entries.length && !error) return null;
  return <section className="panel stack queue-panel">
    <div className="section-title"><h2><CloudDownload size={19} />Bản nháp trên thiết bị</h2><span className="badge">{entries.length}</span></div>
    <Notice>{error}</Notice>
    <ul className="preferences-list">
      {entries.map((entry) => {
        const text = entry.kind === 'text';
        const unknown = entry.state === 'uncertain' || entry.state === 'sending';
        const allowed = !unknown || (text && Date.now() - entry.createdAt < dedupeWindow);
        const title = text ? entry.data.text : (entry.data.merchant || 'Khoản thu') + ' · ' + money(entry.data.amount);
        return <li key={entry.id}>
          <div className="transaction-name"><strong>{title}</strong>
            <span>{unknown ? 'Chưa xác định kết quả gửi. Hãy kiểm tra lịch sử.'
              : entry.message || (text ? 'Đang chờ gửi' : 'Cần bạn gửi khi có mạng')}</span>
          </div>
          <div className="dialog-actions">
            {allowed && <button className="button soft" disabled={!online || working} onClick={() => retry(entry)}>Gửi bản nháp</button>}
            <button className="icon-button" aria-label="Bỏ bản nháp trên thiết bị" onClick={() => discard(entry)} disabled={working}><Trash2 size={17} /></button>
          </div>
        </li>;
      })}
    </ul>
  </section>;
}
