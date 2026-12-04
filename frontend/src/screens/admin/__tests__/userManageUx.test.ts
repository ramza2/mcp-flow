import { describe, expect, it } from 'vitest';
import { ApiError } from '../../../api/client';
import {
  formatUserManageError,
  USER_DELETE_CONFIRM_HINT,
  userDeleteConfirmDescription,
  validatePasswordPair,
} from '../userManageUx';

describe('userManageUx', () => {
  it('keeps delete copy free of false email-reuse bans', () => {
    expect(USER_DELETE_CONFIRM_HINT).toMatch(/계정명/);
    expect(USER_DELETE_CONFIRM_HINT).not.toMatch(/이메일/);
    expect(userDeleteConfirmDescription('홍길동', 'hong')).toContain('@hong');
    expect(userDeleteConfirmDescription('홍길동', 'hong')).not.toMatch(/이메일은 재사용/);
  });

  it('validates password confirmation and length', () => {
    expect(validatePasswordPair('', '', { required: false })).toBeNull();
    expect(validatePasswordPair('', '', { required: true })).toMatch(/비밀번호를 입력/);
    expect(validatePasswordPair('short', 'short', { required: true })).toMatch(/8자/);
    expect(
      validatePasswordPair('correct-horse', 'different', { required: true }),
    ).toMatch(/일치하지 않습니다/);
    expect(
      validatePasswordPair('correct-horse', 'correct-horse', { required: true }),
    ).toBeNull();
  });

  it('maps manage API errors to Korean guidance', () => {
    expect(
      formatUserManageError(
        new ApiError({
          status: 409,
          code: 'RESOURCE_CONFLICT',
          message: 'username is already in use.',
        }),
      ),
    ).toMatch(/이미 사용 중인 아이디/);

    expect(
      formatUserManageError(
        new ApiError({
          status: 403,
          code: 'FORBIDDEN',
          message: 'Administrator access requires Role ADMIN.',
        }),
      ),
    ).toMatch(/권한이 없습니다/);

    expect(
      formatUserManageError(
        new ApiError({
          status: 409,
          code: 'RESOURCE_VERSION_CONFLICT',
          message: 'conflict',
        }),
      ),
    ).toMatch(/다시 불러온/);

    expect(
      formatUserManageError(
        new ApiError({
          status: 422,
          code: 'VALIDATION_ERROR',
          message: 'invalid',
        }),
      ),
    ).toMatch(/입력값을 확인/);
  });
});
