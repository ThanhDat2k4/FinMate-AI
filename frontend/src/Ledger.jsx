import { useEffect, useState } from 'react';
import { ArrowDownLeft, ArrowUpRight, CircleDollarSign, Pencil, Plus, Search, Trash2 } from 'lucide-react';
import {
  Categories, Dialog, ExpenseFields, Loading, Notice, calendarLabel, expenseDraft,
  expensePayload, incomeTypes, money, sourceNames, useLoad, vietnamDate,
} from './ui.jsx';
import { expensePath } from './services/api.js';

const colors = ['#22815a', '#6199c3', '#8b76c5', '#d08a32', '#ca6d86', '#9bac9e', '#397c80'];

export function SpendingChart({ categories, totals, total }) {
  let end = 0;
  const report = categories.map(({ id, name }, index) => ({ id, name, amount: totals[id] || 0, color: colors[index % colors.length] }));
  const segments = report.filter((category) => category.amount > 0).map((category) => {
    const start = end;
    end += category.amount / total * 100;
    return category.color + ' ' + start + '% ' + end + '%';
  });
  return <section className="panel chart-panel" aria-labelledby="category-title">
    <h2 id="category-title">Phân bổ chi tiêu</h2>
    <div className="chart-grid">
      <div className="donut" aria-hidden="true" style={segments.length ? { background: 'conic-gradient(' + segments.join(', ') + ')' } : undefined}>
        <div><strong>{money(total)}</strong><small>Tổng chi</small></div>
      </div>
      {segments.length ? <table className="chart-table">
        <caption className="sr-only">Chi tiêu theo danh mục</caption>
        <tbody>{report.map(({ id, name, color, amount }) => <tr key={id}>
          <th scope="row"><span className="color-key" style={{ background: color }} />{name}</th>
          <td>{money(amount)}</td>
        </tr>)}</tbody>
      </table> : <p className="muted">Chưa có khoản chi trong tháng.</p>}
    </div>
  </section>;
}

export function ExpenseRows({ rows, categories, edit, remove }) {
  const names = Object.fromEntries(categories.map(({ id, name }) => [id, name]));
  if (!rows.length) return <p className="empty">Chưa có giao dịch phù hợp.</p>;
  return <ul className="transaction-list">{rows.map((row) => <li key={row.sk}>
    <span className="transaction-icon" aria-hidden="true">{row.incomeType ? <ArrowDownLeft size={19} /> : <ArrowUpRight size={19} />}</span>
    <div className="transaction-name"><strong>{row.merchant || incomeTypes[row.incomeType]}</strong>
      <span>{row.incomeType ? 'Khoản thu' : names[row.categoryId] || row.categoryId} · {calendarLabel(row.spentDate)}</span>
      {row.note && <span>{row.note}</span>}
    </div>
    <span className="badge">{sourceNames[row.source] || (row.incomeType ? 'Nhập tay' : 'Giao dịch')}</span>
    <strong className="transaction-amount">{row.incomeType ? '+' : '−'}{money(row.amount)}</strong>
    {(edit || remove) && <div className="transaction-actions">
      {edit && <button className="icon-button" aria-label={'Sửa ' + row.merchant} onClick={() => edit(row)}><Pencil size={16} /></button>}
      {remove && <button className="icon-button" aria-label={'Xóa ' + row.merchant} onClick={() => remove(row)}><Trash2 size={16} /></button>}
    </div>}
  </li>)}</ul>;
}

function Stat({ label, amount, icon: Icon, accent }) {
  return <div className={'panel stat ' + (accent || '')}>
    <div><Icon size={18} aria-hidden="true" /><span>{label}</span></div>
    <strong>{money(amount)}</strong>
  </div>;
}

