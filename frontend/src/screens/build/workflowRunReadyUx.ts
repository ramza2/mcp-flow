/**
 * Beginner WorkflowDetail run-readiness guidance — presentation only.
 * Does not invent Domain states or change API / lifecycle transitions.
 */

export type WorkflowRunReadyStepId =
  | 'draft'
  | 'validate'
  | 'publish'
  | 'activate'
  | 'run';

export type WorkflowRunReadyStep = {
  id: WorkflowRunReadyStepId;
  label: string;
  /** Completed prerequisite (draft/validate/publish/activate). Never means an Execution finished. */
  done: boolean;
  /**
   * Run step only: ACTIVE + valid published version → runnable.
   * Never treat as execution completed; this screen has no execution history.
   */
  ready?: boolean;
};

export const WORKFLOW_RUN_READY_FLOW_LABEL =
  '초안 → 검증 → 게시 → 활성화 → 실행 가능';

/** Bound server execution-authorization probe (fail-closed until current-scope allowed). */
export type WorkflowExecutionAuthScope = {
  workflowId: string;
  sessionKey: string;
  generation: number;
};

export type WorkflowExecutionAuthProbe =
  | { status: 'idle' }
  | ({ status: 'loading' } & WorkflowExecutionAuthScope)
  | ({ status: 'allowed'; reason_code: string } & WorkflowExecutionAuthScope)
  | ({ status: 'denied'; reason_code: string } & WorkflowExecutionAuthScope)
  | ({
      status: 'error';
      message?: string;
      requestId?: string;
    } & WorkflowExecutionAuthScope);

/** Strict server decision gate — only boolean true counts. */
export function isAuthorizationDecisionAllowed(decision: {
  allowed?: unknown;
  reason_code?: unknown;
} | null | undefined): boolean {
  return Boolean(decision) && decision!.allowed === true;
}

export function isAuthProbeBoundToScope(
  probe: WorkflowExecutionAuthProbe,
  scope: WorkflowExecutionAuthScope,
): boolean {
  if (probe.status === 'idle') return false;
  return (
    probe.workflowId === scope.workflowId
    && probe.sessionKey === scope.sessionKey
    && probe.generation === scope.generation
  );
}

export function buildWorkflowRunReadySteps(input: {
  hasDraft: boolean;
  draftValidated: boolean;
  hasPublishedValid: boolean;
  isActive: boolean;
  /**
   * Must be exactly true for run ready. Missing/false/undefined → fail-closed
   * (lifecycle alone never enables manual run).
   */
  authAllowed?: boolean;
}): WorkflowRunReadyStep[] {
  const lifecycleReady = input.isActive && input.hasPublishedValid;
  const runnable = lifecycleReady && input.authAllowed === true;
  return [
    { id: 'draft', label: '초안', done: input.hasDraft || input.hasPublishedValid },
    { id: 'validate', label: '검증', done: input.draftValidated || input.hasPublishedValid },
    { id: 'publish', label: '게시', done: input.hasPublishedValid },
    { id: 'activate', label: '활성화', done: lifecycleReady },
    // Never mark run as done — ready means "실행 가능", not "실행 완료".
    { id: 'run', label: '실행 가능', done: false, ready: runnable },
  ];
}

export function nextWorkflowRunReadyAction(
  steps: WorkflowRunReadyStep[],
  options?: { authProbe?: WorkflowExecutionAuthProbe; lifecycleReady?: boolean },
): { stepId: WorkflowRunReadyStepId; message: string } | null {
  const runStep = steps.find((step) => step.id === 'run');
  if (runStep?.ready) {
    return {
      stepId: 'run',
      message:
        '실행 가능 상태입니다. 수동 실행으로만 시작되며, 이 화면에는 실행 이력이 없어 완료로 추정하지 마세요. 실행 전 서버가 권한·정책을 다시 검증합니다.',
    };
  }
  const pending = steps.find((step) => step.id !== 'run' && !step.done);
  if (!pending) {
    if (options?.lifecycleReady && options.authProbe) {
      const guidance = workflowExecutionAuthGuidance(options.authProbe);
      if (guidance) {
        return { stepId: 'run', message: guidance.message };
      }
    }
    return {
      stepId: 'run',
      message:
        'ACTIVE·검증된 게시 버전·유효 실행 권한이 필요합니다. 준비가 끝나도 실행 완료를 의미하지 않습니다.',
    };
  }
  switch (pending.id) {
    case 'draft':
      return {
        stepId: 'draft',
        message:
          '초안 버전을 만들거나 편집해 실행 계획을 작성하세요. 초안만으로 게시·활성화·실행되지 않습니다.',
      };
    case 'validate':
      return {
        stepId: 'validate',
        message:
          '디자이너에서 초안을 저장한 뒤 서버 검증을 통과하세요. 검증 통과 전에는 게시할 수 없습니다.',
      };
    case 'publish':
      return {
        stepId: 'publish',
        message:
          '검증된 초안을 게시하세요. 게시만으로 활성화되거나 자동 실행되지 않습니다.',
      };
    case 'activate':
      return {
        stepId: 'activate',
        message:
          '검증된 게시 버전으로 워크플로를 활성화하세요. 활성화만으로 실행되지 않으며 실행 가능 상태도 아닙니다.',
      };
    default:
      return null;
  }
}

