import { useState } from 'react';
import { AlertTriangle, CheckCircle2, Info } from 'lucide-react';
import type { JsonValue } from '../../api/types';
import type { WorkflowVersionValidationStatus } from '../../domain/types';

const CHECK_LABELS: Record<string, string> = {
  plan_schema: '계획 데이터 형식',
  static_plan: '실행 단계 및 연결',
  tool_versions: '도구 버전',
  approval_policies: '승인 정책',
};

interface Props {
  report: Record<string, JsonValue>;
  status: WorkflowVersionValidationStatus;
  contentHash: string;
  dirty: boolean;
  readOnly?: boolean;
  steps?: ReadonlyArray<{ id: string; name: string }>;
  onFocusStep?: (id: string) => void;
  onOpenJson?: () => void;
}

/** Presentation only: the server's validation_report and canonical status stay unchanged. */
export function isCurrentWorkflowValidation(
  status: WorkflowVersionValidationStatus,
  report: Record<string, JsonValue> | null,
  contentHash: string,
): boolean {
  return status === 'VALID' && report?.valid === true &&
    typeof report.content_hash === 'string' && report.content_hash === contentHash;
}

function isRecord(value: JsonValue | undefined): value is Record<string, JsonValue> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function errorLabel(value: JsonValue): string {
  if (typeof value === 'string') return value.slice(0, 240);
  if (isRecord(value)) {
    const message = typeof value.message === 'string' ? value.message :
      typeof value.detail === 'string' ? value.detail :
      typeof value.code === 'string' ? value.code : null;
    const location = typeof value.path === 'string' ? value.path : null;
    if (message) return [location, message].filter(Boolean).join(' · ').slice(0, 240);
  }
  return '검증 오류가 있습니다. 전체 보고서에서 자세한 내용을 확인하세요.';
}

export type RequiredBindingIssueReason =
  | 'required_binding_missing'
  | 'required_not_in_properties';

/** Classify PLAN_BINDING_INVALID required-field issues from server details/message. */
export function requiredBindingIssue(error: JsonValue): {
  reason: RequiredBindingIssueReason;
  field: string;
} | null {
  if (!isRecord(error)) return null;
  const details = isRecord(error.details) ? error.details : null;
  const field = details && typeof details.missing_field === 'string' && details.missing_field.trim()
    ? details.missing_field
    : null;
  const reason = details && typeof details.reason === 'string' ? details.reason : null;
  if (field && reason === 'required_binding_missing') {
    return { reason, field };
  }
  if (field && reason === 'required_not_in_properties') {
    return { reason, field };
  }
  // Message fallback only for actual Binding absence — not schema inconsistency.
  const message = typeof error.message === 'string' ? error.message : '';
  const missingMatch = /required field=['"]([^'"]+)['"] binding이 없습니다/.exec(message);
  if (missingMatch?.[1]) {
    return { reason: 'required_binding_missing', field: missingMatch[1] };
  }
  return null;
}

/** @deprecated Prefer requiredBindingIssue — kept for focused missing-binding callers. */
export function missingRequiredBindingField(error: JsonValue): string | null {
  const issue = requiredBindingIssue(error);
  return issue?.reason === 'required_binding_missing' ? issue.field : null;
}

