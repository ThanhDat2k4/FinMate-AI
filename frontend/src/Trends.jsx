import { useState } from 'react';
import { Bar, BarChart, CartesianGrid, Rectangle, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { ExpenseRows } from './Ledger.jsx';
import { Loading, Notice, calendarLabel, defaults, money, useLoad, vietnamDate } from './ui.jsx';

const colors = ['#207257', '#277aa3', '#7954a1', '#b56a1b', '#ae4c68', '#586d64', '#22757a', '#81642d'];
const compactVnd = new Intl.NumberFormat('vi-VN', { notation: 'compact', maximumFractionDigits: 1 });

function categorySeries(categories, weeks) {
  const labels = new Map([...defaults, ...categories].map(({ id, name }) => [id, name]));
  const used = new Set(weeks.flatMap((week) => Object.keys(week.byCategory)));
  const ids = [...new Set([...defaults.map(({ id }) => id), ...used])];
  return ids.map((id, i) => ({ id, name: labels.get(id) || 'Danh mục đã xóa', color: colors[i % colors.length] }));
}

function Chart({ weeks, series, select }) {
  return <>
    <div className="trends-scroll" role="region" aria-label="Biểu đồ chi tiêu theo tuần" tabIndex={0}>
      <div className="trends-chart" style={{ minWidth: Math.max(430, weeks.length * 55) }}>
        <ResponsiveContainer width="100%" height={270}>
          <BarChart data={weeks} margin={{ top: 8, right: 12, bottom: 0, left: 0 }} accessibilityLayer>
            <CartesianGrid vertical={false} stroke="#dce5db" />
            <XAxis dataKey="weekStart" tickFormatter={(start) => calendarLabel(start).slice(0, 5)}
              interval={0} tick={{ fontSize: 11 }} tickMargin={8} />
            <YAxis width={54} allowDecimals={false} tickFormatter={(value) => compactVnd.format(value)}
              tick={{ fontSize: 11 }} />
            <Tooltip labelFormatter={(start) => 'Tuần từ ' + calendarLabel(start)}
              formatter={(amount, name) => [money(amount), name]} />
            {series.map(({ id, name, color }, index) => (
              <Bar key={id} name={name} dataKey={(week) => week.byCategory[id] ?? 0} stackId="expense" fill={color}
                isAnimationActive={false} onClick={({ payload }) => payload && select(payload.weekStart)}
                shape={(props) => <Rectangle {...props} fillOpacity={props.payload?.isPartial ? 0.55 : 1} />}
                background={index === 0 ? (props) => (weeks[props.index]?.isPartial
                  ? <Rectangle x={props.x} y={props.y} width={props.width} height={props.height} fill="#e9f3eb" />
                  : null) : false} />
            ))}
          </BarChart>
        </ResponsiveContainer>
      </div>
    </div>
    <ul className="trends-legend" aria-label="Danh mục trên biểu đồ">{series.map(({ id, name, color }) => (
      <li key={id}><span className="color-key" style={{ background: color }} aria-hidden="true" />{name}</li>
    ))}</ul>
  </>;
}

function WeeklyExpenses({ week, endDate, api, categories, revision }) {
  const from = week.weekStart;
  const to = week.weekEnd < endDate ? week.weekEnd : endDate;
  const state = useLoad(async (signal) => {
    const months = new Set([from.slice(0, 7), to.slice(0, 7)]);
    const rows = [];
    for (const month of months) {
      let nextToken;
      do {
        const page = await api('/expenses', { query: { month, limit: 100, nextToken }, signal });
        rows.push(...page.items.filter((row) => from <= row.spentDate && row.spentDate <= to));
        nextToken = page.items.at(-1)?.spentDate < from ? null : page.nextToken;
      } while (nextToken);
    }
    return rows.sort((a, b) => b.sk.localeCompare(a.sk));
  }, [api, from, to, revision]);
  return <section className="panel stack" aria-labelledby="trends-week-expenses">
    <h2 id="trends-week-expenses">Khoản chi từ {calendarLabel(from)} đến {calendarLabel(to)}</h2>
    {state.loading && <Loading />}
    <Notice>{state.error?.message}</Notice>
    {state.data && <ExpenseRows rows={state.data} categories={categories} />}
  </section>;
}

export default function Trends({ api, categories, revision }) {
  const [weeks, setWeeks] = useState('8');
  const [endDate, setEndDate] = useState(vietnamDate);
  const [selected, setSelected] = useState(null);
  const state = useLoad((signal) => api('/trends/weekly', { query: { weeks, endDate }, signal }),
    [api, weeks, endDate, revision]);
  const data = state.data;
  const active = data?.weeks.find((week) => week.weekStart === selected);
  const peak = data?.weeks.reduce((highest, week) => (
    week.totalSpent > (highest?.totalSpent ?? 0) ? week : highest
  ), null);
  const series = data ? categorySeries(categories, data.weeks) : [];
  const partial = data?.weeks.some((week) => week.isPartial);
  function select(start) {
    setSelected(start);
  }
  return <div className="stack">
    <section className="panel stack" aria-labelledby="trends-title">
      <div className="section-title">
        <h2 id="trends-title">Chi tiêu theo tuần</h2>
        <div className="trends-controls">
          <label>Số tuần<select value={weeks} onChange={(e) => { setWeeks(e.target.value); setSelected(null); }}>
            {Array.from({ length: 12 }, (_, i) => <option key={i + 1}>{i + 1}</option>)}
          </select></label>
          <label>Đến ngày<input type="date" value={endDate} max={vietnamDate()} onChange={(e) => {
            if (e.target.value) { setEndDate(e.target.value); setSelected(null); }
          }} /></label>
        </div>
      </div>
      {state.loading && <Loading />}
      <Notice>{state.error?.message}</Notice>
      {data && <>
        <Chart weeks={data.weeks} series={series} select={select} />
        {partial && <p className="muted">Màu nhạt đánh dấu tuần chưa đủ bảy ngày. Trung bình dựa trên các tuần đã đủ.</p>}
        <dl className="trends-totals">
          <div><dt>Trung bình mỗi tuần</dt><dd>{money(data.averagePerWeek)}</dd></div>
          <div><dt>Tuần chi cao nhất</dt><dd>{peak ? money(peak.totalSpent) : 'Chưa có khoản chi'}</dd>
            {peak && <small>{calendarLabel(peak.weekStart)} – {calendarLabel(peak.weekEnd)}</small>}</div>
        </dl>
        {!peak && <p className="empty">Chưa có khoản chi trong khoảng đã chọn.</p>}
        <div className="trends-scroll" role="region" aria-label="Số liệu chi theo tuần" tabIndex={0}>
          <table className="trends-table">
            <caption className="sr-only">Tổng chi và cơ cấu danh mục của từng tuần</caption>
            <thead><tr><th scope="col">Tuần</th><th scope="col">Tổng chi</th>
              {series.map(({ id, name }) => <th key={id} scope="col">{name}</th>)}</tr></thead>
            <tbody>{data.weeks.map((week) => (
              <tr key={week.weekStart} className={week.isPartial ? 'trends-partial' : undefined}>
                <th scope="row"><button className="button quiet" type="button"
                  aria-pressed={week.weekStart === selected} onClick={() => select(week.weekStart)}>
                  {calendarLabel(week.weekStart)} – {calendarLabel(week.weekEnd)}
                </button>{week.isPartial && <small>
                  {week.weekEnd >= vietnamDate() ? 'Tuần này (chưa đủ)' : 'Tuần chưa đủ'}
                </small>}</th>
                <td>{money(week.totalSpent)}</td>
                {series.map(({ id }) => <td key={id}>{money(week.byCategory[id] ?? 0)}</td>)}
              </tr>
            ))}</tbody>
          </table>
        </div>
      </>}
    </section>
    {active && <WeeklyExpenses week={active} endDate={endDate} api={api} categories={categories} revision={revision} />}
  </div>;
}
