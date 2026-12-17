import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Bell, CalendarDays, ChartColumnIncreasing, History, LayoutDashboard, LogOut, Menu, Plus, Settings as SettingsIcon, Wallet, WifiOff, ArrowDownLeft, ChevronRight, X } from 'lucide-react';
import Auth, { Logo } from './Auth.jsx';
import { Budget, Income, Inbox, Settings } from './Accounts.jsx';
import { ConfirmDelete, DailyReminderBanner, Dashboard, ExpenseDialog, Ledger } from './Ledger.jsx';
import Job from './Job.jsx';
import QuickInput from './QuickInput.jsx';
import Queue, { useQueue } from './Queue.jsx';
import { expensePath, makeApi } from './services/api.js';
import { apiUrl, logout, readSession } from './services/auth.js';
import { Loading, Notice, defaults, monthTitle, useLoad, vietnamPeriod } from './ui.jsx';

const Trends = lazy(() => import('./Trends.jsx'));
const trendsPath = '/xu-huong';
const nav = [
  ['/', 'Tổng quan', LayoutDashboard],
  ['/lich-su', 'Giao dịch', History],
  [trendsPath, 'Xu hướng', ChartColumnIncreasing],
  ['/thu-nhap', 'Thu nhập', ArrowDownLeft],
  ['/ngan-sach', 'Ngân sách', Wallet],
  ['/thong-bao', 'Thông báo', Bell],
  ['/cai-dat', 'Cài đặt', SettingsIcon],
];
const jobLabels = { text: 'Nhập nhanh', receipt: 'Hóa đơn', voice: 'Ghi âm' };
const jobIdPattern = /^\/jobs\/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})$/i;

function readJobs(key) {
  try {
    const rows = JSON.parse(localStorage.getItem(key));
    return Array.isArray(rows) ? rows.filter((item) => jobIdPattern.test('/jobs/' + item.id)) : [];
  } catch {
    return [];
  }
}

function NavigationLinks({ route, navigate, items = nav }) {
  return items.map(([path, label, Icon]) => <a key={path} href={path} aria-current={route === path ? 'page' : undefined}
        onClick={(event) => {
          if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
          event.preventDefault();
          navigate(path);
        }}><Icon size={19} aria-hidden="true" />{label}</a>);
}

function Navigation({ route, navigate, signOut }) {
  return <>
    <Logo />
    <nav aria-label="Điều hướng FinMate">
      <NavigationLinks route={route} navigate={navigate} />
    </nav>
    <button className="button sign-out" onClick={signOut}><LogOut size={18} aria-hidden="true" />Đăng xuất</button>
  </>;
}

export default function App() {
  const [session, setSession] = useState(undefined);
  const [sessionNotice, setSessionNotice] = useState(null);
  const ending = useRef(false);
  useEffect(() => {
    let active = true;
    readSession().then((current) => active && setSession(current ? { sub: current.sub } : null))
      .catch(() => active && setSession(null));
    return () => { active = false; };
  }, []);

  const end = useCallback((message, home = false, error = true) => {
    if (ending.current) return;
    ending.current = true;
    setSession(undefined);
    setSessionNotice(message ? { message, error } : null);
    if (home) history.replaceState({}, '', '/');
    logout().catch(() => {}).finally(() => {
      ending.current = false;
      setSession(null);
    });
  }, []);

  if (session === undefined) return <main className="auth-page"><Loading>Đang mở FinMate AI…</Loading></main>;
  if (!session) return <Auth onSession={(value) => { setSessionNotice(null); setSession({ sub: value.sub }); }} sessionNotice={sessionNotice} />;
  return <Workspace key={session.sub} session={session} end={end} />;
}