// Exact codes emitted by workflow_version.py and complex_plan_validator.py.
const GUIDANCE = new Map<string, { title: string; action: string; field: string; json?: boolean }>([
  ['PLAN_SCHEMA_INVALID', { title: '실행 계획 구성을 확인하세요.', action: '실행 단계가 하나 이상 있는지, 단계 설정·완료 응답·실행 한도가 올바른지 원본 오류와 함께 확인하세요.', field: '실행 계획 구성', json: true }],
  ['PLAN_SCHEMA_VERSION', { title: '실행 계획 버전이 올바르지 않습니다.', action: '관리자에게 현재 Workflow의 계획 버전과 호환되는 초안인지 확인을 요청하세요.', field: '계획 버전', json: true }],
  ['PLAN_DEFINITION_INVALID', { title: '실행 계획의 데이터 형식이 올바르지 않습니다.', action: '고급 JSON과 원본 오류에서 필수 항목, 값 타입 및 계획 구조를 확인하세요.', field: '계획 JSON', json: true }],
  ['PLAN_STEP_DUPLICATE', { title: '같은 ID의 단계가 중복되어 있습니다.', action: '고급 JSON에서 중복 단계 ID와 해당 ID를 참조하는 연결·입력·응답을 함께 확인하세요.', field: '단계 ID', json: true }],
  ['PLAN_DEPENDENCY_MISSING', { title: '선행 단계 연결을 확인하세요.', action: '존재하지 않는 단계, 자기 자신 또는 중복된 선행 연결이 있는지 확인하세요. 화면에서 수정할 수 없는 연결은 고급 JSON에서 검토하세요.', field: '선행 단계 선택' }],
  ['PLAN_CYCLE_DETECTED', { title: '단계 연결이 순환합니다.', action: '그래프 또는 고급 JSON에서 서로를 기다리는 단계 연결을 확인하세요. 참조 관계를 유지하면서 순환을 제거해야 합니다.', field: '단계 연결', json: true }],
  ['PLAN_LIMIT_EXCEEDED', { title: '실행 한도를 초과했거나 한도가 올바르지 않습니다.', action: '단계 수, 실행 시간, 병렬·반복 한도 및 반복 본문의 전체 실행 수를 원본 오류와 대조하세요. 무조건 한도를 늘리지 마세요.', field: '실행 한도', json: true }],
  ['PLAN_BINDING_INVALID', { title: '입력값 또는 이전 단계 결과 참조를 확인하세요.', action: '필수 입력 이름이 비어 있지 않은지, 참조 종류·실행 입력 이름·선행 단계 연결·데이터 경로·반복 범위가 올바른지 확인하세요. 선택 입력은 비워 둘 수 있습니다. 비밀값은 직접 입력하지 마세요.', field: '입력 바인딩 및 참조' }],
  ['PLAN_CONDITION_INVALID', { title: '조건식 또는 실행 분기를 확인하세요.', action: '판단 대상, 비교값 타입, 데이터 경로와 조건 단계 연결을 확인하세요. 복합 조건과 반복 조건은 고급 JSON에서 확인하세요.', field: '조건식 및 실행 조건' }],
  ['WORKFLOW_TOOL_CONFIG_INVALID', { title: '도구 단계 설정이 올바르지 않습니다.', action: '고정 도구 버전과 입력 바인딩 설정을 확인하세요. 시각 화면에서 수정할 수 없는 항목은 고급 JSON에서 검토하세요.', field: '도구 버전 및 입력 바인딩' }],
  ['WORKFLOW_TOOL_VERSION_NOT_FOUND', { title: '지정된 도구 버전을 찾을 수 없습니다.', action: 'MCP 도구 관리에서 해당 버전을 확인하세요. 대체가 필요하면 적합한 활성 도구 및 버전을 명시적으로 선택하고 기존 연결과 입력을 다시 확인하세요.', field: '고정 도구 버전' }],
  ['WORKFLOW_TOOL_VERSION_INVALID', { title: '지정된 도구 버전이 유효하지 않습니다.', action: 'MCP 도구 관리에서 지정 버전의 검증 상태를 확인하세요. 현재 버전으로 자동 교체되지 않습니다.', field: '고정 도구 버전' }],
  ['WORKFLOW_APPROVAL_CONFIG_INVALID', { title: '승인 단계 설정을 확인하세요.', action: '승인 정책 참조가 올바른지 확인하고 지원되는 활성 승인 정책을 선택하세요.', field: '승인 정책' }],
  ['WORKFLOW_APPROVAL_POLICY_NOT_FOUND', { title: '지정된 승인 정책을 찾을 수 없습니다.', action: '승인 정책 관리에서 정책을 확인하고 허용된 활성 정책을 선택하세요.', field: '승인 정책' }],
  ['WORKFLOW_APPROVAL_POLICY_INACTIVE', { title: '지정된 승인 정책이 비활성 상태입니다.', action: '관리자에게 정책 상태를 확인하거나 허용된 활성 정책을 선택하세요. 기존 정책을 임의로 활성화하지 마세요.', field: '승인 정책' }],
  ['WORKFLOW_INPUT_SCHEMA_INVALID', { title: 'Workflow 입력 형식이 올바르지 않습니다.', action: '관리자에게 버전의 입력 스키마가 JSON 객체인지 확인을 요청하세요. 계획 JSON과 별도 버전 설정입니다.', field: '버전 입력 스키마' }],
  ['WORKFLOW_OUTPUT_SCHEMA_INVALID', { title: 'Workflow 출력 형식이 올바르지 않습니다.', action: '관리자에게 버전의 출력 스키마가 JSON 객체인지 확인을 요청하세요. 계획 JSON과 별도 버전 설정입니다.', field: '버전 출력 스키마' }],
  ['WORKFLOW_POLICY_DEFAULTS_INVALID', { title: 'Workflow 기본 정책 형식이 올바르지 않습니다.', action: '관리자에게 버전의 기본 정책이 JSON 객체인지 확인을 요청하세요.', field: '버전 기본 정책' }],
  ['WORKFLOW_PLAN_SOURCE_INVALID', { title: '실행 계획의 출처가 올바르지 않습니다.', action: '고급 JSON에서 source.type이 WORKFLOW인지 확인하세요.', field: '계획 출처', json: true }],
  ['WORKFLOW_PLAN_SOURCE_MISMATCH', { title: '계획의 Workflow 참조가 현재 Workflow와 일치하지 않습니다.', action: '원본 오류에서 소유 Workflow와 계획 출처를 확인하세요. 다른 Workflow의 ID를 임의로 연결하지 마세요.', field: '계획 출처', json: true }],
  ['WORKFLOW_TOOL_REFS_MISMATCH', { title: '저장된 도구 참조 정보가 계획과 일치하지 않습니다.', action: '서버 검증을 다시 실행하고 같은 문제가 발생하면 관리자에게 원본 오류를 전달하세요.', field: '도구 참조 정보' }],
]);

