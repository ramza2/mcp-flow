import { render, screen } from '@testing-library/react';
import type { JsonValue } from '@/api/types';
import { describe, expect, it, vi } from 'vitest';
import userEvent from '@testing-library/user-event';
import WorkflowValidationReport, {
  isCurrentWorkflowValidation,
  missingRequiredBindingField,
  requiredBindingIssue,
  workflowValidationLabel,
} from '@/screens/build/WorkflowValidationReport';

const hash = 'saved-plan-hash';
const successReport = {
  valid: true,
  content_hash: hash,
  checks: {
    plan_schema: 'OK',
    static_plan: 'OK',
    tool_versions: 'OK',
    approval_policies: 'OK',
  },
  errors: [],
  schema_version: '1.0',
};

describe('Workflow validation result — Korean beginner view', () => {
  it('shows success only with exact server status and matching saved content hash', () => {
    expect(isCurrentWorkflowValidation('VALID', successReport, hash)).toBe(true);
    expect(isCurrentWorkflowValidation('INVALID', successReport, hash)).toBe(false);
    expect(isCurrentWorkflowValidation('VALID', successReport, 'different')).toBe(false);
    expect(isCurrentWorkflowValidation('VALID', null, hash)).toBe(false);
    render(<WorkflowValidationReport report={successReport} status="VALID" contentHash={hash} dirty={false} />);
    expect(screen.getByRole('heading', { name: '워크플로 검증 완료' })).toBeInTheDocument();
    expect(screen.getByLabelText('서버 검증 항목')).toHaveTextContent('계획 데이터 형식');
    expect(screen.getByLabelText('서버 검증 항목')).toHaveTextContent('실행 단계 및 연결');
    expect(screen.getByLabelText('서버 검증 항목')).toHaveTextContent('도구 버전');
    expect(screen.getByLabelText('서버 검증 항목')).toHaveTextContent('승인 정책');
    const details = screen.getByText('전체 서버 검증 보고서 (JSON)').closest('details');
    expect(details).not.toBeNull();
    expect(details).not.toHaveAttribute('open');
    expect(details?.querySelector('pre')).toHaveTextContent('"content_hash": "saved-plan-hash"');
  });

  it('never calls an outdated VALID report a passing validation', () => {
    render(<WorkflowValidationReport report={successReport} status="VALID" contentHash="different" dirty={false} />);
    expect(screen.getByText('검증 결과를 다시 확인해 주세요')).toBeInTheDocument();
    expect(screen.queryByText('워크플로 검증 완료')).not.toBeInTheDocument();
  });

  it('labels old evidence as old when the editor has unsaved changes', () => {
    render(<WorkflowValidationReport report={successReport} status="VALID" contentHash={hash} dirty />);
    expect(screen.getByText('변경된 초안은 아직 검증되지 않았습니다')).toBeInTheDocument();
    expect(screen.getByText(/저장된 이전 계획/)).toBeInTheDocument();
    expect(screen.queryByText('워크플로 검증 완료')).not.toBeInTheDocument();
  });

  it('summarizes server errors without dropping unknown report fields', () => {
    const report: Record<string, JsonValue> = {
      valid: false,
      content_hash: hash,
      checks: { plan_schema: 'OK', static_plan: 'FAILED', other_check: { reason: 'needs-review' } },
      errors: [
        { path: '/steps/0', message: '도구 버전이 없습니다.', code: 'TOOL_VERSION_MISSING' },
        '연결을 검토하세요.',
        { unexpected: true },
      ],
      extra_metadata: { retained: true },
    };
    render(<WorkflowValidationReport report={report} status="INVALID" contentHash={hash} dirty={false} />);
    expect(screen.getByRole('heading', { name: '워크플로 검증 실패' })).toBeInTheDocument();
    expect(screen.getByText('검증 오류 3건')).toBeInTheDocument();
    expect(screen.getByText('/steps/0 · 도구 버전이 없습니다.')).toBeInTheDocument();
    expect(screen.getByText('연결을 검토하세요.')).toBeInTheDocument();
    expect(screen.getByLabelText('서버 검증 항목')).toHaveTextContent('other_check');
    expect(screen.getByLabelText('서버 검증 항목')).toHaveTextContent('확인 필요');
    const details = screen.getByText('전체 서버 검증 보고서 (JSON)').closest('details');
    expect(details?.querySelector('pre')).toHaveTextContent('"extra_metadata"');
  });

  it('does not show a valid-looking result for an INVALID status with old success evidence', () => {
    render(<WorkflowValidationReport report={successReport} status="INVALID" contentHash={hash} dirty={false} />);
    expect(screen.getByText('검증 결과를 다시 확인해 주세요')).toBeInTheDocument();
    expect(screen.queryByText('워크플로 검증 완료')).not.toBeInTheDocument();
    expect(screen.queryByText('워크플로 검증 실패')).not.toBeInTheDocument();
  });

  it('uses actual server code and exact step_id, not guessed paths', async () => {
    const user = userEvent.setup();
    const onFocusStep = vi.fn();
    const report: Record<string, JsonValue> = { valid: false, content_hash: hash, errors: [
      { code: 'PLAN_BINDING_INVALID', message: 'STEP_OUTPUT must be an ancestor', step_id: 'b' },
      { code: 'PLAN_DEPENDENCY_MISSING', message: 'missing', step_id: 'missing' },
      { code: 'FUTURE_CODE', message: 'unknown', path: '/steps/0' },
    ] };
    render(<WorkflowValidationReport report={report} status="INVALID" contentHash={hash} dirty={false}
      steps={[{ id: 'b', name: '결과 정리' }]} onFocusStep={onFocusStep} />);
    expect(screen.getByText('입력값 또는 이전 단계 결과 참조를 확인하세요.')).toBeInTheDocument();
    expect(screen.getByText('오류 단계: 결과 정리 (b)')).toBeInTheDocument();
    expect(screen.getByText('PLAN_BINDING_INVALID')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: /해당 단계로 이동/ })).toHaveLength(1);
    await user.click(screen.getByRole('button', { name: '해당 단계로 이동: 결과 정리' }));
    expect(onFocusStep).toHaveBeenCalledTimes(1);
    expect(onFocusStep).toHaveBeenCalledWith('b');
  });

  it('names missing required binding fields and focuses the affected step', async () => {
    const user = userEvent.setup();
    const onFocusStep = vi.fn();
    expect(requiredBindingIssue({
      code: 'PLAN_BINDING_INVALID',
      message: "required field='pet_id' binding이 없습니다.",
      step_id: 'get_pet',
      details: { missing_field: 'pet_id', step_id: 'get_pet', reason: 'required_binding_missing' },
    })).toEqual({ reason: 'required_binding_missing', field: 'pet_id' });
    expect(missingRequiredBindingField({
      code: 'PLAN_BINDING_INVALID',
      message: "required field='owner_id' binding이 없습니다.",
    })).toBe('owner_id');
    expect(missingRequiredBindingField({
      code: 'PLAN_BINDING_INVALID',
      message: 'STEP_OUTPUT must be an ancestor',
    })).toBeNull();

    const report: Record<string, JsonValue> = {
      valid: false,
      content_hash: hash,
      errors: [{
        code: 'PLAN_BINDING_INVALID',
        message: "required field='pet_id' binding이 없습니다.",
        step_id: 'get_pet',
        details: { missing_field: 'pet_id', step_id: 'get_pet', reason: 'required_binding_missing' },
      }],
    };
    render(<WorkflowValidationReport report={report} status="INVALID" contentHash={hash} dirty={false}
      steps={[{ id: 'get_pet', name: '반려동물 조회' }]} onFocusStep={onFocusStep} />);
    expect(screen.getByText('누락된 필수 입력: pet_id')).toBeInTheDocument();
    expect(screen.getByText(/누락된 필수 입력 "pet_id"/)).toBeInTheDocument();
    expect(screen.getByText('오류 단계: 반려동물 조회 (get_pet)')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '해당 단계로 이동: 반려동물 조회' }));
    expect(onFocusStep).toHaveBeenCalledWith('get_pet');
  });

  it('does not treat required_not_in_properties as a user binding omission', () => {
    const onFocusStep = vi.fn();
    expect(requiredBindingIssue({
      code: 'PLAN_BINDING_INVALID',
      message: "required field='pet_id'가 properties에 없습니다.",
      details: { missing_field: 'pet_id', reason: 'required_not_in_properties' },
    })).toEqual({ reason: 'required_not_in_properties', field: 'pet_id' });
    expect(missingRequiredBindingField({
      code: 'PLAN_BINDING_INVALID',
      message: "required field='pet_id'가 properties에 없습니다.",
      details: { missing_field: 'pet_id', reason: 'required_not_in_properties' },
    })).toBeNull();
    expect(missingRequiredBindingField({
      code: 'PLAN_BINDING_INVALID',
      message: "required field='pet_id'가 properties에 없습니다.",
    })).toBeNull();

    const report: Record<string, JsonValue> = {
      valid: false,
      content_hash: hash,
      errors: [{
        code: 'PLAN_BINDING_INVALID',
        message: "required field='pet_id'가 properties에 없습니다.",
        step_id: 'get_pet',
        details: { missing_field: 'pet_id', step_id: 'get_pet', reason: 'required_not_in_properties' },
      }],
    };
    render(<WorkflowValidationReport report={report} status="INVALID" contentHash={hash} dirty={false}
      steps={[{ id: 'get_pet', name: '반려동물 조회' }]} onFocusStep={onFocusStep} />);
    expect(screen.getByText('스키마 불일치 필수 항목: pet_id')).toBeInTheDocument();
    expect(screen.getByText(/관리자에게 Tool 입력 스키마를 확인/)).toBeInTheDocument();
    expect(screen.queryByText('누락된 필수 입력: pet_id')).not.toBeInTheDocument();
    expect(screen.queryByText(/누락된 필수 입력 "pet_id"/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '해당 단계로 이동: 반려동물 조회' })).toBeInTheDocument();
  });

  it('suppresses remediation links for old, dirty, published or ambiguous reports', () => {
    const report = { valid: false, content_hash: hash, errors: [{ code: 'PLAN_LIMIT_EXCEEDED', message: 'limit', step_id: 'x' }] };
    const steps = [{ id: 'x', name: '단계' }];
    const onFocusStep = vi.fn(), onOpenJson = vi.fn();
    const props = { report, status: 'INVALID' as const, contentHash: hash, steps, onFocusStep, onOpenJson };
    const { rerender } = render(<WorkflowValidationReport {...props} dirty={true} />);
    expect(screen.queryByRole('button', { name: /해당 단계로 이동|고급 JSON 확인/ })).not.toBeInTheDocument();
    rerender(<WorkflowValidationReport {...props} dirty={false} contentHash="old" />);
    expect(screen.queryByText('워크플로 검증 실패')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /해당 단계로 이동|고급 JSON 확인/ })).not.toBeInTheDocument();
    rerender(<WorkflowValidationReport {...props} dirty={false} readOnly />);
    expect(screen.queryByRole('button', { name: /해당 단계로 이동|고급 JSON 확인/ })).not.toBeInTheDocument();
    rerender(<WorkflowValidationReport {...props} dirty={false} steps={[...steps, ...steps]} />);
    expect(screen.queryByRole('button', { name: /해당 단계로 이동/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '고급 JSON 확인' })).toBeInTheDocument();
    expect(onFocusStep).not.toHaveBeenCalled();
  });

  it('distinguishes unvalidated, current failure, stale and dirty status', () => {
    const report = { valid: false, content_hash: hash };
    expect(workflowValidationLabel('INVALID', null, hash, false)).toBe('미검증');
    expect(workflowValidationLabel('INVALID', report, hash, false)).toBe('실패');
    expect(workflowValidationLabel('INVALID', report, 'new', false)).toBe('결과 확인 필요');
    expect(workflowValidationLabel('INVALID', report, hash, true)).toBe('미저장 변경 사항');
    expect(workflowValidationLabel('VALID', successReport, hash, false)).toBe('통과');
  });

  it('allows expanding every issue and labels skipped checks honestly', async () => {
    const user = userEvent.setup();
    const report = { valid: false, content_hash: hash, checks: { static_plan: 'SKIPPED' }, errors: Array.from({ length: 7 }, (_, i) => ({ code: 'PLAN_SCHEMA_INVALID', message: 'issue ' + i })) };
    render(<WorkflowValidationReport report={report} status="INVALID" contentHash={hash} dirty={false} />);
    expect(screen.getByText('미검사')).toBeInTheDocument();
    expect(screen.queryByText('issue 6')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '나머지 2건 보기' }));
    expect(screen.getByText('issue 6')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '오류 목록 접기' }));
    expect(screen.queryByText('issue 6')).not.toBeInTheDocument();
  });

  it('supports sparse/unknown server report shapes without throwing', () => {
    render(<WorkflowValidationReport report={{ valid: false, unexpected: null }} status="INVALID" contentHash={hash} dirty={false} />);
    expect(screen.getByText('검증 결과를 다시 확인해 주세요')).toBeInTheDocument();
    expect(screen.queryByLabelText('서버 검증 항목')).not.toBeInTheDocument();
  });
});
