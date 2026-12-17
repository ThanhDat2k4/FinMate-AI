import { useEffect, useRef, useState } from 'react';
import { ArrowLeft, Check, Pencil } from 'lucide-react';
import { ConfirmDelete } from './Ledger.jsx';
import { jobPath } from './services/api.js';
import { ExpenseFields, Loading, Notice, calendarLabel, expenseDraft, expensePayload, money } from './ui.jsx';

const processing = new Set(['PROCESSING', 'AWAITING_UPLOAD']);

export default function Job({ api, id, record, categories, navigate, done }) {
  const [result, setResult] = useState({});
  const [refresh, setRefresh] = useState(0);
  const deadline = record?.until ?? 0;

  useEffect(() => {
    const controller = new AbortController();
    let next;
    let cutoff;
    let received = false;
    const stop = () => {
      clearTimeout(next);
      clearTimeout(cutoff);
      controller.abort();
    };
    setResult({});
    if (deadline > Date.now()) {
      cutoff = setTimeout(() => {
        stop();
        setResult((current) => ({ ...current, timedOut: true }));
      }, deadline - Date.now());
    }
    const check = async () => {
      try {
        const job = await api(jobPath(id), { signal: controller.signal });
        if (controller.signal.aborted) return;
        received = true;
        const pending = processing.has(job.status);
        setResult({ job, timedOut: pending && deadline > 0 && Date.now() >= deadline });
        if (pending && Date.now() + 2000 < deadline) next = setTimeout(check, 2000);
        else if (!pending) clearTimeout(cutoff);
      } catch (error) {
        if (controller.signal.aborted) return;
        if (error.code === 'NETWORK' && received && Date.now() + 2000 < deadline) {
          next = setTimeout(check, 2000);
        } else {
          clearTimeout(cutoff);
          setResult({ error });
        }
      }
    };
    check();
    return stop;
  }, [api, id, deadline, refresh]);

  const job = result.job;
  const kind = job?.sourceType || record?.kind?.toUpperCase();
  const pendingText = kind === 'RECEIPT' ? 'Đang đọc hóa đơn…' : kind === 'VOICE' ? 'Đang nghe giọng nói…' : 'Đang xử lý bản nháp…';
  const jobError = typeof job?.error === 'string' ? job.error : job?.error?.message;

  return <section className="panel stack job-panel">
    <button type="button" className="button quiet self-start" onClick={() => navigate('/')}><ArrowLeft size={18} />Về tổng quan</button>
    {result.error ? <>
      <Notice>{result.error.message}</Notice>
      <button className="button soft self-start" onClick={() => setRefresh(refresh + 1)}>Kiểm tra lại</button>
    </> : result.timedOut ? <>
      <Notice error={false}>Đang xử lý lâu hơn bình thường. Bạn có thể về tổng quan và mở lại bản nháp sau.</Notice>
      <button className="button soft self-start" onClick={() => setRefresh(refresh + 1)}>Kiểm tra lại</button>
    </> : !job || processing.has(job.status) ? (
      job && !deadline ? <>
        <Notice error={false}>{job.status === 'AWAITING_UPLOAD'
          ? 'S3 chưa xác nhận tệp cho bản nháp này. Nếu tệp chưa được tải, hãy chọn lại từ thanh nhập nhanh.'
          : 'Bản nháp vẫn đang được xử lý.'}</Notice>
        <button className="button soft self-start" onClick={() => setRefresh(refresh + 1)}>Kiểm tra lại</button>
      </> : <Loading>{pendingText}</Loading>
    ) : job.status === 'PREVIEW' ? <Preview key={id} api={api} job={job} categories={categories} done={done}
      refresh={() => setRefresh(refresh + 1)} />
      : <Notice error={job.status === 'FAILED'}>{job.status === 'FAILED'
        ? jobError || 'Không đọc được nội dung. Hãy thử bản ghi hoặc hình ảnh khác.'
        : job.status === 'CONFIRMED' ? 'Bản nháp đã lưu vào sổ giao dịch.' : 'Bản nháp đã được hủy.'}</Notice>}
  </section>;
}