export function publishDisabledReason(input: {
  busy: boolean;
  hasDraft: boolean;
  canPublish: boolean;
}): string | null {
  if (input.canPublish && !input.busy) return null;
  if (input.busy) return '다른 작업이 진행 중입니다. 완료될 때까지 기다려 주세요.';
  if (!input.hasDraft) {
    return '게시할 초안이 없습니다. 먼저 초안 버전을 생성·편집하세요.';
  }
  return '게시하려면 초안을 저장하고 서버 검증(VALID)을 통과해야 합니다. 자동으로 게시하지 않습니다.';
}

export function activateDisabledReason(input: {
  busy: boolean;
  workflowStatus: string;
  canActivate: boolean;
}): string | null {
  if (input.workflowStatus === 'ACTIVE') return null;
  if (input.canActivate && !input.busy) return null;
  if (input.busy) return '다른 작업이 진행 중입니다. 완료될 때까지 기다려 주세요.';
  return '활성화하려면 검증된 게시 버전이 현재 버전으로 있어야 합니다. 자동으로 활성화하지 않습니다.';
}

export function isWorkflowExecutionAuthAllowed(
  probe: WorkflowExecutionAuthProbe,
  scope?: WorkflowExecutionAuthScope,
): boolean {
  if (probe.status !== 'allowed') return false;
  if (scope && !isAuthProbeBoundToScope(probe, scope)) return false;
  return true;
}

export function workflowExecutionAuthGuidance(probe: WorkflowExecutionAuthProbe): {
  message: string;
  showAdminLinks: boolean;
  showRetry: boolean;
} | null {
  if (probe.status === 'idle') return null;
  if (probe.status === 'loading') {
    return {
      message: '실행 권한을 확인하는 중입니다. 확인될 때까지 수동 실행은 비활성입니다.',
      showAdminLinks: false,
      showRetry: false,
    };
  }
  if (probe.status === 'error') {
    const detail = (probe.message ?? '').trim();
    return {
      message: detail
        ? `${detail} 실행 권한을 확인하지 못했습니다. 성공으로 추정하지 않습니다. 「권한 다시 확인」으로 다시 조회하세요.`
        : '실행 권한을 확인하지 못했습니다. 성공으로 추정하지 않습니다. 「권한 다시 확인」으로 다시 조회하세요.',
      showAdminLinks: false,
      showRetry: true,
    };
  }
  if (probe.status === 'allowed') return null;
  switch (probe.reason_code) {
    case 'PERMISSION_MISSING':
      return {
        message:
          '기능 권한 workflow.execute가 없습니다. 관리자가 역할에 기능 권한을 부여해야 합니다. 기능 권한만으로는 실행할 수 없으며 WORKFLOW 접근 권한도 필요합니다.',
        showAdminLinks: true,
        showRetry: true,
      };
    case 'RESOURCE_GRANT_MISSING':
      return {
        message:
          '이 워크플로에 대한 WORKFLOW 접근 권한(ResourceGrant)이 없습니다. 관리자가 사용자 또는 역할에 exact WORKFLOW grant를 부여해야 합니다. 직접 grant와 역할 상속 grant는 모두 유효합니다.',
        showAdminLinks: true,
        showRetry: true,
      };
    case 'USER_NOT_ACTIVE':
      return {
        message: '현재 사용자 계정이 비활성 상태입니다. 관리자에게 계정 상태를 확인하세요.',
        showAdminLinks: true,
        showRetry: true,
      };
    case 'USER_NOT_FOUND':
      return {
        message: '현재 사용자를 확인할 수 없습니다. 다시 로그인한 뒤 권한을 확인하세요.',
        showAdminLinks: false,
        showRetry: true,
      };
    default:
      return {
        message: `실행 권한이 확인되지 않았습니다(${probe.reason_code}). 관리자에게 역할 기능 권한과 도구·Workflow 접근 권한을 확인하세요.`,
        showAdminLinks: true,
        showRetry: true,
      };
  }
}

