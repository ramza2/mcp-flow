import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import ResourceGrantEditor from '../ResourceGrantEditor';
import { listMCPTools } from '../../../api/mcp';
import { listWorkflows } from '../../../api/workflows';
import {
  createResourceGrant,
  deleteResourceGrant,
  listResourceGrants,
} from '../../../api/administration';

vi.mock('../../../api/mcp', () => ({ listMCPTools: vi.fn() }));
vi.mock('../../../api/workflows', () => ({ listWorkflows: vi.fn() }));
vi.mock('../../../api/administration', () => ({
  createResourceGrant: vi.fn(),
  deleteResourceGrant: vi.fn(),
  listResourceGrants: vi.fn(),
}));

const toolGrant = {
  id: 'grant-1', user_id: 'user-1', role_id: null,
  resource_type: 'MCP_TOOL' as const, resource_id: 'tool-1', created_at: '',
};

const userWorkflowGrant = {
  id: 'grant-wf-user-1', user_id: 'user-1', role_id: null,
  resource_type: 'WORKFLOW' as const, resource_id: 'wf-private', created_at: '',
};

const roleWorkflowGrant = {
  id: 'grant-wf-role-1', user_id: null, role_id: 'role-1',
  resource_type: 'WORKFLOW' as const, resource_id: 'wf-private', created_at: '',
};

const userAgentGrant = {
  id: 'grant-agent-user-1', user_id: 'user-1', role_id: null,
  resource_type: 'AGENT' as const, resource_id: 'agent-1', created_at: '',
};

const roleAgentGrant = {
  id: 'grant-agent-role-1', user_id: null, role_id: 'role-1',
  resource_type: 'AGENT' as const, resource_id: 'agent-1', created_at: '',
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(listResourceGrants).mockResolvedValue([userAgentGrant]);
  vi.mocked(listMCPTools).mockResolvedValue({
    items: [
      { id: 'tool-1', remote_name: 'notion_list_pages', display_name: 'Notion 페이지 목록', status: 'ACTIVE' },
      { id: 'tool-2', remote_name: 'unpublished', display_name: '미공개 도구', status: 'DISCOVERED' },
    ],
    page: 1, page_size: 100, total: 2, has_next: false,
  } as Awaited<ReturnType<typeof listMCPTools>>);
  vi.mocked(listWorkflows).mockResolvedValue({
    items: [
      {
        id: 'wf-private',
        code: 'private_flow',
        name: '비공개 결재',
        description: null,
        status: 'ACTIVE',
        current_version_id: null,
        owner_id: 'owner-1',
        visibility: 'PRIVATE',
        created_at: '',
        created_by: null,
        updated_at: '',
        updated_by: null,
        lock_version: 1,
      },
      {
        id: 'wf-internal',
        code: 'internal_flow',
        name: '내부 보고',
        description: null,
        status: 'DRAFT',
        current_version_id: null,
        owner_id: 'owner-2',
        visibility: 'INTERNAL',
        created_at: '',
        created_by: null,
        updated_at: '',
        updated_by: null,
        lock_version: 1,
      },
    ],
    page: 1, page_size: 100, total: 2, has_next: false,
  });
  vi.mocked(createResourceGrant).mockResolvedValue(toolGrant);
  vi.mocked(deleteResourceGrant).mockResolvedValue(undefined);
});

