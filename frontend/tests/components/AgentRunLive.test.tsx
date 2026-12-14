// @vitest-environment jsdom

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import AgentRunLive from '@/screens/work/AgentRunLive';
import { renderWithRouter } from '../test-utils';

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
  submit: vi.fn(),
  analyze: vi.fn(),
  latest: vi.fn(),
  getSelection: vi.fn(),
  select: vi.fn(),
  progress: vi.fn(),
  build: vi.fn(),
  generate: vi.fn(),
  validate: vi.fn(),
  respond: vi.fn(),
  createExecution: vi.fn(),
  listExecutions: vi.fn(),
  chatResult: vi.fn(),
  getExecution: vi.fn(),
  listExecutionSteps: vi.fn(),
}));

vi.mock('@/api/agentRun', () => ({
  listRunnableAgents: mocks.list,
  submitAgentRun: mocks.submit,
  analyzeAgentRun: mocks.analyze,
  getConversationLatestAgentRun: mocks.latest,
  getAgentRunSelection: mocks.getSelection,
  selectToolForAgentRun: mocks.select,
  getAgentRunProgress: mocks.progress,
  buildAgentRunParameters: mocks.build,
  generateAgentRunPlan: mocks.generate,
  validateAgentRunPlan: mocks.validate,
  respondToAgentRunClarification: mocks.respond,
  createAgentRunExecution: mocks.createExecution,
  getAgentRunChatResult: mocks.chatResult,
}));

vi.mock('@/api/executions', () => ({
  listExecutions: mocks.listExecutions,
  getExecution: mocks.getExecution,
  listExecutionSteps: mocks.listExecutionSteps,
}));

const sseMocks = vi.hoisted(() => ({
  onEvent: null as null | ((message: {
    sseId: string;
    envelope: { event_type: string; event_id: string; execution_id: string; step_execution_id: null; payload: Record<string, never>; payload_version: number; occurred_at: string };
  }) => void),
  available: false,
}));

vi.mock('@/api/executionEvents', () => ({
  isEventSourceAvailable: () => sseMocks.available,
  openExecutionEventsStream: (options: { onEvent: typeof sseMocks.onEvent }) => {
    sseMocks.onEvent = options.onEvent;
    return {
      close: () => {
        sseMocks.onEvent = null;
      },
    };
  },
}));

const conversationId = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const requestId = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
const agentId = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc';
const toolVersionId = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee';
const executionId = '99999999-9999-4999-8999-999999999999';

function row(status: string, structured: object | null = null) {
  return {
    id: requestId,
    conversation_id: conversationId,
    agent_version_id: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
    status,
    raw_request_text: '문서를 검색해줘',
    structured_request: structured,
    rejection_code: null,
    created_at: '2026-10-23T10:00:00Z',
    analyzed_at: status === 'RECEIVED' ? null : '2026-10-23T10:00:01Z',
  };
}

function selection(decision: 'AUTO_SELECT' | 'NO_MATCH' = 'AUTO_SELECT') {
  return {
    id: 'ffffffff-ffff-4fff-8fff-ffffffffffff',
    decision,
    selected_tool_version_id: decision === 'AUTO_SELECT' ? toolVersionId : null,
    selected_tool_name: decision === 'AUTO_SELECT' ? '날씨 조회' : null,
    confidence: decision === 'AUTO_SELECT' ? 0.92 : null,
    reason_summary: null,
    created_at: '2026-10-23T10:00:02Z',
  };
}

function stage(status: string, overrides: Record<string, unknown> = {}) {
  return {
    request: row(status, { intent: 'Find documents', required_capabilities: ['document.lookup'] }),
    parameter_build: null,
    plan: null,
    validation: null,
    open_clarification: null,
    safe_auto_execute: false,
    ...overrides,
  };
}

function renderLive(path = '/run') {
  return renderWithRouter(<AgentRunLive />, {
    route: path, path: '/run',
    routes: [
      { path: '/run', element: <AgentRunLive /> },
      { path: '/run/:conversationId', element: <AgentRunLive /> },
      { path: '/executions', element: <div>실제 실행 목록</div> },
      { path: '/executions/:executionId', element: <div>실제 실행 상세</div> },
    ],
  });
}

