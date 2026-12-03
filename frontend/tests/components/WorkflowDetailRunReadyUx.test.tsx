// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import WorkflowDetail from '@/screens/build/WorkflowDetail';
import { ApiError } from '@/api/client';
import {
  activateDisabledReason,
  buildWorkflowRunReadySteps,
  canManuallyRunWorkflow,
  formatWorkflowRunSubmitError,
  isAuthorizationDecisionAllowed,
  isAuthProbeBoundToScope,
  nextWorkflowRunReadyAction,
  publishDisabledReason,
  runDisabledReason,
  workflowExecutionAuthGuidance,
  WORKFLOW_RUN_READY_FLOW_LABEL,
} from '@/screens/build/workflowRunReadyUx';
import { renderWithRouter } from '../test-utils';
import { buildAuthContext } from '../fixtures/auth-context';
import { mockAuthSession, mockEffectivePermissions } from '../fixtures/auth-api';

const mocks = vi.hoisted(() => ({
  getWorkflow: vi.fn(),
  listWorkflowVersions: vi.fn(),
  getWorkflowVersion: vi.fn(),
  createWorkflowVersion: vi.fn(),
  publishWorkflowVersion: vi.fn(),
  changeWorkflowStatus: vi.fn(),
  createWorkflowExecution: vi.fn(),
  getWorkflowExecutionAuthorization: vi.fn(),
}));

vi.mock('@/api/workflows', () => ({
  getWorkflow: mocks.getWorkflow,
  listWorkflowVersions: mocks.listWorkflowVersions,
  getWorkflowVersion: mocks.getWorkflowVersion,
  createWorkflowVersion: mocks.createWorkflowVersion,
  publishWorkflowVersion: mocks.publishWorkflowVersion,
  changeWorkflowStatus: mocks.changeWorkflowStatus,
  createWorkflowExecution: mocks.createWorkflowExecution,
  getWorkflowExecutionAuthorization: mocks.getWorkflowExecutionAuthorization,
}));

const wfId = '11111111-1111-4111-8111-111111111111';
const wfIdB = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const vId = '22222222-2222-4222-8222-222222222222';
const sessionKey = `${mockAuthSession.user.id}:${mockAuthSession.session_id}`;

const workflow = {
  id: wfId,
  name: '업무 자동화',
  description: '설명',
  status: 'DRAFT' as const,
  visibility: 'PRIVATE' as const,
  owner_id: '33333333-3333-4333-8333-333333333333',
  current_version_id: null as string | null,
  lock_version: 1,
  created_at: '2026-11-18T00:00:00.000Z',
  updated_at: '2026-11-18T00:00:00.000Z',
};

const draftVersion = {
  id: vId,
  workflow_id: wfId,
  version_no: 1,
  status: 'DRAFT' as const,
  validation_status: 'INVALID' as const,
  validation_report: { valid: false, content_hash: 'hash-1', issues: [] },
  content_hash: 'hash-1',
  change_summary: '초안',
  plan_definition: {
    schema_version: '1.0',
    goal: 'g',
    source: { type: 'WORKFLOW', workflow_id: wfId },
    inputs: {},
    limits: { max_steps: 20, max_duration_seconds: 300, max_parallelism: 4, max_loop_iterations: 50 },
    steps: [],
    completion: { success_policy: 'ALL_REQUIRED', response_step_ids: [] },
  },
  created_at: '2026-11-18T00:00:00.000Z',
  updated_at: '2026-11-18T00:00:00.000Z',
};

const published = {
  ...draftVersion,
  status: 'PUBLISHED' as const,
  validation_status: 'VALID' as const,
  validation_report: { valid: true, content_hash: 'hash-1', issues: [] },
};

const activeWorkflow = {
  ...workflow,
  status: 'ACTIVE' as const,
  current_version_id: vId,
};

function seedActivePublished(id = wfId) {
  const wf = { ...activeWorkflow, id };
  const ver = { ...published, workflow_id: id };
  mocks.getWorkflow.mockResolvedValue(wf);
  mocks.getWorkflowVersion.mockResolvedValue(ver);
  mocks.listWorkflowVersions.mockResolvedValue({
    items: [ver],
    page: 1,
    page_size: 100,
    total: 1,
    has_next: false,
  });
}

