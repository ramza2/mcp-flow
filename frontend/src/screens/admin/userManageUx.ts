/** Korean guidance helpers for OPS-USER-02 user create / update / password UX. */

import { isApiError, type ApiError } from '../../api/client';
import { formatUserDeleteError } from './userDeleteUx';

export const USER_DELETE_CONFIRM_HINT =
  '세션과 직접 권한이 회수되며, 실행·승인·감사 이력은 보존됩니다. 계정명(아이디)은 재사용할 수 없습니다.';

export function userDeleteConfirmDescription(
  displayName: string,
  username: string,
): string {
  return `${displayName}(@${username}) 사용자를 삭제합니다. ${USER_DELETE_CONFIRM_HINT}`;
}

const MIN_PASSWORD_LENGTH = 8;
const MAX_PASSWORD_LENGTH = 1024;

export function validatePasswordPair(
  password: string,
  confirm: string,
  options: { required: boolean },
): string | null {
  const value = password;
  if (!options.required && !value && !confirm) return null;
  if (!value) return '비밀번호를 입력하세요.';
  if (value.length < MIN_PASSWORD_LENGTH) {
    return `비밀번호는 ${MIN_PASSWORD_LENGTH}자 이상이어야 합니다.`;
  }
  if (value.length > MAX_PASSWORD_LENGTH) {
    return `비밀번호는 ${MAX_PASSWORD_LENGTH}자 이하여야 합니다.`;
  }
  if (value !== confirm) return '비밀번호 확인이 일치하지 않습니다.';
  return null;
}

export function formatUserManageError(
  error: unknown,
  fallback = '사용자 요청을 처리하지 못했습니다.',
): string {
  if (!isApiError(error)) {
    return error instanceof Error ? error.message : fallback;
  }
  const apiError = error as ApiError;
  switch (apiError.code) {
    case 'RESOURCE_CONFLICT':
      return '이미 사용 중인 아이디입니다. 다른 아이디를 입력하세요.';
    case 'RESOURCE_VERSION_CONFLICT':
      return '다른 작업으로 사용자 정보가 변경되었습니다. 최신 내용을 다시 불러온 뒤 시도하세요.';
    case 'USER_LAST_ADMIN_PROTECTED':
      return '마지막 ACTIVE 관리자 계정은 비활성화하거나 관리자 역할을 회수할 수 없습니다.';
    case 'VALIDATION_ERROR':
      return '입력값을 확인하세요. 필수 항목·형식·비밀번호 길이를 점검해 주세요.';
    case 'NOT_FOUND':
      return '사용자를 찾을 수 없습니다. 이미 삭제되었을 수 있습니다.';
    default:
      if (apiError.status === 403) {
        return '사용자 관리 권한이 없습니다. 관리자에게 문의하세요.';
      }
      if (apiError.status === 401) {
        return '세션이 만료되었습니다. 다시 로그인한 뒤 시도하세요.';
      }
      if (apiError.status === 422) {
        return '입력값을 확인하세요. 필수 항목·형식·비밀번호 길이를 점검해 주세요.';
      }
      return apiError.message || fallback;
  }
}

/** Prefer delete-specific messages when the call was a delete. */
export function formatUserActionError(
  error: unknown,
  kind: 'delete' | 'manage',
  fallback?: string,
): string {
  if (kind === 'delete') return formatUserDeleteError(error, fallback);
  return formatUserManageError(error, fallback);
}
