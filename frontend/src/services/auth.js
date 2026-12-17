import { Amplify } from 'aws-amplify';
import { cognitoUserPoolsTokenProvider } from 'aws-amplify/auth/cognito';
import { sessionStorage } from 'aws-amplify/utils';
import {
  confirmResetPassword, confirmSignUp, fetchAuthSession, resendSignUpCode, resetPassword, signIn, signOut, signUp,
  updatePassword,
} from 'aws-amplify/auth';

const pool = import.meta.env.VITE_V5_USER_POOL_ID;
const client = import.meta.env.VITE_V5_USER_POOL_CLIENT_ID;
export const apiUrl = (import.meta.env.VITE_V5_API_URL || '').replace(/\/+$/, '');
export const configured = Boolean(pool && client && apiUrl);

if (configured) {
  Amplify.configure({ Auth: { Cognito: { userPoolId: pool, userPoolClientId: client, loginWith: { email: true } } } });
  cognitoUserPoolsTokenProvider.setKeyValueStorage(sessionStorage);
}

export async function readSession() {
  if (!configured) return null;
  const token = (await fetchAuthSession()).tokens?.idToken;
  return token?.payload.sub ? { sub: token.payload.sub, email: token.payload.email, jwt: token.toString() } : null;
}

export const register = (email, password) => signUp({
  username: email, password, options: { userAttributes: { email } },
});
export const verify = (email, code) => confirmSignUp({ username: email, confirmationCode: code });
export const resend = (email) => resendSignUpCode({ username: email });
export const login = (email, password) => signIn({ username: email, password });
export const logout = () => signOut();

const recoveryResponses = new Set([
  'UserNotFoundException', 'UserNotConfirmedException', 'InvalidParameterException', 'NotAuthorizedException',
]);

export async function sendPasswordResetCode(email) {
  try {
    await resetPassword({ username: email });
  } catch (error) {
    if (!recoveryResponses.has(error.name)) throw error;
  }
}

export const resetWithCode = (email, code, newPassword) => confirmResetPassword({
  username: email, confirmationCode: code, newPassword,
});
export const changePassword = (oldPassword, newPassword) => updatePassword({ oldPassword, newPassword });

export const passwordRequirements = 'Mật khẩu mới cần ít nhất 8 ký tự, có chữ thường và chữ số.';

export function newPasswordError(password, repeated) {
  if (password.length < 8 || !/[a-z]/.test(password) || !/[0-9]/.test(password)) return passwordRequirements;
  return password === repeated ? '' : 'Mật khẩu nhập lại chưa khớp.';
}

export const passwordErrors = {
  InvalidPasswordException: passwordRequirements,
  PasswordHistoryPolicyViolationException: 'Hãy chọn mật khẩu mới khác mật khẩu đã dùng gần đây.',
  LimitExceededException: 'Bạn đã yêu cầu quá nhiều lần. Hãy thử lại sau.',
  TooManyRequestsException: 'Bạn thao tác quá nhanh. Hãy thử lại sau.',
};