export function Dashboard({ api, month, revision, categories, navigate, openBudget }) {
  const state = useLoad(async (signal) => {
    const query = { month };
    const [expense, income, summary] = await Promise.all([
      api('/expenses', { query: { ...query, limit: 5 }, signal }),
      api('/income', { query, signal }),
      api('/summary', { query, signal }),
    ]);
    return { expense, income, summary };
  }, [api, month, revision]);
  if (state.loading) return <Loading />;
  if (state.error) return <Notice>{state.error.message}</Notice>;
  const { expense, income, summary } = state.data;
  const recent = [...expense.items, ...income.items].sort((a, b) => b.spentDate.localeCompare(a.spentDate)
    || (b.createdAt || '').localeCompare(a.createdAt || '')).slice(0, 5);
  const ratio = expense.monthlyLimit > 0 ? (expense.totalSpent / expense.monthlyLimit) * 100 : 0;
  const tone = ratio >= 100 ? 'red' : ratio >= 80 ? 'amber' : 'green';
  const ratioLabel = new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 1 }).format(ratio) + '%';
  return <div className="stack">
    <div className="stats">
      <Stat label="Tổng thu" amount={income.totalIncome} icon={ArrowDownLeft} />
      <Stat label="Tổng chi" amount={expense.totalSpent} icon={ArrowUpRight} />
      <Stat label="Số dư thu–chi trong kỳ" amount={income.totalIncome - expense.totalSpent} icon={CircleDollarSign} accent="balance" />
    </div>
    <div className="overview-grid">
      <section className={'panel budget-panel budget-' + tone} aria-labelledby="budget-title">
        <div className="section-title"><h2 id="budget-title">Ngân sách tháng</h2>
          <button className="button soft" onClick={openBudget}><Pencil size={15} />Sửa hạn mức</button>
        </div>
        <strong className="budget-total">{money(expense.totalSpent)}</strong>
        <p className="muted">{expense.monthlyLimit > 0 ? 'Hạn mức ' + money(expense.monthlyLimit) : 'Chưa đặt hạn mức tháng'}</p>
        {expense.monthlyLimit > 0 && <>
          <progress className="budget-progress" aria-label="Mức sử dụng ngân sách" value={Math.min(ratio, 100)} max="100" />
          <div className="budget-status"><span>Đã dùng {ratioLabel}</span>
            <span>{ratio >= 100 ? (ratio > 100 ? 'Vượt ' + money(expense.totalSpent - expense.monthlyLimit) : 'Đã đạt hạn mức')
              : 'Còn ' + money(expense.monthlyLimit - expense.totalSpent)}</span></div>
        </>}
        <div className="forecast">
          <span>Dự báo chi cuối tháng <strong>{money(summary.forecastMonthEnd)}</strong></span>
          {summary.forecastExceedDate && <span>Dự kiến vượt hạn mức ngày {calendarLabel(summary.forecastExceedDate)}</span>}
        </div>
      </section>
      <SpendingChart categories={categories} totals={expense.byCategory} total={expense.totalSpent} />
    </div>
    <section className="panel">
      <div className="section-title"><h2>Giao dịch gần đây</h2>
        <button className="button quiet" onClick={() => navigate('/lich-su')}>Xem lịch sử chi</button>
      </div>
      <ExpenseRows rows={recent} categories={categories} />
    </section>
  </div>;
}

export function DailyReminderBanner({ api, revision }) {
  const [today, setToday] = useState(vietnamDate);
  useEffect(() => {
    const checkDate = () => setToday(vietnamDate());
    const timer = setInterval(checkDate, 30000);
    document.addEventListener('visibilitychange', checkDate);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', checkDate);
    };
  }, []);

  const state = useLoad(async (signal) => {
    const month = today.slice(0, 7);
    const income = await api('/income', { query: { month }, signal });
    if (income.items.some((row) => row.spentDate === today)) return null;
    let nextToken;
    do {
      const page = await api('/expenses', { query: { month, limit: 25, nextToken }, signal });
      if (page.items.some((row) => row.spentDate === today)) return null;
      if (page.items.at(-1)?.spentDate < today) break;
      nextToken = page.nextToken;
    } while (nextToken);
    return today;
  }, [api, today, revision]);
  return state.data === today ? <p className="daily-reminder-banner" role="status">Hôm nay bạn chưa ghi khoản nào.</p> : null;
}

export function ExpenseDialog({ api, categories, row, onClose, submitManual, saved }) {
  const [fields, setFields] = useState(() => expenseDraft(row));
  const [current, setCurrent] = useState(row);
  const [busy, setBusy] = useState(false);
  const [issue, setIssue] = useState(null);
  const [info, setInfo] = useState('');
  const [manualUnverified, setManualUnverified] = useState(false);

  async function submit(event) {
    event.preventDefault();
    if (busy || manualUnverified) return;
    setBusy(true);
    setIssue(null);
    try {
      const { items, ...data } = expensePayload(fields);
      if (current) {
        await api(expensePath(current.sk), { method: 'PATCH', body: { ...data, version: current.version } });
        saved('Đã cập nhật khoản chi.');
      } else {
        await submitManual(data);
      }
      onClose();
    } catch (error) {
      setIssue(error);
      if (!current && (error.code === 'NETWORK' || error.status >= 500)) setManualUnverified(true);
    } finally {
      setBusy(false);
    }
  }

  async function refresh() {
    setBusy(true);
    try {
      let nextToken;
      do {
        const page = await api('/expenses', { query: { month: current.spentDate.slice(0, 7), nextToken } });
        const latest = page.items.find((item) => item.sk === current.sk);
        if (latest) {
          setCurrent(latest);
          setIssue(null);
          setInfo('Bản mới nhất trên máy chủ: ' + latest.merchant + ' · ' + money(latest.amount) + ' · '
            + calendarLabel(latest.spentDate) + '. Nội dung bạn đang sửa vẫn được giữ.');
          return;
        }
        nextToken = page.nextToken;
      } while (nextToken);
      setIssue(new Error('Khoản chi đã chuyển ngày hoặc đã xóa. Hãy đóng và tải lại lịch sử.'));
    } catch (error) {
      setIssue(error);
    } finally {
      setBusy(false);
    }
  }

  return <Dialog title={row ? 'Sửa khoản chi' : 'Thêm khoản chi'} onClose={onClose} busy={busy}>
    <Notice>{issue?.message}</Notice>
    <Notice error={false}>{info}</Notice>
    {issue?.status === 409 && current && <button className="button soft" disabled={busy} onClick={refresh}>Tải bản mới</button>}
    <form className="stack" onSubmit={submit}>
      <ExpenseFields value={fields} change={setFields} categories={categories} disabled={busy} />
      <div className="dialog-actions">
        <button type="button" className="button soft" onClick={onClose} disabled={busy}>Đóng</button>
        <button className="button primary" disabled={busy || manualUnverified}>{busy ? 'Đang lưu…' : 'Lưu khoản chi'}</button>
      </div>
    </form>
  </Dialog>;
}