function Workspace({ session, end }) {
  const [route, setRoute] = useState(location.pathname);
  const [month, setMonth] = useState(vietnamPeriod);
  const [revision, setRevision] = useState(0);
  const [online, setOnline] = useState(navigator.onLine);
  const [message, setMessage] = useState('');
  const [dialog, setDialog] = useState(null);
  const owner = apiUrl + '|' + session.sub;
  const jobStorage = 'finmate-v5-jobs:' + owner;
  const [recentJobs, setJobs] = useState(() => readJobs(jobStorage));
  const mobile = useRef(null);
  const menuButton = useRef(null);
  const heading = useRef(null);
  const focusNext = useRef(false);
  const api = useMemo(() => makeApi(session.sub, () => end('Phiên đăng nhập đã hết hạn. Hãy đăng nhập lại.')), [session.sub, end]);
  const categoryState = useLoad((signal) => api('/categories', { signal }), [api, revision, online]);
  const [lastCategories, rememberCategories] = useState(defaults);
  useEffect(() => {
    if (categoryState.data) rememberCategories(categoryState.data.categories);
  }, [categoryState.data]);
  const categories = categoryState.data?.categories || lastCategories;

  useEffect(() => {
    const connectivity = () => {
      setOnline(navigator.onLine);
      if (navigator.onLine) setRevision((value) => value + 1);
    };
    const pop = () => setRoute(location.pathname);
    window.addEventListener('online', connectivity);
    window.addEventListener('offline', connectivity);
    window.addEventListener('popstate', pop);
    return () => {
      window.removeEventListener('online', connectivity);
      window.removeEventListener('offline', connectivity);
      window.removeEventListener('popstate', pop);
    };
  }, []);

  useEffect(() => {
    if (focusNext.current) {
      heading.current?.focus();
      focusNext.current = false;
    }
  }, [route]);

  const navigate = useCallback((next) => {
    mobile.current?.close();
    if (location.pathname === next) return;
    history.pushState({}, '', next);
    focusNext.current = true;
    setRoute(next);
    window.scrollTo(0, 0);
  }, []);

  const saved = useCallback((detail, period, refresh = true) => {
    setMessage(detail);
    if (period) setMonth(period);
    if (refresh) setRevision((number) => number + 1);
  }, []);

  const onJob = useCallback((id, kind, poll, open = true) => {
    if (!jobIdPattern.test('/jobs/' + id)) throw new Error('Mã bản nháp trả về không hợp lệ.');
    const item = { id, kind, ...(poll ? { until: Date.now() + 60000 } : {}) };
    const next = [item, ...readJobs(jobStorage).filter((entry) => entry.id !== id)].slice(0, 12);
    try {
      localStorage.setItem(jobStorage, JSON.stringify(next));
    } catch {
      // Vẫn xem được bản nháp trong phiên hiện tại.
    }
    setJobs(next);
    if (open) navigate('/jobs/' + id);
  }, [jobStorage, navigate]);

  const queue = useQueue(owner, api, online, onJob, saved);
  const jobId = route.match(jobIdPattern)?.[1];
  const title = jobId ? 'Xem trước khoản chi' : nav.find(([path]) => path === route)?.[1] || 'Không tìm thấy trang';
  const home = route === '/';
  const signOut = () => end('', true);

  const views = {
    '/': <Dashboard api={api} month={month} categories={categories} revision={revision} navigate={navigate} openBudget={() => setDialog({ type: 'budget' })} />,
    [trendsPath]: <Suspense fallback={<Loading />}><Trends api={api} categories={categories} revision={revision} /></Suspense>,
    '/lich-su': <Ledger api={api} month={month} revision={revision} categories={categories}
      add={() => setDialog({ type: 'expense' })} edit={(row) => setDialog({ type: 'expense', row })}
      remove={(row) => setDialog({ type: 'delete', row })} />,
    '/thu-nhap': <Income api={api} month={month} revision={revision} saved={saved} submitManual={(data) => queue.submit('income', data)} />,
    '/ngan-sach': <Budget key={month} api={api} month={month} categories={categories} saved={saved} />,
    '/thong-bao': <Inbox api={api} revision={revision} saved={saved} />,
    '/cai-dat': <Settings api={api} month={month} categories={categories} revision={revision} saved={saved}
      onPasswordChanged={() => end('Đã đổi mật khẩu. Hãy đăng nhập lại bằng mật khẩu mới.', true, false)} onDeleted={() => {
      const finalize = () => end('Đã tiếp nhận yêu cầu xóa tài khoản.', true);
      queue.clear().catch(() => {}).finally(() => {
        try { localStorage.removeItem(jobStorage); } finally { finalize(); }
      });
    }} />,
  };

  return <div className="workspace">
    <aside className="sidebar"><Navigation route={route} navigate={navigate} signOut={signOut} /></aside>
    <header className="mobile-header">
      <Logo />
      <div className="flex items-center gap-1">
        <button className="icon-button" onClick={() => navigate('/thong-bao')} aria-label="Thông báo"><Bell size={21} /></button>
        <button className="icon-button" ref={menuButton} onClick={() => mobile.current.showModal()} aria-label="Mở menu"><Menu size={23} /></button>
      </div>
    </header>
    <dialog className="mobile-menu" ref={mobile} aria-label="Menu FinMate" onClick={(event) => {
      if (event.target === mobile.current) {
        const bounds = mobile.current.getBoundingClientRect();
        if (event.clientX > bounds.right) mobile.current.close();
      }
    }} onClose={() => {
      if (!focusNext.current) menuButton.current?.focus();
    }}>
      <button className="icon-button menu-close" aria-label="Đóng menu" onClick={() => mobile.current.close()}><X size={22} /></button>
      <Navigation route={route} navigate={navigate} signOut={signOut} />
    </dialog>
    <main className="main-content" id="noi-dung">
      <header className="page-heading">
        <h1 ref={heading} tabIndex={-1}>{title}</h1>
        <div className="page-actions">
          {!jobId && route !== trendsPath && <label className="period-input"><CalendarDays size={19} aria-hidden="true" />
            <span aria-hidden="true">{monthTitle(month)}</span>
            <input aria-label="Tháng giao dịch" type="month" value={month}
              onClick={(event) => {
                try { event.currentTarget.showPicker?.(); } catch { /* Dùng trình chọn mặc định. */ }
              }}
              onChange={(event) => event.target.value && setMonth(event.target.value)} />
          </label>}
          {home && <button className="button primary" onClick={() => setDialog({ type: 'expense' })}><Plus size={17} />Thêm khoản chi</button>}
        </div>
      </header>
      {!online && <div className="offline" role="status"><WifiOff size={17} />Đang ngoại tuyến. Có thể lưu bản nháp văn bản và nhập tay.</div>}
      {message && <div className="workspace-message"><Notice error={false}>{message}</Notice>
        <button className="icon-button" onClick={() => setMessage('')} aria-label="Đóng thông báo"><X size={17} /></button>
      </div>}
      <Queue queue={queue} online={online} />
      {home && recentJobs.length > 0 && <section className="panel recent-jobs">
        <h2>Bản nháp AI gần đây</h2>
        <div>{recentJobs.slice(0, 4).map((entry) => <button key={entry.id} className="button soft"
          onClick={() => navigate('/jobs/' + entry.id)}>{jobLabels[entry.kind]}<ChevronRight size={16} /></button>)}</div>
      </section>}
      {jobId ? <Job key={jobId} api={api} id={jobId} record={recentJobs.find((entry) => entry.id === jobId)}
        categories={categories} navigate={navigate} done={(detail, period) => { saved(detail, period); navigate('/'); }} />
        : views[route] || <button className="button soft" onClick={() => navigate('/')}>Về tổng quan</button>}
    </main>
    <QuickInput api={api} submitText={(text) => queue.submit('text', { text })} onJob={onJob}
      online={online} blocked={queue.working} route={route}
      reminder={home && online && <DailyReminderBanner api={api} revision={revision} />} bottomNavigation={
        <nav className="mobile-bottom-nav" aria-label="Điều hướng dưới đáy">
          <NavigationLinks route={route} navigate={navigate} items={nav.slice(0, 3)} />
        </nav>
      } />
    {dialog?.type === 'expense' && <ExpenseDialog api={api} row={dialog.row} categories={categories} saved={saved}
      submitManual={(data) => queue.submit('expense', data)} onClose={() => setDialog(null)} />}
    {dialog?.type === 'budget' && <Budget api={api} month={month} categories={categories} modal saved={saved} onClose={() => setDialog(null)} />}
    {dialog?.type === 'delete' && <ConfirmDelete title="Xóa khoản chi?" description={dialog.row.merchant}
      onClose={() => setDialog(null)} action={() => api(expensePath(dialog.row.sk), {
        method: 'DELETE', query: { version: dialog.row.version },
      })} done={() => { setDialog(null); saved('Đã xóa khoản chi.'); }} />}
  </div>;
}
