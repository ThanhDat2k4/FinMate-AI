import { BookOpen, Coffee, Ellipsis, ShoppingBasket, TrainFront, Gamepad2 } from 'lucide-react';

export const categories = [
  ['Ăn uống', '#21855e', Coffee],
  ['Siêu thị & Sinh hoạt', '#64a7d7', ShoppingBasket],
  ['Di chuyển', '#eda849', TrainFront],
  ['Học tập', '#8b83cd', BookOpen],
  ['Giải trí', '#db8495', Gamepad2],
  ['Khác', '#b2beb7', Ellipsis],
];
export const incomeCategories = ['Lương', 'Học bổng', 'Hỗ trợ', 'Thưởng', 'Khác'];
const formatter = new Intl.NumberFormat('vi-VN', { style: 'currency', currency: 'VND' });
export const money = (value) => formatter.format(value || 0);
export const vietnamPeriod = () => new Intl.DateTimeFormat('sv-SE', {
  year: 'numeric', month: '2-digit', timeZone: 'Asia/Ho_Chi_Minh',
}).format(new Date());
export const vietnamDate = () => new Intl.DateTimeFormat('sv-SE', {
  year: 'numeric', month: '2-digit', day: '2-digit', timeZone: 'Asia/Ho_Chi_Minh',
}).format(new Date());
export const calendarLabel = (date) => date?.split('-').reverse().join('/') || '';
export const dateRange = ({ start, end }) => start === end
  ? calendarLabel(start) : `${calendarLabel(start)} – ${calendarLabel(end)}`;
export const shortDate = (iso) => new Intl.DateTimeFormat('vi-VN', {
  day: '2-digit', month: '2-digit', timeZone: 'Asia/Ho_Chi_Minh',
}).format(new Date(iso));
