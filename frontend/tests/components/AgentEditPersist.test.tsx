import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import AgentEdit from '@/screens/build/AgentEdit';
import { renderWithRouter } from '../test-utils';

vi.mock('@/api/agents', () => ({
  getAgent: vi.fn(),
  listAgentVersions: vi.fn(),
  getAgentVersion: vi.fn(),
  listAgentToolGrants: vi.fn(),
  createAgent: vi.fn(),
  createAgentVersion: vi.fn(),
  putAgentToolGrants: vi.fn(),
  updateAgent: vi.fn(),
  validateAgentVersion: vi.fn(),
  publishAgentVersion: vi.fn(),
  activateAgent: vi.fn(),
  deleteAgent: vi.fn(),
}));

vi.mock('@/api/modelProfiles', () => ({
  listLLMProfiles: vi.fn(),
}));

vi.mock('@/api/mcp', async () => {
  const actual = await vi.importActual<typeof import('@/api/mcp')>('@/api/mcp');
  return {
    ...actual,
    listMCPTools: vi.fn(),
    listMCPServers: vi.fn(),
  };
});

import {
  createAgent,
  createAgentVersion,
  deleteAgent,
  getAgent,
  getAgentVersion,
  listAgentToolGrants,
  listAgentVersions,
  putAgentToolGrants,
  updateAgent,
  validateAgentVersion,
} from '@/api/agents';
import { listLLMProfiles } from '@/api/modelProfiles';
import { ApiError } from '@/api/client';
import { listMCPServers, listMCPTools } from '@/api/mcp';

const llmProfile = {
  id: 'llm-1',
  code: 'llm-1',
  name: 'Test LLM',
  provider: 'OPENAI_COMPATIBLE',
  model: 'gpt-test',
  base_url: 'https://llm.test/v1',
  credential_secret_id: null,
  parameters: null,
  request_timeout_ms: null,
  status: null,
  created_at: '2026-10-23T00:00:00Z',
  updated_at: '2026-10-23T00:00:00Z',
  lock_version: 1,
};

const savedAgent = {
  id: 'agt-saved',
  code: 'saved-agent',
  name: 'Saved Agent',
  description: null,
  status: 'DRAFT' as const,
  current_version_id: null,
  owner_id: 'user-1',
  visibility: 'PRIVATE' as const,
  created_at: '2026-10-23T00:00:00Z',
  created_by: 'user-1',
  updated_at: '2026-10-23T00:00:00Z',
  updated_by: 'user-1',
  lock_version: 1,
};

const savedVersion = {
  id: 'ver-1',
  agent_id: 'agt-saved',
  version_no: 1,
  status: 'DRAFT' as const,
  system_instruction: 'plan safely',
  llm_profile_id: 'llm-1',
  request_schema_version: '1.0',
  plan_schema_version: '1.0',
  selection_settings: {
    auto_select_threshold: 0.82,
    confirmation_threshold: 0.6,
    max_candidates: 5,
  },
  planning_settings: {},
  response_settings: {},
  validation_status: 'VALID' as const,
  validation_report: { valid: true, errors: [] },
  content_hash: 'a'.repeat(64),
  change_summary: 'initial',
  published_at: null,
  published_by: null,
  deprecated_at: null,
  deprecated_by: null,
  created_at: '2026-10-23T00:00:00Z',
  created_by: null,
};

async function mockCatalog() {
  vi.mocked(listLLMProfiles).mockResolvedValue({
    items: [llmProfile],
    page: 1,
    page_size: 100,
    total: 1,
    has_next: false,
  });
  vi.mocked(listMCPTools).mockResolvedValue({
    items: [],
    page: 1,
    page_size: 100,
    total: 0,
    has_next: false,
  });
  vi.mocked(listMCPServers).mockResolvedValue({
    items: [],
    page: 1,
    page_size: 100,
    total: 0,
    has_next: false,
  });
}

function fillNewAgentForm(name: string, instructions: string) {
  const textboxes = screen.getAllByRole('textbox');
  const nameInput = textboxes.find(el => el.tagName === 'INPUT') as HTMLInputElement;
  fireEvent.change(nameInput, { target: { value: name } });
  const textareas = textboxes.filter(el => el.tagName === 'TEXTAREA');
  // Description then Instructions — last textarea is instructions.
  fireEvent.change(textareas[textareas.length - 1], { target: { value: instructions } });
}