function Preview({ api, job, categories, done, refresh }) {
  const [rows, setRows] = useState(() => (job.draft || []).map((row) => expenseDraft(row)));
  const [edit, setEdit] = useState(false);
  const [discard, setDiscard] = useState(false);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [reviewed, setReviewed] = useState({});
  const writing = useRef(false);
  const names = Object.fromEntries(categories.map(({ id, name }) => [id, name]));

  async function confirm(event) {
    event.preventDefault();
    if (writing.current) return;
    setError(null);
    if (edit) {
      try {
        rows.forEach(expensePayload);
        setEdit(false);
      } catch (issue) {
        setError(issue);
      }
      return;
    }
    writing.current = true;
    setBusy(true);
    try {
      if (!rows.length) throw new Error('Bản nháp không có khoản chi để lưu.');
      if (rows.some((row, index) => row.needsReview && !reviewed[index])) {
        throw new Error('Hãy mở Sửa và xác nhận các khoản chi cần kiểm tra.');
      }
      const transactions = rows.map(expensePayload);
      const result = await api(jobPath(job.jobId) + '/confirm', { method: 'POST', body: { transactions } });
      done('Đã lưu ' + result.createdCount + ' khoản chi.', transactions[0].spentDate.slice(0, 7));
    } catch (issue) {
      setError(issue);
    } finally {
      writing.current = false;
      setBusy(false);
    }
  }

  return <>
    <h2>Kiểm tra khoản chi trước khi lưu</h2>
    <Notice>{error?.message}</Notice>
    {(error?.status === 409 || error?.code === 'NETWORK') && <button className="button soft self-start" onClick={refresh}>Kiểm tra trạng thái trên máy chủ</button>}
    <form onSubmit={confirm} className="stack">
      {rows.map((row, index) => <section className="draft-row" key={index}>
        <div className="section-title"><h3>{row.merchant || 'Khoản chi ' + (index + 1)}</h3>
          {row.needsReview && <span className="badge review-badge">{reviewed[index] ? 'Đã kiểm tra' : 'Cần kiểm tra'}</span>}</div>
        {edit ? <>
          <ExpenseFields value={row} categories={categories} change={(updated) => {
            setRows((current) => current.map((item, i) => i === index ? updated : item));
            setReviewed((current) => ({ ...current, [index]: false }));
          }} />
          {row.needsReview && <label className="check"><input type="checkbox" checked={Boolean(reviewed[index])}
            onChange={(event) => setReviewed({ ...reviewed, [index]: event.target.checked })} />Tôi đã kiểm tra khoản chi này</label>}
        </> : <div className="draft-summary"><span>{names[row.categoryId] || row.categoryId} · {calendarLabel(row.spentDate)}</span>
          <strong>{row.amount ? money(row.amount) : 'Chưa có số tiền'}</strong></div>}
      </section>)}
      {!rows.length && <p className="empty">Bản nháp không có khoản chi.</p>}
      <div className="dialog-actions justify-start">
        <button className="button primary" disabled={busy || !rows.length}><Check size={17} />{busy ? 'Đang xác nhận…' : edit ? 'Xong' : 'Xác nhận'}</button>
        {!edit && <button className="button soft" type="button" onClick={() => setEdit(true)} disabled={busy || !rows.length}><Pencil size={16} />Sửa</button>}
        <button className="button quiet" type="button" onClick={() => setDiscard(true)} disabled={busy}>Hủy</button>
      </div>
    </form>
    {discard && <ConfirmDelete title="Hủy bản nháp?" description="Các khoản chi trong bản nháp sẽ được bỏ."
      onClose={() => setDiscard(false)} action={() => api(jobPath(job.jobId) + '/discard', { method: 'POST' })}
      done={() => done('Đã hủy bản nháp.')} />}
  </>;
}