describe('ResourceGrantEditor', () => {
  it('offers only active MCP tools and creates an exact MCP_TOOL grant', async () => {
    vi.mocked(listResourceGrants)
      .mockResolvedValueOnce([userAgentGrant])
      .mockResolvedValueOnce([userAgentGrant, toolGrant]);
    render(<ResourceGrantEditor owner="user" ownerId="user-1" />);
    const select = await screen.findByRole('combobox', { name: '권한을 부여할 MCP 도구' });
    expect(screen.getByRole('option', { name: /Notion 페이지 목록/ })).toBeTruthy();
    expect(screen.queryByRole('option', { name: /미공개 도구/ })).toBeNull();

    fireEvent.change(select, { target: { value: 'tool-1' } });
    fireEvent.click(screen.getByRole('button', { name: '도구 접근 권한 부여' }));
    await waitFor(() => expect(createResourceGrant).toHaveBeenCalledWith('user', 'user-1', 'MCP_TOOL', 'tool-1'));
    expect(await screen.findByText('도구 접근 권한을 부여했습니다.')).toBeTruthy();
    expect(screen.getByText('직접 부여한 MCP 도구 (1개)')).toBeTruthy();
    expect(screen.getByText('직접 부여한 Workflow (0개)')).toBeTruthy();
  });

  it('requires an explicit confirmation to revoke a tool grant', async () => {
    vi.mocked(listResourceGrants)
      .mockResolvedValueOnce([toolGrant, userAgentGrant])
      .mockResolvedValueOnce([userAgentGrant]);
    render(<ResourceGrantEditor owner="user" ownerId="user-1" />);
    fireEvent.click(await screen.findByRole('button', { name: 'MCP 도구 권한 해제 tool-1' }));
    expect(deleteResourceGrant).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '해제 확인' }));
    await waitFor(() => expect(deleteResourceGrant).toHaveBeenCalledWith('user', 'user-1', 'grant-1'));
  });

  it('creates a user WORKFLOW grant and reloads the assigned list', async () => {
    vi.mocked(createResourceGrant).mockResolvedValue(userWorkflowGrant);
    vi.mocked(listResourceGrants)
      .mockResolvedValueOnce([userAgentGrant, toolGrant])
      .mockResolvedValueOnce([userAgentGrant, toolGrant, userWorkflowGrant]);

    render(<ResourceGrantEditor owner="user" ownerId="user-1" />);
    const select = await screen.findByRole('combobox', { name: '권한을 부여할 Workflow' });
    fireEvent.change(select, { target: { value: 'wf-private' } });
    fireEvent.click(screen.getByRole('button', { name: 'Workflow 접근 권한 부여' }));

    await waitFor(() => expect(createResourceGrant).toHaveBeenCalledWith('user', 'user-1', 'WORKFLOW', 'wf-private'));
    expect(await screen.findByText('Workflow 접근 권한을 부여했습니다.')).toBeTruthy();
    expect(await screen.findByText('직접 부여한 Workflow (1개)')).toBeTruthy();
    expect(screen.getByText('비공개 결재')).toBeTruthy();
    expect(screen.getByText(/비공개 \(나만 보기\)/)).toBeTruthy();
    expect(screen.getByText('직접 부여한 MCP 도구 (1개)')).toBeTruthy();
    expect(vi.mocked(listResourceGrants).mock.calls.length).toBeGreaterThanOrEqual(2);
    expect(vi.mocked(listResourceGrants).mock.calls.every(([owner, ownerId]) => owner === 'user' && ownerId === 'user-1')).toBe(true);
  });

  it('paginates workflows, shows PRIVATE rows, and creates a role WORKFLOW grant', async () => {
    vi.mocked(listWorkflows)
      .mockResolvedValueOnce({
        items: [{
          id: 'wf-private',
          code: 'private_flow',
          name: '비공개 결재',
          description: null,
          status: 'ACTIVE',
          current_version_id: null,
          owner_id: 'owner-1',
          visibility: 'PRIVATE',
          created_at: '',
          created_by: null,
          updated_at: '',
          updated_by: null,
          lock_version: 1,
        }],
        page: 1, page_size: 100, total: 2, has_next: true,
      })
      .mockResolvedValueOnce({
        items: [{
          id: 'wf-internal',
          code: 'internal_flow',
          name: '내부 보고',
          description: null,
          status: 'DRAFT',
          current_version_id: null,
          owner_id: 'owner-2',
          visibility: 'INTERNAL',
          created_at: '',
          created_by: null,
          updated_at: '',
          updated_by: null,
          lock_version: 1,
        }],
        page: 2, page_size: 100, total: 2, has_next: false,
      });
    vi.mocked(createResourceGrant).mockResolvedValue(roleWorkflowGrant);
    vi.mocked(listResourceGrants)
      .mockResolvedValueOnce([roleAgentGrant])
      .mockResolvedValueOnce([roleAgentGrant, roleWorkflowGrant]);

    render(<ResourceGrantEditor owner="role" ownerId="role-1" />);
    const select = await screen.findByRole('combobox', { name: '권한을 부여할 Workflow' });
    expect(screen.getByRole('option', { name: /비공개 결재/ })).toBeTruthy();
    expect(screen.getByRole('option', { name: /비공개 \(나만 보기\)/ })).toBeTruthy();
    expect(screen.getByRole('option', { name: /내부 보고/ })).toBeTruthy();
    expect(screen.getByRole('option', { name: /wf-private/ })).toBeTruthy();
    expect(listWorkflows).toHaveBeenCalledWith(expect.objectContaining({ page: 1, page_size: 100 }));
    expect(listWorkflows).toHaveBeenCalledWith(expect.objectContaining({ page: 2, page_size: 100 }));

    fireEvent.change(select, { target: { value: 'wf-private' } });
    fireEvent.click(screen.getByRole('button', { name: 'Workflow 접근 권한 부여' }));
    await waitFor(() => expect(createResourceGrant).toHaveBeenCalledWith('role', 'role-1', 'WORKFLOW', 'wf-private'));
    expect(await screen.findByText('Workflow 접근 권한을 부여했습니다.')).toBeTruthy();
    expect(await screen.findByText('비공개 결재')).toBeTruthy();
    expect(screen.getByText(/비공개 \(나만 보기\)/)).toBeTruthy();
    expect(roleWorkflowGrant.user_id).toBeNull();
    expect(roleWorkflowGrant.role_id).toBe('role-1');
    expect(vi.mocked(listResourceGrants).mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it('requires explicit confirmation to revoke a role WORKFLOW grant', async () => {
    vi.mocked(listResourceGrants)
      .mockResolvedValueOnce([roleWorkflowGrant, roleAgentGrant])
      .mockResolvedValueOnce([roleAgentGrant]);

    render(<ResourceGrantEditor owner="role" ownerId="role-1" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Workflow 권한 해제 wf-private' }));
    expect(deleteResourceGrant).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '해제 확인' }));
    await waitFor(() => expect(deleteResourceGrant).toHaveBeenCalledWith('role', 'role-1', 'grant-wf-role-1'));
    expect(await screen.findByText('Workflow 접근 권한을 해제했습니다.')).toBeTruthy();
    expect(screen.getByText('직접 부여한 Workflow (0개)')).toBeTruthy();
    expect(createResourceGrant).not.toHaveBeenCalled();
  });

  it('hides already granted workflows and leaves unrelated grants untouched', async () => {
    vi.mocked(listResourceGrants).mockResolvedValue([userAgentGrant, userWorkflowGrant, toolGrant]);
    render(<ResourceGrantEditor owner="user" ownerId="user-1" />);
    await screen.findByRole('combobox', { name: '권한을 부여할 Workflow' });
    expect(screen.queryByRole('option', { name: /비공개 결재/ })).toBeNull();
    expect(screen.getByRole('option', { name: /내부 보고/ })).toBeTruthy();
    expect(screen.getByText('직접 부여한 Workflow (1개)')).toBeTruthy();
    expect(screen.getByText('직접 부여한 MCP 도구 (1개)')).toBeTruthy();
    expect(createResourceGrant).not.toHaveBeenCalled();
    expect(deleteResourceGrant).not.toHaveBeenCalled();
  });

  it('requires confirmation to revoke a user workflow grant and surfaces 409 create failures', async () => {
    vi.mocked(listResourceGrants)
      .mockResolvedValueOnce([userWorkflowGrant, userAgentGrant, toolGrant])
      .mockResolvedValueOnce([userAgentGrant, toolGrant]);
    render(<ResourceGrantEditor owner="user" ownerId="user-1" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Workflow 권한 해제 wf-private' }));
    expect(deleteResourceGrant).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '해제 확인' }));
    await waitFor(() => expect(deleteResourceGrant).toHaveBeenCalledWith('user', 'user-1', 'grant-wf-user-1'));
    expect(screen.getByText('직접 부여한 MCP 도구 (1개)')).toBeTruthy();

    const conflict = Object.assign(new Error('이미 부여된 권한입니다.'), { status: 409, code: 'CONFLICT', name: 'ApiError' });
    vi.mocked(createResourceGrant).mockRejectedValueOnce(conflict);
    fireEvent.change(screen.getByRole('combobox', { name: '권한을 부여할 Workflow' }), { target: { value: 'wf-internal' } });
    fireEvent.click(screen.getByRole('button', { name: 'Workflow 접근 권한 부여' }));
    expect(await screen.findByText(/권한 부여 실패: 이미 부여된 권한입니다/)).toBeTruthy();
  });

  it('does not invent workflow options when the list API returns 403', async () => {
    const forbidden = Object.assign(new Error('권한이 없습니다.'), { status: 403, code: 'FORBIDDEN', name: 'ApiError' });
    vi.mocked(listWorkflows).mockRejectedValue(forbidden);
    render(<ResourceGrantEditor owner="user" ownerId="user-1" />);
    expect(await screen.findByText(/Workflow 목록을 불러오지 못했습니다/)).toBeTruthy();
    expect(screen.getByRole('combobox', { name: '권한을 부여할 Workflow' })).toBeDisabled();
    expect(screen.queryByRole('option', { name: /비공개 결재/ })).toBeNull();
    expect(createResourceGrant).not.toHaveBeenCalled();
  });
});