export function workflowValidationLabel(status: WorkflowVersionValidationStatus, report: Record<string, JsonValue> | null, contentHash: string, dirty: boolean): string {
  if (dirty) return '미저장 변경 사항';
  if (isCurrentWorkflowValidation(status, report, contentHash)) return '통과';
  if (status === 'INVALID' && report?.valid === false && report.content_hash === contentHash) return '실패';
  return report ? '결과 확인 필요' : '미검증';
}

export default function WorkflowValidationReport({ report, status, contentHash, dirty, readOnly = false, steps, onFocusStep, onOpenJson }: Props) {
  const [expanded, setExpanded] = useState(false);
  const current = isCurrentWorkflowValidation(status, report, contentHash);
  const matched = typeof report.content_hash === 'string' && report.content_hash === contentHash;
  const failed = !dirty && matched && status === 'INVALID' && report.valid === false;
  const success = !dirty && current;
  const actionable = failed && !readOnly;
  const checks = isRecord(report.checks) ? Object.entries(report.checks) : [];
  const errors = Array.isArray(report.errors) ? report.errors : [];
  const title = dirty
    ? '변경된 초안은 아직 검증되지 않았습니다'
    : success ? '워크플로 검증 완료' :
      failed ? '워크플로 검증 실패' : '검증 결과를 다시 확인해 주세요';
  const detail = readOnly
    ? success ? '저장된 버전과 일치하는 서버 검증 결과입니다.' : '저장된 서버 검증 결과입니다. 이 버전은 조회 전용이며 여기서 다시 검증하거나 수정할 수 없습니다.'
    : dirty
    ? '아래 결과는 저장된 이전 계획에 대한 것입니다. 초안을 저장한 뒤 다시 검증하세요.'
    : success ? '현재 저장된 버전의 서버 검증을 통과했습니다. 검증만으로 실행되거나 게시되지는 않습니다.'
      : failed ? '서버가 검증 오류를 보고했습니다. 아래 항목을 확인하고 수정한 뒤 다시 검증하세요.'
        : '현재 버전의 검증 상태와 보고서가 일치하지 않거나 확인 정보가 부족합니다. 다시 검증하세요.';

  return (
    <section aria-label="마지막 서버 검증 결과"
      className="rounded-xl border border-slate-200 bg-white p-4 space-y-3">
      <div className="flex items-start gap-2">
        {success
          ? <CheckCircle2 size={20} className="shrink-0 text-green-600" aria-hidden="true" />
          : failed
            ? <AlertTriangle size={20} className="shrink-0 text-red-600" aria-hidden="true" />
            : <Info size={20} className="shrink-0 text-amber-600" aria-hidden="true" />}
        <div className="min-w-0 space-y-1">
          <h2 className="font-semibold text-sm text-slate-800">{title}</h2>
          <p className="text-xs text-slate-600">{detail}</p>
        </div>
      </div>
      {checks.length > 0 && (
        <div aria-label="서버 검증 항목" className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
          {checks.map(([key, result]) => {
            const ok = result === 'OK';
            return (
              <div key={key} className="flex items-center gap-2 rounded-lg bg-slate-50 border border-slate-100 p-2 text-xs">
                {ok
                  ? <CheckCircle2 size={14} className="shrink-0 text-green-600" aria-hidden="true" />
                  : <AlertTriangle size={14} className="shrink-0 text-amber-600" aria-hidden="true" />}
                <span className="min-w-0 break-words text-slate-700">{CHECK_LABELS[key] ?? key}</span>
                <span className="ml-auto shrink-0 text-slate-500">{ok ? '정상' : result === 'SKIPPED' ? '미검사' : '확인 필요'}</span>
              </div>
            );
          })}
        </div>
      )}
      {errors.length > 0 && (
        <div className="rounded-lg border border-red-100 bg-red-50 p-3 text-xs text-red-800 space-y-2">
          <p className="font-medium">검증 오류 {errors.length}건</p>
          {!actionable && <p>아래 항목은 저장된 보고서의 내용입니다. 현재 편집본의 수정 위치로 자동 연결하지 않습니다.</p>}
          {actionable && <p>오류 위치와 원인을 확인 → 필요한 설정 수정 → 초안 저장 → 서버 검증 순서로 진행하세요.</p>}
          <ul className="space-y-2">
            {errors.slice(0, expanded ? errors.length : 5).map((error, index) => {
              const row = isRecord(error) ? error : null;
              const code = typeof row?.code === 'string' ? row.code : '';
              const stepId = typeof row?.step_id === 'string' ? row.step_id : null;
              const step = matched && !dirty && stepId && steps && steps.filter(item => item.id === stepId).length === 1
                ? steps.find(item => item.id === stepId) : undefined;
              const guide = GUIDANCE.get(code);
              const bindingIssue = code === 'PLAN_BINDING_INVALID' ? requiredBindingIssue(error) : null;
              const action = bindingIssue?.reason === 'required_binding_missing'
                ? `누락된 필수 입력 "${bindingIssue.field}"에 직접 입력, 실행 입력값 또는 이전 단계 결과 연결을 설정한 뒤 초안을 저장하고 다시 검증하세요. 선택 입력은 비워 둘 수 있습니다.`
                : bindingIssue?.reason === 'required_not_in_properties'
                  ? `고정 도구 버전의 입력 스키마에서 필수 항목 "${bindingIssue.field}"이(가) properties에 없습니다. 관리자에게 Tool 입력 스키마를 확인하도록 요청하세요. Workflow에서 임의로 필드를 추가해 우회하지 마세요.`
                  : (guide?.action ?? '원본 오류를 확인하고 필요한 설정을 검토하세요. 해결하기 어렵다면 관리자에게 오류 코드를 전달하세요.');
              return <li key={index} className="rounded-md border border-red-100 bg-white p-3 space-y-1 break-words">
                <h3 className="font-semibold">{guide?.title ?? '서버 검증 오류를 확인하세요.'}</h3>
                {step && <p>오류 단계: {step.name} ({step.id})</p>}
                {!step && stepId && <p>보고서의 단계 ID: {stepId} (시각 편집 위치를 확인할 수 없음)</p>}
                {bindingIssue?.reason === 'required_binding_missing' && <p>누락된 필수 입력: {bindingIssue.field}</p>}
                {bindingIssue?.reason === 'required_not_in_properties' && <p>스키마 불일치 필수 항목: {bindingIssue.field}</p>}
                {guide && <p>확인 항목: {guide.field}</p>}
                {actionable && <p className="text-slate-700">{action}</p>}
                {actionable && step && onFocusStep && <button type="button" className="rounded border border-indigo-200 px-2 py-1 text-indigo-700"
                  onClick={() => onFocusStep(step.id)}>해당 단계로 이동: {step.name}</button>}
                {actionable && onOpenJson && (guide?.json || (stepId !== null && !step)) &&
                  <button type="button" className="rounded border border-slate-300 px-2 py-1 text-slate-700" onClick={onOpenJson}>고급 JSON 확인</button>}
                <details className="text-slate-600">
                  <summary className="cursor-pointer">원본 오류 상세</summary>
                  {code && <p className="font-mono">{code}</p>}
                  <p>{errorLabel(error)}</p>
                </details>
              </li>;
            })}
          </ul>
          {errors.length > 5 && <button type="button" aria-expanded={expanded} className="underline" onClick={() => setExpanded(previous => !previous)}>
            {expanded ? '오류 목록 접기' : `나머지 ${errors.length - 5}건 보기`}
          </button>}
        </div>
      )}
      <details className="rounded-md border border-slate-200 p-3 text-xs">
        <summary className="cursor-pointer font-medium text-slate-700">
          전체 서버 검증 보고서 (JSON)
        </summary>
        <pre className="mt-3 max-h-80 overflow-auto whitespace-pre-wrap break-all font-mono text-slate-600">
          {JSON.stringify(report, null, 2)}
        </pre>
      </details>
    </section>
  );
}
