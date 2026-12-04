/** Korean guidance helpers for OPS-USER-01 user soft-delete UX. */

import { isApiError, type ApiError } from '../../api/client';

export type UserDeleteDependency = {
  dependency?: string;
  count?: number;
};

const DEPENDENCY_LABELS: Record<string, string> = {
  AGENT: '소유 Agent',
  WORKFLOW: '소유 Workflow',
  SCHEDULE: '예약(Schedule)',
  ACTIVE_EXECUTION: '진행 중 실행',
  ACTIVE_ADMIN: 'ACTIVE 관리자',
};

export function formatDependencySummary(details: unknown[]): string {
  const parts: string[] = [];
  for (const raw of details) {
    if (!raw || typeof raw !== 'object') continue;
    const item = raw as UserDeleteDependency;
    if (!item.dependency) continue;
    const label = DEPENDENCY_LABELS[item.dependency] ?? item.dependency;
    const count = typeof item.count === 'number' ? item.count : undefined;
    parts.push(count == null ? label : `${label} ${count}건`);
  }
  return parts.join(', ');
}

export function formatUserDeleteError(error: unknown, fallback = '사용자 삭제에 실패했습니다.'): string {
  if (!isApiError(error)) {
    return error instanceof Error ? error.message : fallback;
  }
  const apiError = error as ApiError;
  switch (apiError.code) {
    case 'USER_SELF_DELETE_FORBIDDEN':
      return '자기 자신은 삭제할 수 없습니다. 다른 관리자 계정으로 삭제하세요.';
    case 'USER_LAST_ADMIN_PROTECTED':
      return '마지막 ACTIVE 관리자 계정은 삭제할 수 없습니다. 다른 ACTIVE 관리자를 먼저 지정하세요.';
    case 'USER_HAS_DEPENDENCIES': {
      const summary = formatDependencySummary(apiError.details);
      return summary
        ? `운영 의존성이 있어 삭제할 수 없습니다 (${summary}). 의존 자원을 이전하거나 정리한 뒤 다시 시도하세요.`
        : '운영 의존성이 있어 삭제할 수 없습니다. 소유 Agent/Workflow·예약·진행 중 실행을 정리한 뒤 다시 시도하세요.';
    }
    case 'RESOURCE_VERSION_CONFLICT':
      return '다른 작업으로 사용자 정보가 변경되었습니다. 최신 내용을 다시 불러온 뒤 삭제하세요.';
    case 'NOT_FOUND':
      return '사용자를 찾을 수 없습니다. 이미 삭제되었을 수 있습니다.';
    default:
      if (apiError.status === 403) {
        return '사용자 삭제 권한이 없습니다. 관리자에게 문의하세요.';
      }
      if (apiError.status === 401) {
        return '세션이 만료되었습니다. 다시 로그인한 뒤 시도하세요.';
      }
      return apiError.message || fallback;
  }
}

export function isSelfUser(targetUserId: string | undefined, currentUserId: string | undefined): boolean {
  return Boolean(targetUserId && currentUserId && targetUserId === currentUserId);
}
