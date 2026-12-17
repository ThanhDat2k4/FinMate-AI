import { useState } from 'react';
import { ArrowDownLeft, Download, Plus, Trash2 } from 'lucide-react';
import { ConfirmDelete } from './Ledger.jsx';
import { changePassword, newPasswordError, passwordErrors, passwordRequirements } from './services/auth.js';
import {
  Categories, Dialog, Loading, Notice, calendarLabel, incomeTypes, money, positiveVnd, useLoad, vietnamDate,
} from './ui.jsx';

export function Budget({ api, month, categories, modal, onClose, saved }) {
  const state = useLoad((signal) => api('/budget', { query: { month }, signal }), [api, month]);
  const body = state.loading ? <Loading /> : state.error ? <Notice>{state.error.message}</Notice>
    : <BudgetForm initial={state.data} categories={categories} api={api} saved={saved} onClose={onClose} />;
  return modal ? <Dialog title="Sửa hạn mức" onClose={onClose}>{body}</Dialog> : <section className="panel"><h2>Hạn mức tháng và danh mục</h2>{body}</section>;
}

function BudgetForm({ initial, categories, api, saved, onClose }) {
  const [current, setCurrent] = useState(initial);
  const [limit, setLimit] = useState(initial.monthlyLimit || '');
  const [categoryLimits, setLimits] = useState(initial.categoryLimits);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [info, setInfo] = useState('');

  async function submit(event) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const limits = Object.fromEntries(categories.flatMap(({ id }) => (
        categoryLimits[id] ? [[id, positiveVnd(categoryLimits[id])]] : []
      )));
      const data = await api('/budget', { method: 'PUT', body: {
        month: initial.month, monthlyLimit: positiveVnd(limit), categoryLimits: limits, version: current.version,
      } });
      setCurrent(data);
      saved('Đã cập nhật ngân sách tháng.');
      onClose?.();
    } catch (issue) {
      setError(issue);
    } finally {
      setBusy(false);
    }
  }

  async function latest() {
    setBusy(true);
    try {
      const data = await api('/budget', { query: { month: initial.month } });
      setCurrent(data);
      setError(null);
      setInfo('Hạn mức mới nhất là ' + money(data.monthlyLimit) + '. Kiểm tra trước khi lưu nội dung đang sửa.');
    } catch (issue) {
      setError(issue);
    } finally {
      setBusy(false);
    }
  }

  return <form className="stack" onSubmit={submit}>
    <Notice>{error?.message}</Notice>
    <Notice error={false}>{info}</Notice>
    {error?.status === 409 && <button className="button soft self-start" type="button" onClick={latest} disabled={busy}>Tải hạn mức mới</button>}
    <fieldset className="form-grid" disabled={busy}>
      <label className="col-span-full">Hạn mức tổng (VND)<input required inputMode="numeric" pattern="[0-9]+" value={limit} onChange={(e) => setLimit(e.target.value)} /></label>
      {categories.map(({ id, name }) => <label key={id}>Hạn mức {name}<input value={categoryLimits[id] ?? ''} inputMode="numeric" pattern="[0-9]+"
        onChange={(e) => setLimits({ ...categoryLimits, [id]: e.target.value })} placeholder="Không đặt" /></label>)}
    </fieldset>
    <button className="button primary self-start" disabled={busy}>{busy ? 'Đang lưu…' : 'Lưu ngân sách'}</button>
  </form>;
}

