import { useEffect, useRef, useState } from 'react';
import { AlertCircle, LoaderCircle, X } from 'lucide-react';
import { calendarLabel, money, vietnamDate, vietnamPeriod } from './display.js';

export { calendarLabel, money, vietnamDate, vietnamPeriod };

export const defaults = [
  ['food', 'Ăn uống'], ['groceries', 'Siêu thị & Sinh hoạt'], ['study', 'Học tập'],
  ['transport', 'Di chuyển'], ['entertainment', 'Giải trí'], ['other', 'Khác'],
].map(([id, name]) => ({ id, name, isDefault: true }));
export const sourceNames = { TEXT_AI: 'Nhập nhanh', MANUAL: 'Nhập tay', RECEIPT_OCR: 'Hóa đơn', VOICE_AI: 'Giọng nói' };
export const incomeTypes = { ALLOWANCE: 'Trợ cấp', SALARY: 'Lương', PARTTIME: 'Làm thêm', OTHER: 'Khác' };
export const monthTitle = (month) => 'Tháng ' + Number(month.slice(5)) + ', ' + month.slice(0, 4);

export function useLoad(load, dependencies) {
  const [state, setState] = useState({ loading: true });
  useEffect(() => {
    const controller = new AbortController();
    setState({ loading: true });
    Promise.resolve().then(() => load(controller.signal)).then((data) => {
      if (!controller.signal.aborted) setState({ data });
    }).catch((error) => {
      if (!controller.signal.aborted) setState({ error });
    });
    return () => controller.abort();
  }, dependencies);
  return state;
}

export function Notice({ children, error = true }) {
  if (!children) return null;
  return <p className={'notice ' + (error ? 'notice-error' : 'notice-info')} role={error ? 'alert' : 'status'}>
    {error && <AlertCircle size={17} aria-hidden="true" />}<span>{children}</span>
  </p>;
}

export function Loading({ children = 'Đang tải dữ liệu…' }) {
  return <p className="loading" role="status"><LoaderCircle size={18} aria-hidden="true" />{children}</p>;
}

export function Dialog({ title, onClose, children, busy = false }) {
  const dialog = useRef(null);
  useEffect(() => {
    const element = dialog.current;
    element.showModal();
    return () => element.close();
  }, []);
  return <dialog ref={dialog} className="dialog" aria-label={title} onCancel={(event) => {
    event.preventDefault();
    if (!busy) onClose();
  }} onClick={(event) => {
    if (event.target === dialog.current && !busy) onClose();
  }}>
    <div className="dialog-body">
      <div className="section-title"><h2>{title}</h2>
        <button className="icon-button" type="button" aria-label="Đóng" disabled={busy} onClick={onClose}><X size={20} /></button>
      </div>
      {children}
    </div>
  </dialog>;
}

export function Categories({ categories }) {
  return categories.map(({ id, name }) => <option key={id} value={id}>{name}</option>);
}

export function positiveVnd(value) {
  const digits = String(value).trim();
  const amount = Number(digits);
  if (!/^\d+$/.test(digits) || !Number.isSafeInteger(amount) || amount < 1) {
    throw new Error('Số tiền phải là số nguyên VND lớn hơn 0.');
  }
  return amount;
}

export function expenseDraft(row = {}, day = vietnamDate()) {
  return { merchant: '', categoryId: 'other', note: '', ...row,
    amount: row.amount ?? '', spentDate: row.spentDate || day };
}

export function expensePayload(fields) {
  const merchant = fields.merchant.trim();
  if (!merchant) throw new Error('Hãy nhập tên khoản chi.');
  if (!fields.spentDate || !fields.categoryId) throw new Error('Hãy chọn ngày và danh mục.');
  return { merchant, amount: positiveVnd(fields.amount), spentDate: fields.spentDate, categoryId: fields.categoryId,
    note: fields.note ?? '', ...(fields.items?.length ? { items: fields.items } : {}) };
}

export function ExpenseFields({ value, change, categories, disabled = false }) {
  const set = (field) => (event) => change({ ...value, [field]: event.target.value });
  return <fieldset className="form-grid" disabled={disabled}>
    <label>Tên khoản chi<input value={value.merchant} onChange={set('merchant')} required /></label>
    <label>Số tiền (VND)<input inputMode="numeric" pattern="[0-9]+" value={value.amount} onChange={set('amount')} required /></label>
    <label>Danh mục<select value={value.categoryId} onChange={set('categoryId')} required><Categories categories={categories} /></select></label>
    <label>Ngày giao dịch<input type="date" value={value.spentDate} onChange={set('spentDate')} required /></label>
    <label className="col-span-full">Ghi chú<input value={value.note ?? ''} onChange={set('note')} /></label>
  </fieldset>;
}