export function runDisabledReason(input: {
  busy: boolean;
  canRun: boolean;
  workflowStatus: string;
  hasPublishedValid: boolean;
  authProbe?: WorkflowExecutionAuthProbe;
}): string | null {
  if (input.canRun && !input.busy) return null;
  if (input.busy) return '다른 작업이 진행 중입니다. 완료될 때까지 기다려 주세요.';
  if (input.workflowStatus !== 'ACTIVE') {
    return '수동 실행은 ACTIVE 워크플로에서만 가능합니다. 먼저 활성화하세요.';
  }
  if (!input.hasPublishedValid) {
    return '검증된 게시 버전이 있어야 실행할 수 있습니다. 게시·검증 상태를 확인하세요.';
  }
  const probe = input.authProbe;
  if (probe) {
    if (probe.status === 'loading' || probe.status === 'idle') {
      return '실행 권한 확인이 끝나기 전까지 수동 실행을 활성화하지 않습니다.';
    }
    if (probe.status === 'error') {
      return '실행 권한을 확인하지 못해 수동 실행을 비활성으로 유지합니다. 「권한 다시 확인」을 사용하세요.';
    }
    if (probe.status === 'denied') {
      const guidance = workflowExecutionAuthGuidance(probe);
      return guidance?.message ?? '실행 권한이 없어 수동 실행을 할 수 없습니다.';
    }
  }
  return 'ACTIVE 워크플로의 검증된 게시 버전과 유효한 실행 권한이 필요합니다.';
}

/** Lifecycle ready AND current-scope server allowed===true — never execution completed. */
export function canManuallyRunWorkflow(input: {
  lifecycleReady: boolean;
  authProbe: WorkflowExecutionAuthProbe;
  scope: WorkflowExecutionAuthScope;
}): boolean {
  return (
    input.lifecycleReady
    && isWorkflowExecutionAuthAllowed(input.authProbe, input.scope)
  );
}

/** Korean copy when submit-time auth recheck fails or goes stale. */
export function formatWorkflowRunAuthRecheckFailure(
  kind: 'denied' | 'error' | 'stale',
  decision?: { reason_code?: string; message?: string } | null,
): string {
  if (kind === 'stale') {
    return '워크플로 또는 세션이 바뀌어 이전 실행 권한 확인은 무효입니다. 권한을 다시 확인한 뒤 실행하세요. 자동으로 재시도하지 않습니다.';
  }
  if (kind === 'error') {
    const detail = (decision?.message ?? '').trim();
    return detail
      ? `${detail} 실행 직전 권한 확인에 실패했습니다. 실행 요청을 보내지 않았습니다. 「권한 다시 확인」 후 다시 시도하세요.`
      : '실행 직전 권한 확인에 실패했습니다. 실행 요청을 보내지 않았습니다. 「권한 다시 확인」 후 다시 시도하세요.';
  }
  const reason = decision?.reason_code;
  if (reason === 'PERMISSION_MISSING') {
    return '실행 직전 확인에서 workflow.execute 기능 권한이 없습니다. 실행 요청을 보내지 않았습니다. 관리자에게 역할 권한을 확인하세요.';
  }
  if (reason === 'RESOURCE_GRANT_MISSING') {
    return '실행 직전 확인에서 이 워크플로 WORKFLOW 접근 권한이 없습니다. 실행 요청을 보내지 않았습니다. 관리자에게 사용자·역할 grant를 확인하세요.';
  }
  return `실행 직전 권한 확인에 실패했습니다(${reason ?? 'UNKNOWN'}). 실행 요청을 보내지 않았습니다. 권한을 다시 확인하세요.`;
}

function isNetworkUncertainty(err: {
  status?: number;
  code?: string;
} | null): boolean {
  return Boolean(err && (err.status === 0 || err.code === 'NETWORK_ERROR'));
}

/** 5xx or transport uncertainty — outcome of createExecution is not known. */
function isUncertainRunOutcome(err: {
  status?: number;
  code?: string;
} | null): boolean {
  if (!err) return false;
  if (isNetworkUncertainty(err)) return true;
  return typeof err.status === 'number' && err.status >= 500;
}