export function Income({ api, month, revision, submitManual, saved }) {
  const state = useLoad((signal) => api('/income', { query: { month }, signal }), [api, month, revision]);
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState(null);
  return <section className="panel stack">
    <div className="section-title"><h2>Khoản thu trong tháng</h2>
      <button className="button primary" onClick={() => setAdding(true)}><Plus size={17} />Thêm khoản thu</button></div>
    {state.loading && <Loading />}
    <Notice>{state.error?.message}</Notice>
    {state.data && <>
      <p className="income-total">Tổng thu <strong>{money(state.data.totalIncome)}</strong></p>
      {state.data.items.length ? <ul className="transaction-list">
        {state.data.items.map((row) => <li key={row.sk}>
          <span className="transaction-icon"><ArrowDownLeft size={18} /></span>
          <div className="transaction-name"><strong>{incomeTypes[row.incomeType] || row.incomeType}</strong>
            <span>{calendarLabel(row.spentDate)}{row.note ? ' · ' + row.note : ''}</span></div>
          <strong className="transaction-amount">+{money(row.amount)}</strong>
          <button className="icon-button" aria-label={'Xóa khoản thu ' + (incomeTypes[row.incomeType] || row.incomeType)}
            onClick={() => setRemoving(row)}><Trash2 size={16} /></button>
        </li>)}
      </ul> : <p className="empty">Chưa có khoản thu trong tháng.</p>}
    </>}
    {adding && <IncomeDialog onClose={() => setAdding(false)} save={submitManual} />}
    {removing && <ConfirmDelete title="Xóa khoản thu?" description={money(removing.amount) + ' · ' + calendarLabel(removing.spentDate)}
      onClose={() => setRemoving(null)} action={() => api('/income/' + encodeURIComponent(removing.sk), { method: 'DELETE', query: { version: removing.version } })}
      done={() => { setRemoving(null); saved('Đã xóa khoản thu.'); }} />}
  </section>;
}

function IncomeDialog({ onClose, save }) {
  const [fields, setFields] = useState({ spentDate: vietnamDate(), amount: '', incomeType: 'SALARY', note: '' });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const set = (field) => (event) => setFields({ ...fields, [field]: event.target.value });
  return <Dialog title="Thêm khoản thu" onClose={onClose} busy={busy}>
    <Notice>{error}</Notice>
    <form className="stack" onSubmit={async (event) => {
      event.preventDefault();
      setBusy(true);
      setError('');
      try {
        await save({ ...fields, amount: positiveVnd(fields.amount) });
        onClose();
      } catch (issue) {
        setError(issue.message);
      } finally {
        setBusy(false);
      }
    }}>
      <fieldset className="form-grid" disabled={busy}>
        <label>Số tiền (VND)<input inputMode="numeric" pattern="[0-9]+" required value={fields.amount} onChange={set('amount')} /></label>
        <label>Loại khoản thu<select value={fields.incomeType} onChange={set('incomeType')}>
          {Object.entries(incomeTypes).map(([code, label]) => <option key={code} value={code}>{label}</option>)}</select></label>
        <label>Ngày giao dịch<input type="date" required value={fields.spentDate} onChange={set('spentDate')} /></label>
        <label>Ghi chú<input value={fields.note} onChange={set('note')} /></label>
      </fieldset>
      <button className="button primary self-start" disabled={busy}>{busy ? 'Đang lưu…' : 'Lưu khoản thu'}</button>
    </form>
  </Dialog>;
}

