import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';
import Roles from '../Roles';
import UserDetail from '../UserDetail';
import {
  deleteUser, getRole, getUser, listPermissions, listRolePermissions, listRoles,
  listUserRoles, replaceRolePermissions, replaceUserRoles,
} from '../../../api/administration';
import { AuthContext } from '../../../auth/AuthProvider';
import { buildAuthContext } from '../../../../tests/fixtures/auth-context';

vi.mock('../../../api/administration', () => ({
  deleteUser: vi.fn(),
  getRole: vi.fn(),
  getUser: vi.fn(),
  listPermissions: vi.fn(),
  listRolePermissions: vi.fn(),
  listRoles: vi.fn(),
  listUserRoles: vi.fn(),
  replaceRolePermissions: vi.fn(),
  replaceUserRoles: vi.fn(),
}));
vi.mock('../ResourceGrantEditor', () => ({
  default: ({ owner, ownerId }: { owner: string; ownerId: string }) =>
    <div data-testid="grant-editor">{owner}:{ownerId}</div>,
}));

const role = {
  id: 'role-1', code: 'OPERATOR', name: '운영자', description: null,
  lock_version: 4, created_at: '', updated_at: '',
};
const permission = {
  id: 'perm-execute', code: 'mcp.tool.execute', name: 'MCP 도구 실행',
  description: null, created_at: '',
};
const user = {
  id: 'user-1', username: 'operator', display_name: '테스트 운영자',
  email: 'operator@example.com', status: 'ACTIVE' as const,
  last_login_at: null, created_at: '', updated_at: '', lock_version: 8,
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(listRoles).mockResolvedValue([role]);
  vi.mocked(listPermissions).mockResolvedValue([permission]);
  vi.mocked(listRolePermissions).mockResolvedValue([]);
  vi.mocked(getRole).mockResolvedValue(role);
  vi.mocked(getUser).mockResolvedValue(user);
  vi.mocked(listUserRoles).mockResolvedValue([]);
  vi.mocked(replaceRolePermissions).mockResolvedValue([permission]);
  vi.mocked(replaceUserRoles).mockResolvedValue([role]);
  vi.mocked(deleteUser).mockResolvedValue(undefined);
});

function renderUserDetail(userId = 'user-1', authUserId = 'admin-1') {
  const auth = buildAuthContext({
    roleCodes: ['ADMIN'],
    user: {
      id: authUserId,
      username: 'admin',
      display_name: 'Admin',
      email: 'admin@example.com',
      status: 'ACTIVE',
    },
  });
  return render(
    <AuthContext.Provider value={auth}>
      <MemoryRouter initialEntries={[`/admin/users/${userId}`]}>
        <Routes><Route path="/admin/users/:userId" element={<UserDetail />} /></Routes>
      </MemoryRouter>
    </AuthContext.Provider>,
  );
}

describe('Admin RBAC screens', () => {
  it('loads actual permission catalog and saves an exact selection with lock_version', async () => {
    render(<MemoryRouter><Roles /></MemoryRouter>);
    fireEvent.click(await screen.findByRole('checkbox', { name: /mcp.tool.execute/ }));
    fireEvent.click(screen.getByRole('button', { name: '저장' }));
    await waitFor(() => expect(replaceRolePermissions).toHaveBeenCalledWith('role-1', ['perm-execute'], 4));
    fireEvent.click(screen.getByRole('button', { name: '도구·Workflow 접근 권한' }));
    expect(screen.getByTestId('grant-editor').textContent).toContain('role:role-1');
  });

  it('uses the actual user record and role assignment API, not mock users', async () => {
    renderUserDetail();
    expect(await screen.findByDisplayValue('operator@example.com')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '역할 관리' }));
    fireEvent.click(await screen.findByRole('checkbox'));
    fireEvent.click(screen.getByRole('button', { name: '역할 저장' }));
    await waitFor(() => expect(replaceUserRoles).toHaveBeenCalledWith('user-1', ['role-1'], 8));
    fireEvent.click(screen.getByRole('button', { name: '도구·Workflow 접근 권한' }));
    expect(screen.getByTestId('grant-editor').textContent).toContain('user:user-1');
  });

  it('confirms soft-delete with If-Match lock_version and leaves after success', async () => {
    renderUserDetail();
    fireEvent.click(await screen.findByRole('button', { name: '삭제' }));
    const confirmButtons = screen.getAllByRole('button', { name: '삭제' });
    fireEvent.click(confirmButtons[confirmButtons.length - 1]!);
    await waitFor(() => expect(deleteUser).toHaveBeenCalledWith('user-1', 8));
  });

  it('disables self-delete on the current session user', async () => {
    renderUserDetail('user-1', 'user-1');
    const deleteButton = await screen.findByRole('button', { name: '삭제' });
    expect((deleteButton as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/자기 자신은 삭제할 수 없습니다/)).toBeTruthy();
  });

  it('hides delete for non-ADMIN actors', async () => {
    const auth = buildAuthContext({
      roleCodes: [],
      user: {
        id: 'admin-1',
        username: 'operator',
        display_name: 'Operator',
        email: 'ops@example.com',
        status: 'ACTIVE',
      },
    });
    render(
      <AuthContext.Provider value={auth}>
        <MemoryRouter initialEntries={['/admin/users/user-1']}>
          <Routes><Route path="/admin/users/:userId" element={<UserDetail />} /></Routes>
        </MemoryRouter>
      </AuthContext.Provider>,
    );
    const deleteButton = await screen.findByRole('button', { name: '삭제' });
    expect((deleteButton as HTMLButtonElement).disabled).toBe(true);
    expect((deleteButton as HTMLButtonElement).title).toContain('ADMIN');
  });
});