/** Preserve server text when present; append Korean next action without inventing success. */
export function formatWorkflowDetailActionError(
  err: { status?: number; code?: string; message?: string; requestId?: string | null } | null,
  kind: 'publish' | 'status' | 'draft' | 'generic',
): { message: string; requestId?: string } {
  if (!err) {
    return {
      message:
        kind === 'publish'
          ? '게시하지 못했습니다. 서버 검증 상태를 확인해 주세요.'
          : kind === 'status'
            ? '워크플로 상태를 변경하지 못했습니다.'
            : kind === 'draft'
              ? '초안 버전 생성에 실패했습니다.'
              : '요청을 처리하지 못했습니다.',
    };
  }
  const requestId = err.requestId ?? undefined;
  if (isNetworkUncertainty(err)) {
    return {
      message:
        '네트워크 오류로 결과를 확인하지 못했습니다. 성공으로 표시하지 않습니다. 화면을 새로고침해 최신 상태를 확인하세요. 무조건 재시도하지 마세요.',
      requestId,
    };
  }
  if (err.status === 403) {
    const next =
      '권한이 없습니다. 관리자에게 워크플로 관련 권한을 확인하세요. 자동으로 재시도하지 않습니다.';
    return {
      message: composeMessage(err.message, next),
      requestId,
    };
  }
  if (err.status === 409) {
    const next =
      '상태가 충돌했거나 다른 곳에서 변경되었을 수 있습니다. 최신 상태를 다시 불러오세요. 자동으로 재시도하지 않습니다.';
    return {
      message: composeMessage(err.message, next),
      requestId,
    };
  }
  const fallback =
    kind === 'publish'
      ? '게시하지 못했습니다. 서버 검증 상태를 확인해 주세요.'
      : kind === 'status'
        ? '워크플로 상태를 변경하지 못했습니다.'
        : kind === 'draft'
          ? '초안 버전 생성에 실패했습니다.'
          : '요청을 처리하지 못했습니다.';
  const original = (err.message ?? '').trim();
  return {
    message: original || fallback,
    requestId,
  };
}

/**
 * Manual-run submit errors.
 * 5xx / network uncertainty: check execution history first; never claim creation or push blind retry.
 * 403/409 unchanged in meaning. Other failures may note same Idempotency-Key — never auto-retry.
 */
export function formatWorkflowRunSubmitError(
  err: { status?: number; code?: string; message?: string; requestId?: string | null } | null,
): string {
  if (!err) {
    return '실행 요청에 실패했습니다. 동일한 요청 키로 재시도할 수 있습니다. 자동으로 재시도하지는 않습니다.';
  }
  if (isUncertainRunOutcome(err)) {
    const next =
      '실행 생성 여부를 확정하지 못했습니다. 성공으로 표시하지 않습니다. ' +
      '실행 목록에서 먼저 확인하세요. 결과가 불명확할 때 무조건 재시도하지 마세요.';
    return composeMessage(err.message, next);
  }
  if (err.status === 403) {
    return composeMessage(
      err.message,
      '실행 권한이 없습니다. workflow.execute + WORKFLOW 권한 및 도구별 mcp.tool.execute + MCP_TOOL 권한을 확인하세요.',
    );
  }
  if (err.status === 409) {
    return composeMessage(
      err.message,
      '상태가 충돌했거나 변경되었을 수 있습니다. 최신 워크플로·버전을 다시 확인하세요. 자동으로 재시도하지 않습니다.',
    );
  }
  const original = (err.message ?? '').trim();
  if (original) {
    return `${original} 동일한 요청 키로 재시도할 수 있습니다. 자동으로 재시도하지는 않습니다.`;
  }
  return '실행 요청에 실패했습니다. 동일한 요청 키로 재시도할 수 있습니다. 자동으로 재시도하지는 않습니다.';
}

function composeMessage(serverMessage: string | undefined | null, next: string): string {
  const original = (serverMessage ?? '').trim();
  const guidance = next.trim();
  if (!guidance) return original;
  if (!original) return guidance;
  if (original.includes(guidance) || guidanceIncludesOverlap(original, guidance)) {
    return original;
  }
  return `${original} 다음: ${guidance}`;
}

function guidanceIncludesOverlap(original: string, guidance: string): boolean {
  const markers = [
    '권한이 없습니다',
    '무조건 재시도',
    '성공으로 표시하지',
    '다시 불러',
    '다시 확인',
    '동일한 요청 키',
  ];
  const nextMarkers = markers.filter((m) => guidance.includes(m));
  if (nextMarkers.length === 0) return false;
  return nextMarkers.every((m) => original.includes(m));
}