export function Inbox({ api, revision, saved }) {
  const state = useLoad((signal) => api('/notifications', { signal }), [api, revision]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  async function mark(ids) {
    setBusy(true);
    setError('');
    try {
      await api('/notifications/read', { method: 'POST', body: ids ? { ids } : {} });
      saved('Đã cập nhật thông báo.');
    } catch (issue) {
      setError(issue.message);
    } finally {
      setBusy(false);
    }
  }
  return <section className="panel stack">
    <div className="section-title"><h2>Thông báo trong ứng dụng</h2>
      <button className="button soft" disabled={busy || !state.data?.unreadCount} onClick={() => mark()}>Đánh dấu tất cả đã đọc</button>
    </div>
    <Notice>{error || state.error?.message}</Notice>
    {state.loading && <Loading />}
    {state.data && <>
      <p className="muted">{state.data.unreadCount} thông báo chưa đọc</p>
      {state.data.items.length ? <ul className="preferences-list">{state.data.items.map((item) => <li key={item.id}>
        <p>{item.message}</p>
        {item.read ? <span className="badge">Đã đọc</span> :
          <button className="button quiet" onClick={() => mark([item.id])} disabled={busy}>Đánh dấu đã đọc</button>}
      </li>)}</ul> : <p className="empty">Chưa có thông báo.</p>}
    </>}
  </section>;
}

function PasswordChange({ onChanged }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function submit(event) {
    event.preventDefault();
    if (busy) return;
    const form = event.currentTarget;
    const fields = new FormData(form);
    const password = fields.get('newPassword');
    const validation = newPasswordError(password, fields.get('repeatedPassword'));
    setError(validation);
    if (validation) return;
    setBusy(true);
    try {
      await changePassword(fields.get('currentPassword'), password);
      form.reset();
      onChanged();
    } catch (issue) {
      setError(issue.name === 'NotAuthorizedException' ? 'Mật khẩu hiện tại chưa đúng hoặc phiên đăng nhập đã hết hạn.'
        : passwordErrors[issue.name] || 'Không đổi được mật khẩu. Hãy thử lại.');
    } finally {
      setBusy(false);
    }
  }

  return <section className="panel stack" aria-labelledby="security-title">
    <h2 id="security-title">Bảo mật</h2>
    <h3>Đổi mật khẩu</h3>
    <Notice>{error}</Notice>
    <form className="stack" onSubmit={submit}>
      <fieldset className="form-grid" disabled={busy}>
        <label className="col-span-full">Mật khẩu hiện tại<input name="currentPassword" type="password"
          autoComplete="current-password" required /></label>
        <label>Mật khẩu mới<input name="newPassword" type="password" autoComplete="new-password"
          aria-describedby="change-password-rules" required /></label>
        <label>Nhập lại mật khẩu mới<input name="repeatedPassword" type="password" autoComplete="new-password" required /></label>
        <p id="change-password-rules" className="muted text-sm col-span-full">{passwordRequirements}</p>
      </fieldset>
      <button className="button primary self-start" disabled={busy}>{busy ? 'Đang đổi…' : 'Đổi mật khẩu'}</button>
    </form>
  </section>;
}

export function Settings({ api, month, categories, revision, saved, onDeleted, onPasswordChanged }) {
  const state = useLoad((signal) => api('/me', { signal }), [api, revision]);
  const [name, setName] = useState('');
  const [savedReminder, setSavedReminder] = useState(null);
  const [remove, setRemove] = useState(null);
  const [moveTo, setMoveTo] = useState('other');
  const [confirm, setConfirm] = useState(false);
  const [confirmation, setConfirmation] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function run(callback) {
    setBusy(true);
    setError('');
    try {
      await callback();
    } catch (issue) {
      setError(issue.message);
    } finally {
      setBusy(false);
    }
  }

  return <div className="stack">
    {!remove && !confirm && <Notice>{error || state.error?.message}</Notice>}
    <section className="panel stack">
      <h2>Hồ sơ và email</h2>
      {state.loading && <Loading />}
      {state.data && <form className="stack" key={revision} onSubmit={(event) => {
        event.preventDefault();
        const fields = new FormData(event.currentTarget);
        run(async () => {
          await api('/me', { method: 'PUT', body: {
            displayName: fields.get('displayName').trim(),
            weeklyReportEnabled: fields.has('weeklyReportEnabled'),
            notifyEmail: fields.has('notifyEmail'),
          } });
          saved('Đã cập nhật hồ sơ.');
        });
      }}>
        <label>Email<input readOnly value={state.data.email} /></label>
        <label>Tên hiển thị<input name="displayName" defaultValue={state.data.displayName} /></label>
        <label className="check"><input type="checkbox" name="weeklyReportEnabled" defaultChecked={state.data.weeklyReportEnabled} />Nhận tổng kết tuần</label>
        <label className="check"><input type="checkbox" name="notifyEmail" defaultChecked={state.data.notifyEmail} />Nhận thông báo qua email</label>
        <button className="button primary self-start" disabled={busy}>Lưu hồ sơ</button>
      </form>}
    </section>
    <section className="panel stack" aria-labelledby="reminder-settings-title">
      <h2 id="reminder-settings-title">Thông báo</h2>
      <label className="check"><input type="checkbox" role="switch" disabled={busy || !state.data}
        checked={savedReminder ?? Boolean(state.data?.dailyReminderEnabled)} onChange={(event) => {
          const enabled = event.target.checked;
          run(async () => {
            const profile = await api('/me', { method: 'PUT', body: { dailyReminderEnabled: enabled } });
            setSavedReminder(profile.dailyReminderEnabled);
            saved(enabled ? 'Đã bật nhắc ghi chép.' : 'Đã tắt nhắc ghi chép.', undefined, false);
          });
        }} />Nhắc ghi chép mỗi tối (21:00)</label>
    </section>
    <PasswordChange onChanged={onPasswordChanged} />
    <section className="panel stack">
      <h2>Danh mục tùy chỉnh</h2>
      <form className="inline-form" onSubmit={(event) => {
        event.preventDefault();
        run(async () => {
          await api('/categories', { method: 'POST', body: { name: name.trim() } });
          setName('');
          saved('Đã thêm danh mục.');
        });
      }}>
        <label>Tên danh mục<input value={name} required onChange={(e) => setName(e.target.value)} /></label>
        <button className="button primary" disabled={busy || !name.trim()}><Plus size={17} />Thêm</button>
      </form>
      {categories.some((category) => !category.isDefault) ? <ul className="preferences-list">
        {categories.filter((category) => !category.isDefault).map((category) => <li key={category.id}>{category.name}
          <button className="icon-button" aria-label={'Xóa danh mục ' + category.name} disabled={busy}
            onClick={() => { setMoveTo('other'); setError(''); setRemove(category); }}><Trash2 size={17} /></button>
        </li>)}
      </ul> : <p className="muted">Chưa có danh mục tùy chỉnh.</p>}
    </section>
    <section className="panel stack">
      <h2>Dữ liệu tài khoản</h2>
      <div className="dialog-actions justify-start">
        <button className="button soft" disabled={busy} onClick={() => run(async () => {
          const blob = await api('/export', { query: { month }, csv: true });
          const url = URL.createObjectURL(blob);
          const link = document.createElement('a');
          link.href = url;
          link.download = 'finmate-' + month + '.csv';
          link.click();
          setTimeout(() => URL.revokeObjectURL(url), 1000);
        })}><Download size={17} />Xuất CSV tháng này</button>
        <button className="button danger" disabled={busy} onClick={() => { setConfirmation(''); setError(''); setConfirm(true); }}>Xóa tài khoản</button>
      </div>
    </section>
    {remove && <Dialog title="Xóa danh mục" onClose={() => setRemove(null)} busy={busy}>
      <Notice>{error}</Notice>
      <form className="stack" onSubmit={(event) => {
        event.preventDefault();
        run(async () => {
          await api('/categories/' + encodeURIComponent(remove.id), { method: 'DELETE', body: { moveTo } });
          setRemove(null);
          saved('Đã chuyển khoản chi và xóa danh mục.');
        });
      }}>
        <label>Chuyển khoản chi sang<select value={moveTo} onChange={(event) => setMoveTo(event.target.value)}>
          <Categories categories={categories.filter(({ id }) => id !== remove.id)} />
        </select></label>
        <button className="button danger self-start" disabled={busy}>Xác nhận xóa</button>
      </form>
    </Dialog>}
    {confirm && <Dialog title="Xóa tài khoản?" onClose={() => setConfirm(false)} busy={busy}>
      <Notice>{error}</Notice>
      <p>Yêu cầu này sẽ xóa dữ liệu FinMate và tài khoản đăng nhập.</p>
      <form className="stack" onSubmit={(event) => {
        event.preventDefault();
        if (confirmation !== 'XOA') return;
        run(async () => {
          await api('/account/delete', { method: 'POST', body: { confirm: 'XOA' } });
          onDeleted();
        });
      }}>
        <label>Nhập XOA để xác nhận<input value={confirmation} onChange={(event) => setConfirmation(event.target.value)} /></label>
        <button className="button danger self-start" disabled={busy || confirmation !== 'XOA'}>Xác nhận xóa tài khoản</button>
      </form>
    </Dialog>}
  </div>;
}