export function ConfirmDelete({ title, description, action, onClose, done }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function confirm() {
    setBusy(true);
    setError('');
    try {
      await action();
      done();
    } catch (issue) {
      setError(issue.message);
    } finally {
      setBusy(false);
    }
  }
  return <Dialog title={title} onClose={onClose} busy={busy}>
    <p>{description}</p>
    <Notice>{error}</Notice>
    <div className="dialog-actions">
      <button className="button soft" onClick={onClose} disabled={busy}>Giữ lại</button>
      <button className="button danger" onClick={confirm} disabled={busy}>{busy ? 'Đang xóa…' : 'Xác nhận xóa'}</button>
    </div>
  </Dialog>;
}

export function Ledger({ api, month, revision, categories, add, edit, remove }) {
  const [categoryId, setCategory] = useState('');
  const [source, setSource] = useState('');
  const [day, setDay] = useState('');
  const [search, setSearch] = useState('');
  const [q, setQuery] = useState('');
  const [extra, setExtra] = useState(null);
  const [moreError, setMoreError] = useState('');
  const [moreBusy, setMoreBusy] = useState(false);
  const date = day.startsWith(month) ? day : '';
  const [year, calendarMonth] = month.split('-').map(Number);
  const lastDay = new Date(Date.UTC(year, calendarMonth, 0)).getUTCDate();
  useEffect(() => {
    const timer = setTimeout(() => setQuery(search.trim()), 250);
    return () => clearTimeout(timer);
  }, [search]);
  const state = useLoad(async (signal) => {
    const query = { month, categoryId, source, q, limit: 30 };
    const first = await api('/expenses', { query, signal });
    if (!date) return first;
    let items = first.items.filter((row) => row.spentDate === date);
    let page = first;
    while (page.nextToken && (!page.items.length || page.items.at(-1).spentDate >= date)) {
      page = await api('/expenses', { query: { ...query, nextToken: page.nextToken }, signal });
      items = items.concat(page.items.filter((row) => row.spentDate === date));
    }
    return { items, nextToken: null };
  }, [api, month, revision, categoryId, source, q, date]);
  const active = extra && extra.base === state.data;
  const current = active ? extra.page : state.data;

  async function more() {
    setMoreBusy(true);
    setMoreError('');
    try {
      const page = await api('/expenses', { query: { month, categoryId, source, q, limit: 30, nextToken: current.nextToken } });
      setExtra({ base: state.data, page: { items: [...current.items, ...page.items], nextToken: page.nextToken } });
    } catch (error) {
      setMoreError(error.message);
    } finally {
      setMoreBusy(false);
    }
  }

  return <section className="panel stack">
    <div className="section-title"><h2>Lịch sử khoản chi</h2>
      <button className="button primary" onClick={add}><Plus size={17} />Thêm khoản chi</button>
    </div>
    <div className="filters">
      <label>Tìm kiếm<span className="search-field"><Search size={17} aria-hidden="true" />
        <input type="search" placeholder="Tên hoặc ghi chú" value={search} onChange={(e) => setSearch(e.target.value)} /></span></label>
      <label>Danh mục<select value={categoryId} onChange={(e) => setCategory(e.target.value)}>
        <option value="">Tất cả danh mục</option><Categories categories={categories} />
      </select></label>
      <label>Nguồn<select value={source} onChange={(e) => setSource(e.target.value)}>
        <option value="">Tất cả nguồn</option>{Object.entries(sourceNames).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
      </select></label>
      <label>Ngày giao dịch<input type="date" value={date} min={month + '-01'} max={month + '-' + lastDay} onChange={(e) => setDay(e.target.value)} /></label>
    </div>
    {state.loading && <Loading />}
    <Notice>{state.error?.message}</Notice>
    {current && <ExpenseRows rows={current.items} categories={categories} edit={edit} remove={remove} />}
    {current?.nextToken && <button className="button soft self-start" onClick={more} disabled={moreBusy}>
      {moreBusy ? 'Đang tải…' : 'Tải thêm'}
    </button>}
    <Notice>{moreError}</Notice>
  </section>;
}