beforeEach(() => {
  Object.values(mocks).forEach((fn) => fn.mockReset());
  mocks.getWorkflow.mockResolvedValue(workflow);
  mocks.listWorkflowVersions.mockResolvedValue({
    items: [draftVersion],
    page: 1,
    page_size: 100,
    total: 1,
    has_next: false,
  });
  mocks.getWorkflowVersion.mockResolvedValue(draftVersion);
  mocks.createWorkflowExecution.mockResolvedValue({ id: '44444444-4444-4444-8444-444444444444' });
  mocks.getWorkflowExecutionAuthorization.mockResolvedValue({
    allowed: true,
    reason_code: 'ALLOWED',
  });
});

afterEach(() => vi.restoreAllMocks());

describe('workflowRunReadyUx helpers', () => {
  const scope = { workflowId: wfId, sessionKey, generation: 3 };

  it('guides draft → validate → publish → activate → run without inventing Domain values', () => {
    expect(WORKFLOW_RUN_READY_FLOW_LABEL).toMatch(/초안 → 검증 → 게시 → 활성화 → 실행 가능/);
    const early = buildWorkflowRunReadySteps({
      hasDraft: true,
      draftValidated: false,
      hasPublishedValid: false,
      isActive: false,
    });
    expect(nextWorkflowRunReadyAction(early)?.stepId).toBe('validate');
    expect(publishDisabledReason({ busy: false, hasDraft: true, canPublish: false })).toMatch(
      /서버 검증/,
    );
    expect(
      activateDisabledReason({ busy: false, workflowStatus: 'DRAFT', canActivate: false }),
    ).toMatch(/게시 버전/);
    expect(
      runDisabledReason({
        busy: false,
        canRun: false,
        workflowStatus: 'DRAFT',
        hasPublishedValid: false,
      }),
    ).toMatch(/ACTIVE/);
  });

  it('marks ACTIVE+published+allowed as runnable ready, never as execution completed', () => {
    const ready = buildWorkflowRunReadySteps({
      hasDraft: false,
      draftValidated: false,
      hasPublishedValid: true,
      isActive: true,
      authAllowed: true,
    });
    const runStep = ready.find((step) => step.id === 'run');
    expect(runStep?.done).toBe(false);
    expect(runStep?.ready).toBe(true);
    expect(runStep?.label).toMatch(/실행 가능/);
    const next = nextWorkflowRunReadyAction(ready);
    expect(next?.stepId).toBe('run');
    expect(next?.message).toMatch(/실행 가능/);
    expect(next?.message).toMatch(/완료로 추정하지/);
    expect(next?.message).not.toMatch(/실행 완료|실행이 끝났/);
  });

  it('fail-closes when authAllowed is missing or not strictly true', () => {
    const withoutAuth = buildWorkflowRunReadySteps({
      hasDraft: false,
      draftValidated: false,
      hasPublishedValid: true,
      isActive: true,
    });
    expect(withoutAuth.find((step) => step.id === 'run')?.ready).toBe(false);
    expect(
      buildWorkflowRunReadySteps({
        hasDraft: false,
        draftValidated: false,
        hasPublishedValid: true,
        isActive: true,
        authAllowed: false,
      }).find((step) => step.id === 'run')?.ready,
    ).toBe(false);
    expect(isAuthorizationDecisionAllowed({ allowed: true, reason_code: 'ALLOWED' })).toBe(true);
    expect(isAuthorizationDecisionAllowed({ allowed: false, reason_code: 'ALLOWED' })).toBe(false);
    expect(isAuthorizationDecisionAllowed({ allowed: 'true' as unknown as boolean })).toBe(false);
    expect(isAuthorizationDecisionAllowed({ allowed: 1 as unknown as boolean })).toBe(false);
    expect(isAuthorizationDecisionAllowed(null)).toBe(false);
  });

  it('fail-closes run ready while auth is loading/denied/stale-scoped', () => {
    expect(
      canManuallyRunWorkflow({
        lifecycleReady: true,
        authProbe: { status: 'loading', ...scope },
        scope,
      }),
    ).toBe(false);
    expect(
      canManuallyRunWorkflow({
        lifecycleReady: true,
        authProbe: { status: 'denied', reason_code: 'PERMISSION_MISSING', ...scope },
        scope,
      }),
    ).toBe(false);
    expect(
      canManuallyRunWorkflow({
        lifecycleReady: true,
        authProbe: { status: 'allowed', reason_code: 'ALLOWED', ...scope },
        scope,
      }),
    ).toBe(true);
    expect(
      canManuallyRunWorkflow({
        lifecycleReady: true,
        authProbe: {
          status: 'allowed',
          reason_code: 'ALLOWED',
          workflowId: wfIdB,
          sessionKey,
          generation: 3,
        },
        scope,
      }),
    ).toBe(false);
    expect(
      isAuthProbeBoundToScope(
        { status: 'allowed', reason_code: 'ALLOWED', ...scope },
        { ...scope, generation: 4 },
      ),
    ).toBe(false);
    expect(
      workflowExecutionAuthGuidance({ status: 'denied', reason_code: 'PERMISSION_MISSING', ...scope })
        ?.message,
    ).toMatch(/workflow\.execute/);
    expect(
      workflowExecutionAuthGuidance({ status: 'denied', reason_code: 'RESOURCE_GRANT_MISSING', ...scope })
        ?.message,
    ).toMatch(/WORKFLOW/);
    expect(
      workflowExecutionAuthGuidance({ status: 'denied', reason_code: 'OTHER_CODE', ...scope })?.message,
    ).toMatch(/OTHER_CODE/);
    expect(
      runDisabledReason({
        busy: false,
        canRun: false,
        workflowStatus: 'ACTIVE',
        hasPublishedValid: true,
        authProbe: { status: 'loading', ...scope },
      }),
    ).toMatch(/권한 확인/);
  });

  it('formats run submit errors for 403, conflict, and uncertain 5xx/network', () => {
    expect(
      formatWorkflowRunSubmitError({
        status: 403,
        message: 'Missing workflow.execute',
      }),
    ).toMatch(/workflow\.execute/);
    expect(
      formatWorkflowRunSubmitError({
        status: 409,
        message: 'Version conflict',
      }),
    ).toMatch(/다시 확인/);
    const network = formatWorkflowRunSubmitError({
      status: 0,
      code: 'NETWORK_ERROR',
      message: 'Network request failed',
    });
    expect(network).toMatch(/실행 목록에서 먼저 확인/);
    expect(network).toMatch(/성공으로 표시하지/);
    expect(network).toMatch(/무조건 재시도하지/);
    expect(network).not.toMatch(/실행이 생성되었습니다/);
    const serverError = formatWorkflowRunSubmitError({
      status: 500,
      message: 'Internal Server Error',
    });
    expect(serverError).toContain('Internal Server Error');
    expect(serverError).toMatch(/실행 목록에서 먼저 확인/);
    expect(serverError).toMatch(/무조건 재시도하지/);
    expect(serverError).not.toMatch(/동일한 요청 키로 재시도할 수 있습니다/);
    expect(
      formatWorkflowRunSubmitError({ status: 422, message: 'invalid input' }),
    ).toMatch(/동일한 요청 키/);
  });
});