describe('AgentEdit persist / validate safety', () => {
  beforeEach(async () => {
    vi.resetAllMocks();
    await mockCatalog();
  });

  it('shows Korean guidance while persisting original visibility and selection codes', async () => {
    vi.mocked(createAgent).mockResolvedValue(savedAgent);
    vi.mocked(createAgentVersion).mockResolvedValue(savedVersion);
    vi.mocked(putAgentToolGrants).mockResolvedValue({ items: [] });

    renderWithRouter(<AgentEdit />, {
      path: '/agents/:agentId/versions/:versionId/edit',
      route: '/agents/new/versions/new/edit',
    });

    await waitFor(() => {
      expect(screen.getByText('2. 에이전트 업무 지시문')).toBeInTheDocument();
      expect(screen.getByText(/역할, 사용할 도구의 범위/)).toBeInTheDocument();
      expect(screen.getByRole('button', { name: '게시·활성화' })).toBeInTheDocument();
    });

    fillNewAgentForm('조회 전용 도우미', '허용된 MCP 도구로 정보를 조회합니다.');
    const visibilitySelect = screen.getByDisplayValue('비공개 (나만 보기)') as HTMLSelectElement;
    fireEvent.change(visibilitySelect, { target: { value: 'RESTRICTED' } });
    expect(visibilitySelect.value).toBe('RESTRICTED');
    fireEvent.click(screen.getAllByRole('button', { name: '초안 저장' })[0]);

    await waitFor(() => {
      expect(createAgent).toHaveBeenCalledWith(expect.objectContaining({
        name: '조회 전용 도우미',
        visibility: 'RESTRICTED',
      }));
      expect(createAgentVersion).toHaveBeenCalledWith('agt-saved', expect.objectContaining({
        system_instruction: '허용된 MCP 도구로 정보를 조회합니다.',
        selection_settings: {
          auto_select_threshold: 0.82,
          confirmation_threshold: 0.60,
          max_candidates: 5,
        },
      }));
      expect(putAgentToolGrants).toHaveBeenCalled();
    });
  });

  it('does not validate a previous version while the form is dirty', async () => {
    vi.mocked(getAgent).mockResolvedValue(savedAgent);
    vi.mocked(listAgentVersions).mockResolvedValue({
      items: [savedVersion],
      page: 1,
      page_size: 50,
      total: 1,
      has_next: false,
    });
    vi.mocked(getAgentVersion).mockResolvedValue(savedVersion);
    vi.mocked(listAgentToolGrants).mockResolvedValue({ items: [] });

    renderWithRouter(<AgentEdit />, {
      path: '/agents/:agentId/versions/:versionId/edit',
      route: '/agents/agt-saved/versions/ver-1/edit',
    });

    await waitFor(() => {
      expect(screen.getByDisplayValue('Saved Agent')).toBeInTheDocument();
      expect(screen.getByDisplayValue('plan safely')).toBeInTheDocument();
    });

    fireEvent.change(screen.getByDisplayValue('plan safely'), {
      target: { value: 'changed instructions' },
    });
    fireEvent.click(screen.getByRole('button', { name: '검증' }));

    await waitFor(() => {
      expect(screen.getByText(/저장되지 않은 변경사항이 있습니다/)).toBeInTheDocument();
    });
    expect(validateAgentVersion).not.toHaveBeenCalled();
    expect(screen.queryByText(/검증 통과/)).not.toBeInTheDocument();
  });

  it('reuses in-memory Agent after version create failure (no duplicate create)', async () => {
    const created = {
      ...savedAgent,
      id: 'agt-partial',
      name: 'Partial Agent',
      code: 'partial-agent',
    };
    vi.mocked(createAgent).mockResolvedValue(created);
    vi.mocked(updateAgent).mockResolvedValue({ ...created, lock_version: 2 });
    vi.mocked(createAgentVersion)
      .mockRejectedValueOnce(new Error('version failed'))
      .mockResolvedValueOnce({ ...savedVersion, id: 'ver-2', agent_id: 'agt-partial' });
    vi.mocked(putAgentToolGrants).mockResolvedValue({ items: [] });

    renderWithRouter(<AgentEdit />, {
      path: '/agents/:agentId/versions/:versionId/edit',
      route: '/agents/new/versions/new/edit',
    });

    await waitFor(() => {
      expect(screen.getByText(/새 에이전트 · 초안/)).toBeInTheDocument();
    });

    fillNewAgentForm('Partial Agent', 'instructions here');
    fireEvent.click(screen.getAllByRole('button', { name: '초안 저장' })[0]);

    await waitFor(() => {
      expect(createAgent).toHaveBeenCalledTimes(1);
      expect(createAgentVersion).toHaveBeenCalledTimes(1);
      expect(screen.getByText(/version failed/i)).toBeInTheDocument();
    });

    fireEvent.click(screen.getAllByRole('button', { name: '초안 저장' })[0]);

    await waitFor(() => {
      expect(createAgent).toHaveBeenCalledTimes(1);
      expect(updateAgent).toHaveBeenCalled();
      expect(createAgentVersion).toHaveBeenCalledTimes(2);
      expect(putAgentToolGrants).toHaveBeenCalled();
    });
  });

  it('soft-deletes partially created Agent when canceling local New Agent', async () => {
    const created = {
      ...savedAgent,
      id: 'agt-orphan',
      name: 'Orphan Agent',
      code: 'orphan-agent',
    };
    vi.mocked(createAgent).mockResolvedValue(created);
    vi.mocked(createAgentVersion).mockRejectedValue(new Error('version failed'));
    vi.mocked(deleteAgent).mockResolvedValue(undefined);

    const { router } = renderWithRouter(<AgentEdit />, {
      path: '/agents/:agentId/versions/:versionId/edit',
      route: '/agents/new/versions/new/edit',
    });

    await waitFor(() => {
      expect(screen.getByText(/새 에이전트 · 초안/)).toBeInTheDocument();
    });

    fillNewAgentForm('Orphan Agent', 'orphan instructions');
    fireEvent.click(screen.getAllByRole('button', { name: '초안 저장' })[0]);

    await waitFor(() => {
      expect(createAgent).toHaveBeenCalledTimes(1);
      expect(screen.getByText(/version failed/i)).toBeInTheDocument();
    });

    fireEvent.click(screen.getAllByRole('button', { name: '취소' })[0]);

    await waitFor(() => {
      expect(deleteAgent).toHaveBeenCalledWith('agt-orphan');
      expect(router.state.location.pathname).toBe('/agents');
    });
  });

  it('keeps the editor open when cancel soft-delete fails so the user can retry', async () => {
    const created = {
      ...savedAgent,
      id: 'agt-stuck',
      name: 'Stuck Agent',
      code: 'stuck-agent',
    };
    vi.mocked(createAgent).mockResolvedValue(created);
    vi.mocked(createAgentVersion).mockRejectedValue(new Error('version failed'));
    vi.mocked(deleteAgent).mockRejectedValue(new Error('delete failed'));

    const { router } = renderWithRouter(<AgentEdit />, {
      path: '/agents/:agentId/versions/:versionId/edit',
      route: '/agents/new/versions/new/edit',
    });

    await waitFor(() => {
      expect(screen.getByText(/새 에이전트 · 초안/)).toBeInTheDocument();
    });

    fillNewAgentForm('Stuck Agent', 'stuck instructions');
    fireEvent.click(screen.getAllByRole('button', { name: '초안 저장' })[0]);

    await waitFor(() => {
      expect(createAgent).toHaveBeenCalledTimes(1);
      expect(screen.getByText(/version failed/i)).toBeInTheDocument();
    });

    fireEvent.click(screen.getAllByRole('button', { name: '취소' })[0]);

    await waitFor(() => {
      expect(deleteAgent).toHaveBeenCalledWith('agt-stuck');
      expect(screen.getByText(/delete failed/i)).toBeInTheDocument();
    });
    expect(router.state.location.pathname).toBe('/agents/new/versions/new/edit');
    expect(screen.getByText(/새 에이전트 · 초안/)).toBeInTheDocument();
  });
});


