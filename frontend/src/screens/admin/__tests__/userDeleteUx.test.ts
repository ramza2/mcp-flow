import { describe, expect, it } from 'vitest';
import { ApiError } from '../../../api/client';
import {
  formatDependencySummary,
  formatUserDeleteError,
  isSelfUser,
} from '../userDeleteUx';

describe('userDeleteUx', () => {
  it('summarizes dependency kinds and counts in Korean', () => {
    expect(
      formatDependencySummary([
        { dependency: 'AGENT', count: 2 },
        { dependency: 'ACTIVE_EXECUTION', count: 1 },
      ]),
    ).toBe('소유 Agent 2건, 진행 중 실행 1건');
  });

  it('maps stable delete error codes to Korean guidance', () => {
    expect(
      formatUserDeleteError(
        new ApiError({
          status: 409,
          code: 'USER_SELF_DELETE_FORBIDDEN',
          message: 'Users cannot delete their own account.',
        }),
      ),
    ).toMatch(/자기 자신/);

    expect(
      formatUserDeleteError(
        new ApiError({
          status: 409,
          code: 'USER_LAST_ADMIN_PROTECTED',
          message: 'Cannot delete the last ACTIVE ADMIN user.',
        }),
      ),
    ).toMatch(/마지막 ACTIVE 관리자/);

    expect(
      formatUserDeleteError(
        new ApiError({
          status: 409,
          code: 'USER_HAS_DEPENDENCIES',
          message: 'blocked',
          details: [{ dependency: 'SCHEDULE', count: 3 }],
        }),
      ),
    ).toMatch(/예약\(Schedule\) 3건/);

    expect(
      formatUserDeleteError(
        new ApiError({
          status: 409,
          code: 'RESOURCE_VERSION_CONFLICT',
          message: 'conflict',
        }),
      ),
    ).toMatch(/다시 불러온/);
  });

  it('detects self-delete targets', () => {
    expect(isSelfUser('a', 'a')).toBe(true);
    expect(isSelfUser('a', 'b')).toBe(false);
    expect(isSelfUser(undefined, 'a')).toBe(false);
  });
});
