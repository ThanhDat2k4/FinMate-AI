import { useEffect, useRef, useState } from 'react';
import { ArrowRight, Coins } from 'lucide-react';
import {
  configured, login, newPasswordError, passwordErrors, passwordRequirements, readSession, register, resend,
  resetWithCode, sendPasswordResetCode, verify,
} from './services/auth.js';
import { Notice } from './ui.jsx';

const authMessages = {
  ...passwordErrors,
  NotAuthorizedException: 'Email hoặc mật khẩu chưa đúng.',
  UsernameExistsException: 'Email này đã được đăng ký.',
  UserNotFoundException: 'Email hoặc mật khẩu chưa đúng.',
  CodeMismatchException: 'Mã xác nhận chưa đúng.',
  ExpiredCodeException: 'Mã đã hết hạn. Hãy gửi lại mã.',
};
const recoveryNotice = 'Nếu email đủ điều kiện khôi phục, mã xác nhận sẽ được gửi đến hộp thư.';
const recoveryErrors = {
  CodeMismatchException: 'Mã đặt lại mật khẩu chưa đúng.',
  ExpiredCodeException: 'Mã đặt lại mật khẩu đã hết hạn. Hãy gửi lại mã.',
  UserNotFoundException: 'Mã đặt lại mật khẩu chưa đúng.',
  NotAuthorizedException: 'Mã đặt lại mật khẩu chưa đúng.',
};

export function Logo() {
  return <div className="brand"><span className="brand-icon"><Coins size={21} /></span><strong>FinMate <span>AI</span></strong></div>;
}

export default function Auth({ onSession, sessionNotice }) {
  const [screen, setScreen] = useState('login');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [repeatedPassword, setRepeatedPassword] = useState('');
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [info, setInfo] = useState('');
  const heading = useRef(null);
  useEffect(() => { heading.current?.focus(); }, [screen]);
  const title = {
    login: 'Đăng nhập', register: 'Tạo tài khoản', verify: 'Xác nhận email',
    recover: 'Quên mật khẩu', reset: 'Đặt lại mật khẩu',
  }[screen];
  const recovery = screen === 'recover' || screen === 'reset';
  const address = email.trim().toLowerCase();

  function change(next) {
    setScreen(next);
    setError('');
    setInfo('');
    setCode('');
    setPassword('');
    setRepeatedPassword('');
  }

  async function run(action) {
    if (busy || !configured) return;
    setBusy(true);
    setError('');
    setInfo('');
    try {
      await action();
    } catch (issue) {
      if (!recovery && issue.name === 'UserNotConfirmedException') change('verify');
      else setError((screen === 'reset' && recoveryErrors[issue.name]) || authMessages[issue.name]
        || 'Không thực hiện được yêu cầu. Kiểm tra kết nối và thử lại.');
    } finally {
      setBusy(false);
    }
  }

  function submit(event) {
    event.preventDefault();
    run(async () => {
      if (screen === 'recover') {
        await sendPasswordResetCode(address);
        change('reset');
        setInfo(recoveryNotice);
      } else if (screen === 'reset') {
        const validation = newPasswordError(password, repeatedPassword);
        if (validation) { setError(validation); return; }
        await resetWithCode(address, code.trim(), password);
        change('login');
        setInfo('Đã đặt lại mật khẩu. Hãy đăng nhập bằng mật khẩu mới.');
      } else if (screen === 'register') {
        const result = await register(address, password);
        change(result.isSignUpComplete ? 'login' : 'verify');
      } else if (screen === 'verify') {
        await verify(address, code.trim());
        change('login');
        setInfo('Email đã được xác nhận. Bạn có thể đăng nhập.');
      } else {
        const result = await login(address, password);
        if (result.nextStep.signInStep === 'CONFIRM_SIGN_UP') {
          change('verify');
          return;
        }
        if (result.nextStep.signInStep === 'RESET_PASSWORD') {
          change('recover');
          return;
        }
        const session = result.isSignedIn ? await readSession() : null;
        if (session) onSession(session);
        else setError('Phiên chưa sẵn sàng. Hãy kiểm tra yêu cầu xác thực của tài khoản.');
      }
    });
  }

  return <main className="auth-page">
    <section className="panel auth-card">
      <Logo />
      <h1 ref={heading} tabIndex={-1}>{title}</h1>
      <Notice>{!configured ? 'Cần cấu hình API và Cognito v5 để đăng nhập.' : error || (screen === 'login' && sessionNotice?.error ? sessionNotice.message : '')}</Notice>
      <Notice error={false}>{info || (screen === 'login' && !error && !sessionNotice?.error ? sessionNotice?.message : '')}</Notice>
      <form className="stack" onSubmit={submit}>
        <fieldset className="stack" disabled={busy}>
          <label>Email<input type="email" autoComplete="email" value={email} readOnly={screen === 'reset'}
            onChange={(e) => setEmail(e.target.value)} required /></label>
          {(screen === 'verify' || screen === 'reset') && <label>Mã xác nhận<input autoComplete="one-time-code"
            inputMode="numeric" pattern="[0-9]{6}" maxLength={6} required value={code} onChange={(e) => setCode(e.target.value)} /></label>}
          {!recovery && screen !== 'verify' && <label>Mật khẩu<input type="password" minLength={8}
            autoComplete={screen === 'login' ? 'current-password' : 'new-password'} value={password}
            onChange={(e) => setPassword(e.target.value)} required /></label>}
          {screen === 'reset' && <>
            <label>Mật khẩu mới<input type="password" autoComplete="new-password" aria-describedby="reset-password-rules"
              value={password} onChange={(e) => setPassword(e.target.value)} required /></label>
            <p id="reset-password-rules" className="muted text-sm">{passwordRequirements}</p>
            <label>Nhập lại mật khẩu mới<input type="password" autoComplete="new-password"
              value={repeatedPassword} onChange={(e) => setRepeatedPassword(e.target.value)} required /></label>
          </>}
        </fieldset>
        <button className="button primary justify-between" disabled={busy || !configured}>
          {busy ? 'Đang xử lý…' : screen === 'recover' ? 'Gửi mã đặt lại' : title}<ArrowRight size={17} />
        </button>
      </form>
      <div className="auth-actions">
        {screen === 'login' ? <>
          <button className="button quiet" onClick={() => change('register')} disabled={busy}>Tạo tài khoản</button>
          <a className="button quiet" href="#quen-mat-khau" aria-disabled={busy} onClick={(event) => {
            event.preventDefault();
            if (!busy) change('recover');
          }}>Quên mật khẩu?</a>
        </>
          : <button className="button quiet" onClick={() => change('login')} disabled={busy}>Quay lại đăng nhập</button>}
        {screen === 'verify' && <button className="button quiet" disabled={busy || !configured || !address} onClick={() => run(async () => {
          await resend(address);
          setInfo('Đã gửi lại mã xác nhận.');
        })}>Gửi lại mã</button>}
        {screen === 'reset' && <>
          <button className="button quiet" onClick={() => change('recover')} disabled={busy}>Đổi email</button>
          <button className="button quiet" disabled={busy || !configured} onClick={() => run(async () => {
            await sendPasswordResetCode(address);
            setCode('');
            setInfo(recoveryNotice);
          })}>Gửi lại mã</button>
        </>}
      </div>
    </section>
  </main>;
}