describe('AgentRunLive — chat phase 1', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    sseMocks.available = false;
    sseMocks.onEvent = null;
    mocks.list.mockResolvedValue({
      items: [{ id: agentId, agent_version_id: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd', name: '실제 Agent', description: null, version_no: 2 }],
    });
    mocks.submit.mockResolvedValue(row('RECEIVED'));
    mocks.listExecutions.mockResolvedValue({ items: [], page: 1, page_size: 1, total: 0 });
    mocks.createExecution.mockResolvedValue({
      id: executionId, status: 'CREATED', source_type: 'AGENT_REQUEST', trigger_type: 'USER',
      agent_request_id: requestId, agent_version_id: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
      plan_hash: 'a'.repeat(64), requested_at: '2026-10-23T10:05:00Z', step_count: 1,
    });
    mocks.chatResult.mockResolvedValue({
      agent_request_id: requestId,
      execution_id: executionId,
      execution_status: 'SUCCEEDED',
      available: true,
      unavailable_reason: null,
      tool_name: 'GET /pets',
      display_items: [
        { name: 'Alpha', status: 'available' },
        { name: 'Beta', status: 'pending' },
      ],
      summary_text: 'GET /pets 결과 2건을 가져왔습니다.',
      truncated: false,
      steps: [
        { step_key: 'tool_1', status: 'SUCCEEDED', tool_name: 'GET /pets' },
      ],
    });
    mocks.listExecutionSteps.mockResolvedValue({
      items: [
        {
          id: 'step-1',
          execution_id: executionId,
          step_key: 'tool_1',
          step_type: 'TOOL',
          parent_step_id: null,
          sequence_hint: 0,
          mcp_tool_version_id: toolVersionId,
          iteration_no: null,
          status: 'SUCCEEDED',
          attempt_count: 1,
          condition_result: null,
          ready_at: null,
          started_at: null,
          finished_at: null,
          error_code: null,
          error_category: null,
          duration_ms: null,
        },
      ],
    });
    mocks.getExecution.mockResolvedValue({
      id: executionId, status: 'SUCCEEDED', agent_request_id: requestId,
    });
    mocks.analyze.mockResolvedValue(row('RETRIEVING', {
      intent: 'Find documents',
      required_capabilities: ['document.lookup'],
      entities: [],
      risk_hints: ['READ_ONLY'],
      needs_clarification: false,
      missing_inputs: [],
      ambiguities: [],
    }));
    mocks.latest.mockResolvedValue(row('RETRIEVING', {
      intent: 'Find documents', required_capabilities: ['document.lookup'],
    }));
    mocks.getSelection.mockResolvedValue({
      request: row('RETRIEVING', {
        intent: 'Find documents', required_capabilities: ['document.lookup'],
      }),
      selection: null,
    });
    mocks.progress.mockResolvedValue(stage('RETRIEVING'));
    mocks.build.mockResolvedValue(stage('PLANNING', {
      parameter_build: { id: 'aaaa', tool_version_id: toolVersionId, is_complete: true, missing_fields: [], created_at: '2026-10-23T10:01:00Z' },
    }));
    mocks.generate.mockResolvedValue(stage('VALIDATING', {
      plan: { id: 'bbbb', plan_hash: 'a'.repeat(64), goal: '문서 검색', step_count: 1, step_names: ['문서 조회'], created_at: '2026-10-23T10:02:00Z' },
    }));
    mocks.validate.mockResolvedValue(stage('READY', {
      validation: { id: 'cccc', decision: 'READY', confirmation_required: false, error_count: 0, warning_count: 0, created_at: '2026-10-23T10:03:00Z' },
      plan: { id: 'bbbb', plan_hash: 'a'.repeat(64), goal: '문서 검색', step_count: 1, step_names: ['문서 조회'], created_at: '2026-10-23T10:02:00Z' },
      safe_auto_execute: true,
    }));
    mocks.respond.mockResolvedValue({ agent_request_id: requestId, clarification_id: 'ddd', clarification_status: 'ANSWERED', agent_request_status: 'VALIDATING' });
    mocks.select.mockResolvedValue({
      request: row('BUILDING_PARAMETERS', {
        intent: 'Find documents', required_capabilities: ['document.lookup'],
      }),
      selection: selection(),
    });
  });

  it('shows Korean chat shell with execute button', async () => {
    renderLive();
    expect(await screen.findByRole('heading', { name: /Agent 업무 실행/ })).toBeTruthy();
    expect(screen.getByPlaceholderText(/무엇을 도와드릴까요/)).toBeTruthy();
    expect(screen.getByRole('button', { name: '실행' })).toBeDisabled();
  });

  it('auto-chains planning APIs for a safe READ_ONLY path and starts Execution', async () => {
    // progress is called repeatedly during auto pipeline — return evolving stages.
    mocks.progress
      .mockResolvedValueOnce(stage('RETRIEVING'))
      .mockResolvedValueOnce(stage('BUILDING_PARAMETERS'))
      .mockResolvedValueOnce(stage('PLANNING', {
        parameter_build: { id: 'aaaa', tool_version_id: toolVersionId, is_complete: true, missing_fields: [], created_at: '2026-10-23T10:01:00Z' },
      }))
      .mockResolvedValue(stage('READY', {
        validation: { id: 'cccc', decision: 'READY', confirmation_required: false, error_count: 0, warning_count: 0, created_at: '2026-10-23T10:03:00Z' },
        plan: { id: 'bbbb', plan_hash: 'a'.repeat(64), goal: '문서 검색', step_count: 1, step_names: ['문서 조회'], created_at: '2026-10-23T10:02:00Z' },
        safe_auto_execute: true,
      }));

    // After select → BUILDING_PARAMETERS; build → PLANNING; generate → VALIDATING; validate → READY+safe
    mocks.select.mockResolvedValue({
      request: row('BUILDING_PARAMETERS'),
      selection: selection(),
    });
    mocks.build.mockResolvedValue(stage('PLANNING', {
      parameter_build: { id: 'aaaa', tool_version_id: toolVersionId, is_complete: true, missing_fields: [], created_at: '2026-10-23T10:01:00Z' },
    }));
    mocks.generate.mockResolvedValue(stage('VALIDATING', {
      plan: { id: 'bbbb', plan_hash: 'a'.repeat(64), goal: '문서 검색', step_count: 1, step_names: ['문서 조회'], created_at: '2026-10-23T10:02:00Z' },
    }));
    mocks.validate.mockResolvedValue(stage('READY', {
      validation: { id: 'cccc', decision: 'READY', confirmation_required: false, error_count: 0, warning_count: 0, created_at: '2026-10-23T10:03:00Z' },
      plan: { id: 'bbbb', plan_hash: 'a'.repeat(64), goal: '문서 검색', step_count: 1, step_names: ['문서 조회'], created_at: '2026-10-23T10:02:00Z' },
      safe_auto_execute: true,
    }));

    renderLive();
    await screen.findByRole('option', { name: '실제 Agent (v2)' });
    fireEvent.change(screen.getByPlaceholderText(/무엇을 도와드릴까요/), {
      target: { value: '반려동물 목록을 조회해 줘' },
    });
    fireEvent.click(screen.getByRole('button', { name: '실행' }));

    await waitFor(() => {
      expect(mocks.submit).toHaveBeenCalledWith(agentId, '반려동물 목록을 조회해 줘');
      expect(mocks.analyze).toHaveBeenCalledWith(requestId);
      expect(mocks.select).toHaveBeenCalledWith(requestId);
      expect(mocks.build).toHaveBeenCalledWith(requestId);
      expect(mocks.generate).toHaveBeenCalledWith(requestId);
      expect(mocks.validate).toHaveBeenCalledWith(requestId);
      expect(mocks.createExecution).toHaveBeenCalledWith(requestId);
    });
    expect(screen.queryByText(/메일을 발송했습니다/)).toBeNull();
    // Transient analysis/selection/planning messages collapse into one current status.
    expect(screen.queryByText(/사용할 기능을 찾고 있습니다/)).toBeNull();
    expect(screen.queryByText(/실행 계획을 만들고 있습니다/)).toBeNull();
    expect(screen.queryByText(/요청을 접수했습니다. 분석을 시작합니다/)).toBeNull();
    // Stay on chat — do not navigate away to execution detail exclusively.
    expect(screen.queryByText('실제 실행 상세')).toBeNull();
  });

  it('shows projected arguments and ordered tool steps before manual confirmation', async () => {
    mocks.latest.mockResolvedValue(row('READY'));
    mocks.getSelection.mockResolvedValue({ request: row('READY'), selection: selection() });
    mocks.progress.mockResolvedValue(stage('READY', {
      parameter_build: {
        id: 'parameter', tool_version_id: toolVersionId, is_complete: true, missing_fields: [],
        arguments: [
          { name: 'query', display_kind: 'VALUE', display_value: 'WSL2 development' },
          { name: 'token', display_kind: 'SECRET', display_value: 'MUST_NOT_RENDER' },
        ],
      },
      plan: {
        id: 'plan', step_count: 2, step_names: ['도구1', '도구2'], preview_steps: [
          { position: 1, tool_name: '공식 문서 검색', risk_class: 'READ_ONLY',
            requires_confirmation: false, requires_approval: false, arguments: [] },
          { position: 2, tool_name: '문서 상세 조회', risk_class: null,
            requires_confirmation: null, requires_approval: null,
            arguments: [{ name: 'id', display_kind: 'STEP_OUTPUT', display_value: null }] },
        ],
      },
      safe_auto_execute: false,
    }));
    renderLive(`/run/${conversationId}`);
    expect(await screen.findByRole('region', { name: '실행 계획 미리보기' })).toBeInTheDocument();
    expect(screen.getByText('WSL2 development')).toBeInTheDocument();
    expect(screen.getByText('비밀 참조 (값 숨김)')).toBeInTheDocument();
    expect(screen.queryByText('MUST_NOT_RENDER')).toBeNull();
    expect(screen.getByText('1. 공식 문서 검색')).toBeInTheDocument();
    expect(screen.getByText('2. 문서 상세 조회')).toBeInTheDocument();
    expect(screen.getByText('이전 실행 단계 결과에서 결정')).toBeInTheDocument();
    expect(screen.getByText(/위험도: 읽기 전용/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '실제 업무 실행 시작' })).toBeDisabled();
    expect(mocks.createExecution).not.toHaveBeenCalled();
  });

  it('does not auto-execute when safe_auto_execute is false', async () => {
    mocks.latest.mockResolvedValue(row('READY'));
    mocks.getSelection.mockResolvedValue({ request: row('READY'), selection: selection() });
    mocks.progress.mockResolvedValue(stage('READY', {
      plan: { id: 'saved-plan', plan_hash: 'b'.repeat(64), goal: '저장된 계획', step_count: 1, step_names: ['도구 조회'], created_at: '2026-10-23T10:02:00Z' },
      validation: { id: 'saved-validation', decision: 'READY', confirmation_required: false, error_count: 0, warning_count: 0, created_at: '2026-10-23T10:03:00Z' },
      safe_auto_execute: false,
    }));
    renderLive(`/run/${conversationId}`);
    expect(await screen.findByRole('button', { name: '실제 업무 실행 시작' })).toBeDisabled();
    expect(mocks.createExecution).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('checkbox', {
      name: '실제 시스템에서 실행되는 작업임을 확인했습니다.',
    }));
    fireEvent.click(screen.getByRole('button', { name: '실제 업무 실행 시작' }));
    await waitFor(() => expect(mocks.createExecution).toHaveBeenCalledTimes(1));
    expect(screen.queryByText('실제 실행 상세')).toBeNull();
  });

  it('shows Korean confirmation guidance when the model rationale is English-only', async () => {
    const englishReason = "First step to list pets, then use the first pet's ID with the second tool to retrieve detailed info.";
    mocks.progress
      .mockResolvedValueOnce(stage('RETRIEVING'))
      .mockResolvedValue(stage('WAITING_CONFIRMATION', {
        open_clarification: {
          id: 'confirm-pets', request_type: 'TOOL_CONFIRMATION',
          prompt_text: '선택된 도구의 사용을 확인해 주세요.',
          fields: [], requested_at: '2026-11-04T07:00:00Z',
        },
      }));
    mocks.select.mockResolvedValue({
      request: row('WAITING_CONFIRMATION'),
      selection: {
        ...selection(), decision: 'CONFIRM', reason_summary: englishReason,
      },
    });

    renderLive();
    await screen.findByRole('option', { name: '실제 Agent (v2)' });
    fireEvent.change(screen.getByPlaceholderText(/무엇을 도와드릴까요/), {
      target: { value: '첫 번째 반려동물을 조회해 줘' },
    });
    fireEvent.click(screen.getByRole('button', { name: '실행' }));

    expect(await screen.findByText(/업무에 사용할 기능을 선택했습니다/)).toBeTruthy();
    expect(screen.queryByText(englishReason)).toBeNull();
    expect(screen.getByRole('button', { name: '확인하고 계속' })).toBeTruthy();
    expect(mocks.createExecution).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '고급 보기' }));
    expect(screen.queryByText(englishReason)).toBeNull();
  });

  it('does not auto-retry persisted ANALYZING after reload', async () => {
    mocks.latest.mockResolvedValue(row('ANALYZING'));
    mocks.getSelection.mockResolvedValue({
      request: row('ANALYZING'), selection: null,
    });
    mocks.progress.mockResolvedValue(stage('ANALYZING'));
    renderLive(`/run/${conversationId}`);
    fireEvent.click(await screen.findByRole('button', { name: '고급 보기' }));
    expect(await screen.findByText(/분석이 진행 중이거나 중단됐을 수 있습니다/)).toBeTruthy();
    expect(mocks.analyze).not.toHaveBeenCalled();
  });

  it('shows clarification without starting Execution', async () => {
    mocks.latest.mockResolvedValue(row('WAITING_INPUT'));
    mocks.getSelection.mockResolvedValue({ request: row('WAITING_INPUT'), selection: null });
    mocks.progress.mockResolvedValue(stage('WAITING_INPUT', {
      open_clarification: {
        id: 'clarify-2', request_type: 'MISSING_PARAMETER',
        prompt_text: '추가 입력이 필요합니다: city',
        fields: [
          { name: 'city', value_type: 'string', description: null, required: true },
        ],
        requested_at: '2026-10-23T10:04:00Z',
      },
    }));
    renderLive(`/run/${conversationId}`);
    expect(await screen.findByText(/추가 입력이 필요합니다/)).toBeTruthy();
    fireEvent.change(await screen.findByLabelText('city (필수)'), { target: { value: '서울' } });
    fireEvent.click(screen.getByRole('button', { name: '입력 내용 제출' }));
    await waitFor(() => expect(mocks.respond).toHaveBeenCalledWith(
      requestId, 'clarify-2', { city: '서울' },
    ));
    expect(mocks.createExecution).not.toHaveBeenCalled();
  });

  it('restores an existing execution on F5 and loads chat result when terminal', async () => {
    mocks.latest.mockResolvedValue(row('READY'));
    mocks.getSelection.mockResolvedValue({ request: row('READY'), selection: selection() });
    mocks.progress.mockResolvedValue(stage('READY', { safe_auto_execute: true }));
    mocks.listExecutions.mockResolvedValue({
      items: [{ id: executionId, status: 'SUCCEEDED', agent_request_id: requestId }],
      page: 1, page_size: 1, total: 1,
    });
    renderLive(`/run/${conversationId}`);
    await waitFor(() => {
      expect(mocks.chatResult).toHaveBeenCalled();
      // Results are announced once in chat (no duplicate result card).
      expect(screen.getByText(/· Alpha \/ available/)).toBeTruthy();
      expect(screen.getByText(/· Beta \/ pending/)).toBeTruthy();
    });
    expect(screen.getAllByText(/결과 2건을 가져왔습니다/).length).toBe(1);
    // Execution progress is a separate panel before the transcript, so the
    // terminal answer stays at the bottom of the chat instead of above steps.
    const stepsPanel = screen.getByRole('region', { name: '실행 단계' });
    const terminalAnswer = screen.getByText(/· Alpha \/ available/);
    expect(stepsPanel.compareDocumentPosition(terminalAnswer) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(stepsPanel.textContent).toContain('완료');
    expect(stepsPanel.textContent).toContain('GET /pets');
    expect(stepsPanel.textContent).not.toContain('tool_1');
    expect(screen.getByText('실행 준비 완료')).toBeTruthy();
    expect(screen.getByText(`실행 상태: 완료 · ${executionId}`)).toBeTruthy();
    expect(screen.queryByText(/Execution: SUCCEEDED/)).toBeNull();
    expect(mocks.createExecution).not.toHaveBeenCalled();
  });

  it('restores the pinned Agent and user request on F5 without another execution', async () => {
    const otherAgentId = '11111111-1111-4111-8111-111111111111';
    mocks.list.mockResolvedValue({
      items: [
        {
          id: otherAgentId,
          agent_version_id: '22222222-2222-4222-8222-222222222222',
          name: 'Test Agent',
          description: null,
          version_no: 1,
        },
        {
          id: agentId,
          agent_version_id: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
          name: '실제 Agent',
          description: null,
          version_no: 2,
        },
      ],
      default_agent_id: otherAgentId,
    });
    mocks.latest.mockResolvedValue(row('READY'));
    mocks.getSelection.mockResolvedValue({ request: row('READY'), selection: selection() });
    mocks.progress.mockResolvedValue(stage('READY', { safe_auto_execute: true }));
    mocks.listExecutions.mockResolvedValue({
      items: [{ id: executionId, status: 'SUCCEEDED', agent_request_id: requestId }],
      page: 1, page_size: 1, total: 1,
    });

    renderLive(`/run/${conversationId}`);

    const agentSelect = await screen.findByRole('combobox', { name: 'Agent 선택' });
    await waitFor(() => expect(agentSelect).toHaveValue(agentId));
    expect(screen.getByText('Agent 직접 선택 모드')).toBeTruthy();
    expect(await screen.findByText('문서를 검색해줘')).toBeTruthy();
    expect(await screen.findByText(/GET \/pets 결과 2건을 가져왔습니다/)).toBeTruthy();
    expect(screen.getByText(`실행 상태: 완료 · ${executionId}`)).toBeTruthy();
    expect(mocks.submit).not.toHaveBeenCalled();
    expect(mocks.createExecution).not.toHaveBeenCalled();

    const refreshCallsBefore = mocks.latest.mock.calls.length;
    fireEvent.click(screen.getByRole('button', { name: '상태 새로고침' }));
    await waitFor(() => expect(mocks.latest.mock.calls.length).toBeGreaterThan(refreshCallsBefore));
    expect(screen.getAllByText('문서를 검색해줘')).toHaveLength(1);
    expect(mocks.createExecution).not.toHaveBeenCalled();
  });

  it('keeps automatic Agent mode when the saved version matches the current default', async () => {
    mocks.list.mockResolvedValue({
      items: [{
        id: agentId,
        agent_version_id: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
        name: '실제 Agent',
        description: null,
        version_no: 2,
      }],
      default_agent_id: agentId,
    });
    mocks.latest.mockResolvedValue(row('READY'));
    mocks.getSelection.mockResolvedValue({ request: row('READY'), selection: selection() });
    mocks.progress.mockResolvedValue(stage('READY', { safe_auto_execute: true }));
    mocks.listExecutions.mockResolvedValue({
      items: [{ id: executionId, status: 'SUCCEEDED', agent_request_id: requestId }],
      page: 1, page_size: 1, total: 1,
    });

    renderLive(`/run/${conversationId}`);

    expect(await screen.findByText('문서를 검색해줘')).toBeTruthy();
    await waitFor(() => expect(screen.getByText('자동 선택: 실제 Agent')).toBeTruthy());
    expect(screen.queryByRole('combobox', { name: 'Agent 선택' })).toBeNull();
    expect(mocks.createExecution).not.toHaveBeenCalled();
  });

  it('clears the completed transcript and draft on new chat while keeping the selected Agent', async () => {
    mocks.latest.mockResolvedValue(row('READY'));
    mocks.getSelection.mockResolvedValue({ request: row('READY'), selection: selection() });
    mocks.progress.mockResolvedValue(stage('READY', { safe_auto_execute: true }));
    mocks.listExecutions.mockResolvedValue({
      items: [{ id: executionId, status: 'SUCCEEDED', agent_request_id: requestId }],
      page: 1, page_size: 1, total: 1,
    });

    renderLive(`/run/${conversationId}`);
    await screen.findByText(/GET \/pets 결과 2건을 가져왔습니다/);
    expect(await screen.findByRole('region', { name: '실행 단계' })).toBeTruthy();

    const promptInput = screen.getByPlaceholderText(/무엇을 도와드릴까요/);
    fireEvent.change(promptInput, { target: { value: '다음 업무 초안' } });
    const newChat = screen.getByRole('button', { name: '새 대화' });
    await waitFor(() => expect(newChat).not.toBeDisabled());
    fireEvent.click(newChat);

    await waitFor(() => {
      expect(screen.queryByText(/GET \/pets 결과 2건을 가져왔습니다/)).toBeNull();
      expect(screen.queryByRole('region', { name: '실행 단계' })).toBeNull();
      expect(screen.queryByText(`실행 상태: 완료 · ${executionId}`)).toBeNull();
      expect(screen.getByText(/원하는 업무를 입력한 뒤 실행을 눌러 주세요/)).toBeTruthy();
    });
    expect(screen.getByPlaceholderText(/무엇을 도와드릴까요/)).toHaveValue('');
    expect(screen.getByRole('option', { name: '실제 Agent (v2)' })).toBeTruthy();
    expect(mocks.submit).not.toHaveBeenCalled();
    expect(mocks.createExecution).not.toHaveBeenCalled();
  });

  it('expands only the matching saved Tool detail without executing again', async () => {
    mocks.latest.mockResolvedValue(row('READY'));
    mocks.getSelection.mockResolvedValue({ request: row('READY'), selection: selection() });
    mocks.progress.mockResolvedValue(stage('READY'));
    mocks.listExecutions.mockResolvedValue({
      items: [{ id: executionId, status: 'SUCCEEDED', agent_request_id: requestId }],
      page: 1, page_size: 1, total: 1,
    });
    mocks.chatResult.mockResolvedValue({
      agent_request_id: requestId, execution_id: executionId,
      execution_status: 'SUCCEEDED', available: true, unavailable_reason: null,
      tool_name: '문서 조회', display_items: [], summary_text: '조회 결과입니다.',
      truncated: true, result_details: [
        { title: 'WSL guide 0', url: 'https://learn.microsoft.com/docs/0', unknown: 'HIDDEN' },
      ],
    });
    renderLive(`/run/${conversationId}`);
    const toggle = await screen.findByRole('button', { name: '실제 조회 결과 펼쳐보기' });
    expect(screen.queryByText('WSL guide 0')).toBeNull();
    fireEvent.click(toggle);
    expect(screen.getByText('WSL guide 0')).toBeTruthy();
    expect(screen.getByText('https://learn.microsoft.com/docs/0').tagName).toBe('DD');
    expect(screen.queryByText('HIDDEN')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '실제 조회 결과 접기' }));
    expect(screen.queryByText('WSL guide 0')).toBeNull();
    expect(mocks.submit).not.toHaveBeenCalled();
    expect(mocks.createExecution).not.toHaveBeenCalled();
  });

  it('does not show Tool detail from another execution', async () => {
    mocks.latest.mockResolvedValue(row('READY'));
    mocks.getSelection.mockResolvedValue({ request: row('READY'), selection: selection() });
    mocks.progress.mockResolvedValue(stage('READY'));
    mocks.listExecutions.mockResolvedValue({
      items: [{ id: executionId, status: 'SUCCEEDED', agent_request_id: requestId }],
      page: 1, page_size: 1, total: 1,
    });
    mocks.chatResult.mockResolvedValue({
      agent_request_id: requestId, execution_id: 'other-execution',
      execution_status: 'SUCCEEDED', available: true, unavailable_reason: null,
      tool_name: '문서 조회', display_items: [], summary_text: '조회 결과입니다.',
      truncated: false, result_details: [{ title: 'STALE_DETAIL' }],
    });
    renderLive(`/run/${conversationId}`);
    await waitFor(() => expect(mocks.chatResult).toHaveBeenCalled());
    await screen.findByText('조회 결과입니다.');
    expect(screen.queryByRole('button', { name: '실제 조회 결과 펼쳐보기' })).toBeNull();
    expect(screen.queryByText('STALE_DETAIL')).toBeNull();
  });

  it('uses each real tool name from the terminal result instead of step keys', async () => {
    mocks.latest.mockResolvedValue(row('READY'));
    mocks.getSelection.mockResolvedValue({ request: row('READY'), selection: selection() });
    mocks.progress.mockResolvedValue(stage('READY', {
      plan: {
        id: 'two-step-plan', plan_hash: 'a'.repeat(64), goal: '반려동물 상세 조회',
        step_count: 2, step_names: ['목록 조회', '상세 조회'], created_at: '2026-11-04T07:00:00Z',
      },
      safe_auto_execute: true,
    }));
    mocks.listExecutions.mockResolvedValue({
      items: [{ id: executionId, status: 'SUCCEEDED', agent_request_id: requestId }],
      page: 1, page_size: 1, total: 1,
    });
    mocks.chatResult.mockResolvedValue({
      agent_request_id: requestId,
      execution_id: executionId,
      execution_status: 'SUCCEEDED',
      available: true,
      unavailable_reason: null,
      tool_name: 'GET /pets/{pet_id}',
      display_items: [{ name: 'Alpha', status: 'available' }],
      summary_text: '반려동물 상세 정보를 조회했습니다.',
      truncated: false,
      steps: [
        { step_key: 'tool_1', status: 'SUCCEEDED', tool_name: 'GET /pets' },
        { step_key: 'tool_2', status: 'SUCCEEDED', tool_name: 'GET /pets/{pet_id}' },
      ],
    });

    renderLive(`/run/${conversationId}`);
    const stepsPanel = await screen.findByRole('region', { name: '실행 단계' });
    await waitFor(() => expect(stepsPanel.textContent).toContain('GET /pets/{pet_id}'));
    expect(stepsPanel.textContent).toContain('GET /pets');
    expect(stepsPanel.textContent).not.toContain('tool_1');
    expect(stepsPanel.textContent).not.toContain('tool_2');
  });

  it('uses Korean stage descriptions when tool metadata and plan labels are placeholders', async () => {
    mocks.latest.mockResolvedValue(row('READY'));
    mocks.getSelection.mockResolvedValue({ request: row('READY'), selection: selection() });
    mocks.progress.mockResolvedValue(stage('READY', {
      plan: {
        id: 'two-step-plan', plan_hash: 'a'.repeat(64), goal: '반려동물 상세 조회',
        step_count: 2, step_names: ['tool_1', 'tool_2'], created_at: '2026-11-04T07:00:00Z',
      },
      safe_auto_execute: true,
    }));
    mocks.listExecutions.mockResolvedValue({
      items: [{ id: executionId, status: 'SUCCEEDED', agent_request_id: requestId }],
      page: 1, page_size: 1, total: 1,
    });
    mocks.chatResult.mockResolvedValue({
      agent_request_id: requestId,
      execution_id: executionId,
      execution_status: 'SUCCEEDED',
      available: true,
      unavailable_reason: null,
      tool_name: null,
      display_items: [],
      summary_text: '조회 결과입니다.',
      truncated: false,
      steps: [
        { step_key: 'tool_1', status: 'SUCCEEDED', tool_name: null },
        { step_key: 'tool_2', status: 'SUCCEEDED', tool_name: null },
      ],
    });

    renderLive(`/run/${conversationId}`);
    const stepsPanel = await screen.findByRole('region', { name: '실행 단계' });
    await waitFor(() => expect(stepsPanel.textContent).toContain('2단계 도구 실행'));
    expect(stepsPanel.textContent).toContain('1단계 도구 실행');
    expect(stepsPanel.textContent).not.toContain('tool_1');
    expect(stepsPanel.textContent).not.toContain('tool_2');
  });

  it('does not duplicate the final answer when SSE and polling both complete', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    sseMocks.available = true;
    mocks.latest.mockResolvedValue(row('READY'));
    mocks.getSelection.mockResolvedValue({ request: row('READY'), selection: selection() });
    mocks.progress.mockResolvedValue(stage('READY', { safe_auto_execute: true }));
    mocks.listExecutions.mockResolvedValue({
      items: [{ id: executionId, status: 'RUNNING', agent_request_id: requestId }],
      page: 1, page_size: 1, total: 1,
    });
    mocks.getExecution.mockResolvedValue({
      id: executionId, status: 'SUCCEEDED', agent_request_id: requestId,
    });
    renderLive(`/run/${conversationId}`);
    await waitFor(() => expect(sseMocks.onEvent).toBeTruthy());

    sseMocks.onEvent?.({
      sseId: '1',
      envelope: {
        event_id: 'evt-1',
        execution_id: executionId,
        step_execution_id: null,
        event_type: 'execution.succeeded',
        payload: {},
        payload_version: 1,
        occurred_at: '2026-10-23T10:06:00Z',
      },
    });
    // Polling fallback also observes SUCCEEDED for the same execution.
    await vi.advanceTimersByTimeAsync(2600);

    await waitFor(() => {
      expect(screen.getByText(/· Alpha \/ available/)).toBeTruthy();
      expect(screen.getByText(/· Beta \/ pending/)).toBeTruthy();
    });
    expect(screen.getAllByText(/결과 2건을 가져왔습니다/).length).toBe(1);
    expect(screen.getAllByText('실행이 완료되었습니다.').length).toBeLessThanOrEqual(1);
    expect(mocks.chatResult.mock.calls.length).toBeGreaterThanOrEqual(1);
    vi.useRealTimers();
  });

  it('does not auto-retry ambiguous Execution creation errors', async () => {
    mocks.latest.mockResolvedValue(row('READY'));
    mocks.getSelection.mockResolvedValue({ request: row('READY'), selection: selection() });
    mocks.progress.mockResolvedValue(stage('READY', { safe_auto_execute: false }));
    mocks.createExecution.mockRejectedValue(new Error('Network timeout'));
    renderLive(`/run/${conversationId}`);

    const start = await screen.findByRole('button', { name: '실제 업무 실행 시작' });
    fireEvent.click(screen.getByRole('checkbox', {
      name: '실제 시스템에서 실행되는 작업임을 확인했습니다.',
    }));
    fireEvent.click(start);
    expect((await screen.findByRole('alert')).textContent).toContain('자동 재시도하지 않습니다');
    expect(mocks.createExecution).toHaveBeenCalledTimes(1);
  });

  it('keeps advanced view for explicit Tool selection steps', async () => {
    // Prevent auto-pipeline from racing: status RETRIEVING but mark auto-started by
    // returning ANALYZING first... actually use SELECTING stuck path.
    mocks.latest.mockResolvedValue(row('RETRIEVING'));
    mocks.getSelection.mockResolvedValue({ request: row('RETRIEVING'), selection: null });
    // Auto pipeline will call select — that is intended for chat. For advanced manual
    // button, open advanced after pausing auto by using a status the auto loop stops on.
    mocks.progress.mockResolvedValue(stage('RETRIEVING'));
    mocks.select.mockResolvedValue({
      request: row('BUILDING_PARAMETERS'),
      selection: selection(),
    });
    renderLive(`/run/${conversationId}`);
    // Auto pipeline may already call select; wait then open advanced.
    await waitFor(() => expect(mocks.select).toHaveBeenCalled());
    fireEvent.click(screen.getByRole('button', { name: '고급 보기' }));
    expect(await screen.findByText(/선택 Tool: 날씨 조회/)).toBeTruthy();
    expect(screen.getByText(/MCP 호출 또는 업무 실행 완료를 의미하지 않습니다/)).toBeTruthy();
  });

  it('does not allow submission without an eligible real agent', async () => {
    mocks.list.mockResolvedValue({ items: [] });
    renderLive();
    expect(await screen.findByText('사용 가능한 Agent 없음')).toBeTruthy();
    expect(screen.getByRole('button', { name: '실행' })).toBeDisabled();
    expect(mocks.submit).not.toHaveBeenCalled();
  });

  it('selects ?agentId= when it is in the runnable list', async () => {
    const otherAgentId = '11111111-1111-4111-8111-111111111111';
    mocks.list.mockResolvedValue({
      items: [
        {
          id: otherAgentId,
          agent_version_id: '22222222-2222-4222-8222-222222222222',
          name: '기본 Agent',
          description: null,
          version_no: 1,
        },
        {
          id: agentId,
          agent_version_id: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
          name: '상세에서 연 Agent',
          description: null,
          version_no: 2,
        },
      ],
      default_agent_id: otherAgentId,
    });

    renderLive(`/run?agentId=${agentId}`);

    const agentSelect = await screen.findByRole('combobox', { name: 'Agent 선택' });
    await waitFor(() => expect(agentSelect).toHaveValue(agentId));
    expect(screen.getByText('Agent 직접 선택 모드')).toBeTruthy();
    expect(screen.queryByText(/연결한 에이전트를 실행할 수 없습니다/)).toBeNull();
  });

  it('submits natural language with the ?agentId= Agent (not the default)', async () => {
    const otherAgentId = '11111111-1111-4111-8111-111111111111';
    mocks.list.mockResolvedValue({
      items: [
        {
          id: otherAgentId,
          agent_version_id: '22222222-2222-4222-8222-222222222222',
          name: '기본 Agent',
          description: null,
          version_no: 1,
        },
        {
          id: agentId,
          agent_version_id: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
          name: '상세에서 연 Agent',
          description: null,
          version_no: 2,
        },
      ],
      default_agent_id: otherAgentId,
    });
    mocks.submit.mockResolvedValue(row('RECEIVED'));
    mocks.analyze.mockResolvedValue(row('RETRIEVING'));
    mocks.getSelection.mockResolvedValue({ request: row('RETRIEVING'), selection: null });
    mocks.progress.mockResolvedValue(stage('RETRIEVING'));
    mocks.select.mockResolvedValue({
      request: row('WAITING_INPUT'),
      selection: selection('NO_MATCH'),
    });

    renderLive(`/run?agentId=${agentId}`);
    await waitFor(() => {
      expect(screen.getByRole('combobox', { name: 'Agent 선택' })).toHaveValue(agentId);
    });

    fireEvent.change(screen.getByPlaceholderText(/무엇을 도와드릴까요/), {
      target: { value: '상세에서 연 에이전트로 조회해 줘' },
    });
    fireEvent.click(screen.getByRole('button', { name: '실행' }));

    await waitFor(() => {
      expect(mocks.submit).toHaveBeenCalledWith(agentId, '상세에서 연 에이전트로 조회해 줘');
    });
    expect(mocks.submit).not.toHaveBeenCalledWith(otherAgentId, expect.anything());
    expect(mocks.submit).toHaveBeenCalledTimes(1);
  });

  it('shows guidance and blocks submit when ?agentId= is not runnable (no substitute)', async () => {
    const otherAgentId = '11111111-1111-4111-8111-111111111111';
    mocks.list.mockResolvedValue({
      items: [{
        id: otherAgentId,
        agent_version_id: '22222222-2222-4222-8222-222222222222',
        name: '다른 Agent',
        description: null,
        version_no: 1,
      }],
      default_agent_id: otherAgentId,
    });

    renderLive(`/run?agentId=${agentId}`);

    expect(await screen.findByText(/연결한 에이전트를 실행할 수 없습니다/)).toBeTruthy();
    const agentSelect = screen.getByRole('combobox', { name: 'Agent 선택' });
    expect(agentSelect).toHaveValue('');
    expect(screen.getByRole('button', { name: '실행' })).toBeDisabled();
    expect(mocks.submit).not.toHaveBeenCalled();
  });
});

describe('resolveAgentIdQuery', () => {
  it('never invents a substitute agent id', async () => {
    const { resolveAgentIdQuery } = await import('@/screens/work/AgentRunLive');
    expect(resolveAgentIdQuery(null, ['a'])).toEqual({ kind: 'none' });
    expect(resolveAgentIdQuery('a', ['a', 'b'])).toEqual({ kind: 'ok', agentId: 'a' });
    const miss = resolveAgentIdQuery('missing', ['a', 'b']);
    expect(miss.kind).toBe('unavailable');
    if (miss.kind === 'unavailable') {
      expect(miss.requestedId).toBe('missing');
      expect(miss.message).toMatch(/실행할 수 없습니다/);
    }
  });
});