describe('WorkflowDetail run-ready banners', () => {
  it('shows readiness progress and publish disabled reason in the body', async () => {
    renderWithRouter(<WorkflowDetail />, {
      path: '/workflows/:workflowId',
      route: `/workflows/${wfId}`,
    });
    expect(await screen.findByTestId('workflow-run-ready-progress')).toHaveTextContent(
      WORKFLOW_RUN_READY_FLOW_LABEL,
    );
    expect(screen.getByTestId('workflow-run-ready-next')).toHaveTextContent(/검증/);
    expect(screen.getByTestId('workflow-run-ready-disabled-reasons')).toHaveTextContent(
      /게시 비활성/,
    );
    expect(screen.getByRole('button', { name: '게시' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '수동 실행' })).toBeDisabled();
  });

  it('keeps run disabled while authorization is loading even if lifecycle ready', async () => {
    seedActivePublished();
    let resolveAuth: (value: { allowed: boolean; reason_code: string }) => void = () => {};
    mocks.getWorkflowExecutionAuthorization.mockReturnValue(
      new Promise((resolve) => {
        resolveAuth = resolve;
      }),
    );
    renderWithRouter(<WorkflowDetail />, {
      path: '/workflows/:workflowId',
      route: `/workflows/${wfId}`,
    });
    expect(await screen.findByRole('button', { name: '수동 실행' })).toBeDisabled();
    expect(await screen.findByTestId('workflow-execution-auth-guidance')).toHaveTextContent(
      /권한을 확인하는 중/,
    );
    expect(screen.getByTestId('workflow-run-ready-step-run')).toHaveAttribute('data-ready', 'false');
    resolveAuth({ allowed: true, reason_code: 'ALLOWED' });
    await waitFor(() =>
      expect(screen.getByRole('button', { name: '수동 실행' })).not.toBeDisabled(),
    );
    expect(screen.getByTestId('workflow-run-ready-step-run')).toHaveAttribute('data-ready', 'true');
    expect(screen.getByTestId('workflow-run-ready-step-run')).toHaveAttribute('data-done', 'false');
  });

  it('denies run on RESOURCE_GRANT_MISSING and offers admin guidance + retry', async () => {
    seedActivePublished();
    mocks.getWorkflowExecutionAuthorization.mockResolvedValue({
      allowed: false,
      reason_code: 'RESOURCE_GRANT_MISSING',
    });
    const user = userEvent.setup();
    renderWithRouter(<WorkflowDetail />, {
      path: '/workflows/:workflowId',
      route: `/workflows/${wfId}`,
    });
    expect(await screen.findByTestId('workflow-execution-auth-guidance')).toHaveTextContent(
      /WORKFLOW/,
    );
    expect(screen.getByRole('button', { name: '수동 실행' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '역할 기능·Workflow 접근 권한' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '사용자별 도구·Workflow 접근 권한' })).toBeInTheDocument();
    mocks.getWorkflowExecutionAuthorization.mockResolvedValue({
      allowed: true,
      reason_code: 'ALLOWED',
    });
    await user.click(screen.getByTestId('workflow-execution-auth-retry'));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: '수동 실행' })).not.toBeDisabled(),
    );
  });

  it('fail-closes on auth probe error and blocks stale open dialog', async () => {
    seedActivePublished();
    mocks.getWorkflowExecutionAuthorization.mockRejectedValue(
      new ApiError({ status: 0, code: 'NETWORK_ERROR', message: 'Network request failed' }),
    );
    renderWithRouter(<WorkflowDetail />, {
      path: '/workflows/:workflowId',
      route: `/workflows/${wfId}`,
    });
    expect(await screen.findByTestId('workflow-execution-auth-guidance')).toHaveTextContent(
      /권한 다시 확인/,
    );
    expect(screen.getByRole('button', { name: '수동 실행' })).toBeDisabled();
    expect(screen.queryByRole('button', { name: '실행 확정' })).not.toBeInTheDocument();
  });

  it('blocks POST when submit-time authorization is revoked after allowed', async () => {
    seedActivePublished();
    mocks.getWorkflowExecutionAuthorization
      .mockResolvedValueOnce({ allowed: true, reason_code: 'ALLOWED' })
      .mockResolvedValueOnce({ allowed: false, reason_code: 'RESOURCE_GRANT_MISSING' });
    const user = userEvent.setup();
    renderWithRouter(<WorkflowDetail />, {
      path: '/workflows/:workflowId',
      route: `/workflows/${wfId}`,
    });
    await user.click(await screen.findByRole('button', { name: '수동 실행' }));
    await user.click(screen.getByRole('button', { name: '실행 확정' }));
    expect(await screen.findByText(/실행 직전 확인/)).toBeInTheDocument();
    expect(mocks.createWorkflowExecution).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(screen.getByRole('button', { name: '수동 실행' })).toBeDisabled(),
    );
  });

  it('on execution POST 403 refreshes authorization without auto-retry', async () => {
    seedActivePublished();
    mocks.getWorkflowExecutionAuthorization
      .mockResolvedValueOnce({ allowed: true, reason_code: 'ALLOWED' })
      .mockResolvedValue({ allowed: true, reason_code: 'ALLOWED' });
    mocks.createWorkflowExecution.mockRejectedValue(
      new ApiError({ status: 403, code: 'FORBIDDEN', message: 'Missing tool grant' }),
    );
    const user = userEvent.setup();
    renderWithRouter(<WorkflowDetail />, {
      path: '/workflows/:workflowId',
      route: `/workflows/${wfId}`,
    });
    await user.click(await screen.findByRole('button', { name: '수동 실행' }));
    await user.click(screen.getByRole('button', { name: '실행 확정' }));
    expect(await screen.findByText(/Missing tool grant/)).toBeInTheDocument();
    expect(screen.getByText(/실행 권한이 없습니다|mcp\.tool\.execute/)).toBeInTheDocument();
    await waitFor(() =>
      expect(mocks.getWorkflowExecutionAuthorization.mock.calls.length).toBeGreaterThanOrEqual(3),
    );
    expect(mocks.createWorkflowExecution).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('button', { name: '실행 확정' })).not.toBeInTheDocument();
  });

  it('closes run dialog and clears submit key reuse when workflow route changes', async () => {
    seedActivePublished(wfId);
    const user = userEvent.setup();
    const { router } = renderWithRouter(<WorkflowDetail />, {
      path: '/workflows/:workflowId',
      route: `/workflows/${wfId}`,
      routes: [{ path: '/workflows/:workflowId', element: <WorkflowDetail /> }],
    });
    await user.click(await screen.findByRole('button', { name: '수동 실행' }));
    expect(screen.getByRole('button', { name: '실행 확정' })).toBeInTheDocument();
    seedActivePublished(wfIdB);
    mocks.getWorkflowExecutionAuthorization.mockResolvedValue({
      allowed: true,
      reason_code: 'ALLOWED',
    });
    await router.navigate(`/workflows/${wfIdB}`);
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: '실행 확정' })).not.toBeInTheDocument(),
    );
    expect(mocks.createWorkflowExecution).not.toHaveBeenCalled();
  });

  it('aborts in-flight submit preflight on leave and never POSTs or navigates', async () => {
    seedActivePublished(wfId);
    mocks.getWorkflowExecutionAuthorization.mockResolvedValueOnce({
      allowed: true,
      reason_code: 'ALLOWED',
    });
    let rejectOnAbort: ((err: unknown) => void) | null = null;
    mocks.getWorkflowExecutionAuthorization.mockImplementationOnce(
      (_id: string, signal?: AbortSignal) =>
        new Promise((resolve, reject) => {
          const fail = () => {
            const err = new Error('aborted');
            err.name = 'AbortError';
            reject(err);
          };
          if (signal?.aborted) {
            fail();
            return;
          }
          rejectOnAbort = reject;
          signal?.addEventListener('abort', fail, { once: true });
          // Never resolve unless aborted — leave must cancel before POST.
          void resolve;
        }),
    );
    const user = userEvent.setup();
    const { router } = renderWithRouter(<WorkflowDetail />, {
      path: '/workflows/:workflowId',
      route: `/workflows/${wfId}`,
      routes: [
        { path: '/workflows/:workflowId', element: <WorkflowDetail /> },
        { path: '/executions/:executionId', element: <div>execution</div> },
      ],
    });
    await user.click(await screen.findByRole('button', { name: '수동 실행' }));
    await user.click(screen.getByRole('button', { name: '실행 확정' }));
    await waitFor(() => expect(rejectOnAbort).not.toBeNull());
    expect(mocks.getWorkflowExecutionAuthorization.mock.calls.at(-1)?.[1]).toBeInstanceOf(
      AbortSignal,
    );
    seedActivePublished(wfIdB);
    mocks.getWorkflowExecutionAuthorization.mockResolvedValue({
      allowed: true,
      reason_code: 'ALLOWED',
    });
    await router.navigate(`/workflows/${wfIdB}`);
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: '실행 확정' })).not.toBeInTheDocument(),
    );
    expect(mocks.createWorkflowExecution).not.toHaveBeenCalled();
    expect(screen.queryByText('execution')).not.toBeInTheDocument();
  });

  it('ignores delayed submit preflight success after session scope invalidation', async () => {
    seedActivePublished();
    mocks.getWorkflowExecutionAuthorization.mockResolvedValueOnce({
      allowed: true,
      reason_code: 'ALLOWED',
    });
    const delayedAuth = {
      resolve: null as null | ((value: { allowed: boolean; reason_code: string }) => void),
    };
    mocks.getWorkflowExecutionAuthorization.mockImplementationOnce(
      (_id: string, signal?: AbortSignal) =>
        new Promise<{ allowed: boolean; reason_code: string }>((resolve, reject) => {
          const fail = () => {
            const err = new Error('aborted');
            err.name = 'AbortError';
            reject(err);
          };
          if (signal?.aborted) {
            fail();
            return;
          }
          signal?.addEventListener('abort', fail, { once: true });
          delayedAuth.resolve = resolve;
        }),
    );
    const user = userEvent.setup();
    const { unmount } = renderWithRouter(<WorkflowDetail />, {
      path: '/workflows/:workflowId',
      route: `/workflows/${wfId}`,
      routes: [
        { path: '/workflows/:workflowId', element: <WorkflowDetail /> },
        { path: '/executions/:executionId', element: <div>execution</div> },
      ],
    });
    await user.click(await screen.findByRole('button', { name: '수동 실행' }));
    await user.click(screen.getByRole('button', { name: '실행 확정' }));
    await waitFor(() => expect(delayedAuth.resolve).not.toBeNull());
    unmount();
    delayedAuth.resolve?.({ allowed: true, reason_code: 'ALLOWED' });
    await Promise.resolve();
    expect(mocks.createWorkflowExecution).not.toHaveBeenCalled();
  });

  it('propagates abort through execution dispatch and isolates a late result from the next workflow', async () => {
    seedActivePublished(wfId);
    let resolveExecution: ((value: { id: string }) => void) | undefined;
    mocks.createWorkflowExecution.mockImplementationOnce(
      () => new Promise<{ id: string }>((resolve) => { resolveExecution = resolve; }),
    );
    const user = userEvent.setup();
    const { router } = renderWithRouter(<WorkflowDetail />, {
      path: '/workflows/:workflowId',
      route: `/workflows/${wfId}`,
      routes: [
        { path: '/workflows/:workflowId', element: <WorkflowDetail /> },
        { path: '/executions/:executionId', element: <div>execution</div> },
      ],
    });
    await user.click(await screen.findByRole('button', { name: '수동 실행' }));
    await user.click(screen.getByRole('button', { name: '실행 확정' }));
    await waitFor(() => expect(mocks.createWorkflowExecution).toHaveBeenCalledTimes(1));
    const signal = mocks.createWorkflowExecution.mock.calls[0][4] as AbortSignal;
    expect(signal).toBeInstanceOf(AbortSignal);
    expect(signal.aborted).toBe(false);
    seedActivePublished(wfIdB);
    await router.navigate(`/workflows/${wfIdB}`);
    await waitFor(() => expect(signal.aborted).toBe(true));
    await waitFor(() => expect(screen.getByRole('button', { name: '수동 실행' })).not.toBeDisabled());
    // An already-dispatched POST may have succeeded on the server, even after abort.
    resolveExecution?.({ id: '44444444-4444-4444-8444-444444444444' });
    await Promise.resolve();
    expect(router.state.location.pathname).toBe(`/workflows/${wfIdB}`);
    expect(screen.queryByRole('button', { name: '실행 확정' })).not.toBeInTheDocument();
    expect(mocks.createWorkflowExecution).toHaveBeenCalledTimes(1);
  });

  it('keeps manual run disabled when session is unauthenticated', async () => {
    seedActivePublished();
    renderWithRouter(<WorkflowDetail />, {
      path: '/workflows/:workflowId',
      route: `/workflows/${wfId}`,
      authValue: buildAuthContext({
        status: 'unauthenticated',
        session: null,
        user: null,
        permissions: [],
      }),
    });
    expect(await screen.findByRole('button', { name: '수동 실행' })).toBeDisabled();
    expect(mocks.createWorkflowExecution).not.toHaveBeenCalled();
  });

  it('drops delayed allowed response after workflow change', async () => {
    seedActivePublished(wfId);
    let resolveFirst: (value: { allowed: boolean; reason_code: string }) => void = () => {};
    mocks.getWorkflowExecutionAuthorization.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveFirst = resolve;
        }),
    );
    const { router } = renderWithRouter(<WorkflowDetail />, {
      path: '/workflows/:workflowId',
      route: `/workflows/${wfId}`,
      routes: [
        { path: '/workflows/:workflowId', element: <WorkflowDetail /> },
      ],
    });
    expect(await screen.findByTestId('workflow-execution-auth-guidance')).toHaveTextContent(
      /권한을 확인하는 중/,
    );
    seedActivePublished(wfIdB);
    mocks.getWorkflowExecutionAuthorization.mockResolvedValue({
      allowed: false,
      reason_code: 'RESOURCE_GRANT_MISSING',
    });
    await router.navigate(`/workflows/${wfIdB}`);
    expect(await screen.findByTestId('workflow-execution-auth-guidance')).toHaveTextContent(
      /WORKFLOW|권한을 확인하는 중/,
    );
    resolveFirst({ allowed: true, reason_code: 'ALLOWED' });
    await waitFor(() =>
      expect(screen.getByRole('button', { name: '수동 실행' })).toBeDisabled(),
    );
    expect(screen.queryByRole('button', { name: '실행 확정' })).not.toBeInTheDocument();
  });

  it('does not auto-reopen run dialog for a new session mount', async () => {
    seedActivePublished();
    const refreshed = buildAuthContext({
      permissions: mockEffectivePermissions.permission_codes,
      session: {
        ...mockAuthSession,
        session_id: '99999999-9999-4999-8999-999999999999',
      },
    });
    renderWithRouter(<WorkflowDetail />, {
      path: '/workflows/:workflowId',
      route: `/workflows/${wfId}`,
      authValue: refreshed,
    });
    expect(await screen.findByRole('button', { name: '수동 실행' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '실행 확정' })).not.toBeInTheDocument();
  });

  it('keeps form/idempotency run path and surfaces network uncertainty without claiming success', async () => {
    seedActivePublished();
    mocks.createWorkflowExecution.mockRejectedValue(
      new ApiError({
        status: 0,
        code: 'NETWORK_ERROR',
        message: 'Network request failed',
      }),
    );
    const user = userEvent.setup();
    renderWithRouter(<WorkflowDetail />, {
      path: '/workflows/:workflowId',
      route: `/workflows/${wfId}`,
    });
    expect(await screen.findByTestId('workflow-run-ready-step-run')).toHaveAttribute(
      'data-ready',
      'true',
    );
    expect(screen.getByTestId('workflow-run-ready-step-run')).toHaveAttribute(
      'data-done',
      'false',
    );
    expect(screen.getByTestId('workflow-run-ready-next')).toHaveTextContent(/실행 가능/);
    expect(screen.getByTestId('workflow-run-ready-next')).toHaveTextContent(/완료로 추정하지/);
    await user.click(screen.getByRole('button', { name: '수동 실행' }));
    await user.click(screen.getByRole('button', { name: '실행 확정' }));
    expect(await screen.findByText(/실행 목록에서 먼저 확인/)).toBeInTheDocument();
    expect(screen.getByText(/무조건 재시도하지/)).toBeInTheDocument();
    expect(screen.queryByText(/실행이 생성되었습니다/)).not.toBeInTheDocument();
    await waitFor(() => expect(mocks.createWorkflowExecution).toHaveBeenCalledTimes(1));
    expect(mocks.createWorkflowExecution.mock.calls[0][3]).toMatch(/^[0-9a-f-]{36}$/i);
    // Preflight auth GET + initial probe
    expect(mocks.getWorkflowExecutionAuthorization.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it('on 5xx keeps idempotency key but prioritizes execution-history check over retry', async () => {
    seedActivePublished();
    mocks.createWorkflowExecution.mockRejectedValue(
      new ApiError({ status: 503, code: 'UNAVAILABLE', message: 'Service Unavailable' }),
    );
    const user = userEvent.setup();
    renderWithRouter(<WorkflowDetail />, {
      path: '/workflows/:workflowId',
      route: `/workflows/${wfId}`,
    });
    await user.click(await screen.findByRole('button', { name: '수동 실행' }));
    await user.click(screen.getByRole('button', { name: '실행 확정' }));
    expect(await screen.findByText(/Service Unavailable/)).toBeInTheDocument();
    expect(screen.getByText(/실행 목록에서 먼저 확인/)).toBeInTheDocument();
    expect(screen.queryByText(/동일한 요청 키로 재시도할 수 있습니다/)).not.toBeInTheDocument();
    expect(mocks.createWorkflowExecution.mock.calls[0][3]).toMatch(/^[0-9a-f-]{36}$/i);
  });
});