describe('AgentEdit duplicate version guards', () => {
  beforeEach(async () => {
    vi.resetAllMocks();
    await mockCatalog();
  });

  it('blocks overlapping save and publish actions and sends the latest-version guard', async () => {
    let release!: (value: typeof savedAgent) => void;
    vi.mocked(createAgent).mockImplementation(() => new Promise(resolve => { release = resolve; }));
    vi.mocked(createAgentVersion).mockResolvedValue({
      ...savedVersion, system_instruction: 'plan safely', change_summary: null,
    });
    vi.mocked(putAgentToolGrants).mockResolvedValue({ items: [] });

    renderWithRouter(<AgentEdit />, {
      path: '/agents/:agentId/versions/:versionId/edit',
      route: '/agents/new/versions/new/edit',
    });
    await waitFor(() => expect(screen.getByText(/새 에이전트 · 초안/)).toBeInTheDocument());
    fillNewAgentForm('Saved Agent', 'plan safely');
    fireEvent.click(screen.getAllByRole('button', { name: '초안 저장' })[0]);
    await waitFor(() => expect(createAgent).toHaveBeenCalledTimes(1));
    expect(screen.getByRole('button', { name: '게시·활성화' })).toBeDisabled();
    for (const button of screen.getAllByRole('button', { name: '초안 저장' })) {
      expect(button).toBeDisabled();
      fireEvent.click(button);
    }
    fireEvent.click(screen.getByRole('button', { name: '게시·활성화' }));
    release(savedAgent);
    await waitFor(() => expect(putAgentToolGrants).toHaveBeenCalledTimes(1));
    expect(createAgent).toHaveBeenCalledTimes(1);
    expect(createAgentVersion).toHaveBeenCalledTimes(1);
    expect(createAgentVersion).toHaveBeenCalledWith('agt-saved', expect.objectContaining({
      expected_latest_version_no: 0,
    }));
  });

  it('does not write an unchanged saved draft', async () => {
    vi.mocked(getAgent).mockResolvedValue(savedAgent);
    vi.mocked(listAgentVersions).mockResolvedValue({
      items: [savedVersion], page: 1, page_size: 50, total: 1, has_next: false,
    });
    vi.mocked(getAgentVersion).mockResolvedValue(savedVersion);
    vi.mocked(listAgentToolGrants).mockResolvedValue({ items: [] });
    renderWithRouter(<AgentEdit />, {
      path: '/agents/:agentId/versions/:versionId/edit',
      route: '/agents/agt-saved/versions/ver-1/edit',
    });
    await waitFor(() => expect(screen.getByDisplayValue('plan safely')).toBeInTheDocument());
    fireEvent.click(screen.getAllByRole('button', { name: '초안 저장' })[0]);
    await waitFor(() => expect(screen.getAllByRole('button', { name: '초안 저장' })[0]).toBeEnabled());
    expect(updateAgent).not.toHaveBeenCalled();
    expect(createAgentVersion).not.toHaveBeenCalled();
    expect(putAgentToolGrants).not.toHaveBeenCalled();
  });

  it('does not automatically retry a stale version creation', async () => {
    vi.mocked(getAgent).mockResolvedValue(savedAgent);
    vi.mocked(updateAgent).mockResolvedValue({ ...savedAgent, lock_version: 2 });
    vi.mocked(listAgentVersions).mockResolvedValue({
      items: [savedVersion], page: 1, page_size: 50, total: 1, has_next: false,
    });
    vi.mocked(getAgentVersion).mockResolvedValue(savedVersion);
    vi.mocked(listAgentToolGrants).mockResolvedValue({ items: [] });
    vi.mocked(createAgentVersion).mockRejectedValue(new ApiError({
      status: 409, code: 'RESOURCE_VERSION_CONFLICT', message: 'stale',
    }));
    renderWithRouter(<AgentEdit />, {
      path: '/agents/:agentId/versions/:versionId/edit',
      route: '/agents/agt-saved/versions/ver-1/edit',
    });
    await waitFor(() => expect(screen.getByDisplayValue('plan safely')).toBeInTheDocument());
    fireEvent.change(screen.getByDisplayValue('plan safely'), {
      target: { value: 'updated instructions' },
    });
    fireEvent.click(screen.getAllByRole('button', { name: '초안 저장' })[0]);
    await waitFor(() => expect(screen.getByText(/최신 에이전트와 버전 목록/)).toBeInTheDocument());
    expect(createAgentVersion).toHaveBeenCalledTimes(1);
    expect(createAgentVersion).toHaveBeenCalledWith('agt-saved', expect.objectContaining({
      expected_latest_version_no: 1, source_version_id: 'ver-1',
    }));
    expect(putAgentToolGrants).not.toHaveBeenCalled();
    expect(listAgentVersions).toHaveBeenCalledTimes(1);
  });

  it('retries a failed grant write on the known created version', async () => {
    vi.mocked(createAgent).mockResolvedValue(savedAgent);
    vi.mocked(updateAgent).mockResolvedValue({ ...savedAgent, lock_version: 2 });
    vi.mocked(createAgentVersion).mockResolvedValue({
      ...savedVersion, system_instruction: 'plan safely', change_summary: null,
    });
    vi.mocked(putAgentToolGrants)
      .mockRejectedValueOnce(new Error('grant write failed'))
      .mockResolvedValueOnce({ items: [] });
    renderWithRouter(<AgentEdit />, {
      path: '/agents/:agentId/versions/:versionId/edit',
      route: '/agents/new/versions/new/edit',
    });
    await waitFor(() => expect(screen.getByText(/새 에이전트 · 초안/)).toBeInTheDocument());
    fillNewAgentForm('Saved Agent', 'plan safely');
    fireEvent.click(screen.getAllByRole('button', { name: '초안 저장' })[0]);
    await waitFor(() => expect(screen.getByText(/grant write failed/)).toBeInTheDocument());
    fireEvent.click(screen.getAllByRole('button', { name: '초안 저장' })[0]);
    await waitFor(() => expect(putAgentToolGrants).toHaveBeenCalledTimes(2));
    expect(createAgent).toHaveBeenCalledTimes(1);
    expect(createAgentVersion).toHaveBeenCalledTimes(1);
    expect(putAgentToolGrants).toHaveBeenLastCalledWith('agt-saved', 'ver-1', { items: [] });
  });
});
