import { useEffect, useRef, useState } from 'react';
import { useNavigate, useParams } from 'react-router';
import { ArrowLeft, CheckCircle, Save, ShieldCheck } from 'lucide-react';
import PageHeader from '../../components/ui/PageHeader';
import Button from '../../components/ui/Button';
import { ConfirmDialog } from '../../components/ui/Dialog';
import { ErrorState, InlineAlert, LoadingSkeleton } from '../../components/ui/EmptyState';
import { getWorkflow, getWorkflowVersion, saveWorkflowPlan, validateWorkflowVersion, type WorkflowDto, type WorkflowVersionDto } from '../../api/workflows';
import { isAbortError, isApiError } from '../../api/client';
import type { JsonValue } from '../../api/types';
import { labelWorkflowVersionStatus } from '../../domain';
import WorkflowVisualEditor, { getVisualSteps } from './WorkflowVisualEditor';
import WorkflowValidationReport, { isCurrentWorkflowValidation, workflowValidationLabel } from './WorkflowValidationReport';

/** Both editor modes round-trip the exact server Plan JSON; visual mode only patches known fields. */
export default function WorkflowPlanEditor() {
  const { workflowId, versionId } = useParams();
  const navigate = useNavigate();
  const [workflow, setWorkflow] = useState<WorkflowDto | null>(null);
  const [version, setVersion] = useState<WorkflowVersionDto | null>(null);
  const [source, setSource] = useState('');
  const [savedSource, setSavedSource] = useState('');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [validating, setValidating] = useState(false);
  const inFlight = useRef(false);
  const [leaveOpen, setLeaveOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [mode, setMode] = useState<'visual' | 'json'>('visual');
  const [focusStep, setFocusStep] = useState<{ id: string; request: number } | null>(null);
  const jsonRef = useRef<HTMLTextAreaElement>(null);
  const [jsonFocus, setJsonFocus] = useState(0);
  useEffect(() => { if (mode === 'json' && jsonFocus) jsonRef.current?.focus(); }, [mode, jsonFocus]);

  useEffect(() => {
    if (!workflowId || !versionId) return;
    const controller = new AbortController();
    let cancelled = false;
    setLoading(true);
    setError(null);
    setFocusStep(null);
    setJsonFocus(0);
    Promise.all([
      getWorkflow(workflowId, controller.signal),
      getWorkflowVersion(workflowId, versionId, controller.signal),
    ]).then(([workflowRow, versionRow]) => {
      if (cancelled) return;
      const text = JSON.stringify(versionRow.plan_definition, null, 2);
      setWorkflow(workflowRow);
      setVersion(versionRow);
      setSource(text);
      setSavedSource(text);
    }).catch(err => {
      if (cancelled || isAbortError(err)) return;
      setError(isApiError(err) ? err.message : '실행 계획을 불러오지 못했습니다.');
    }).finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; controller.abort(); };
  }, [workflowId, versionId]);

  const readOnly = version?.status !== 'DRAFT';
  const dirty = source !== savedSource;
  const currentValidation = version
    ? isCurrentWorkflowValidation(version.validation_status, version.validation_report, version.content_hash)
    : false;
  const visualPlan = (() => {
    try {
      const parsed: unknown = JSON.parse(source);
      return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
        ? parsed as Record<string, JsonValue> : null;
    } catch { return null; }
  })();

  const stepCount = Array.isArray(visualPlan?.steps) ? visualPlan.steps.length : null;
  const busy = saving || validating;
  const validationLabel = version ? workflowValidationLabel(version.validation_status, version.validation_report, version.content_hash, dirty) : '미검증';
  const reportSteps = visualPlan && !dirty ? getVisualSteps(visualPlan) ?? [] : [];
  const nextAction = readOnly ? '이 버전은 조회 전용입니다. 수정하려면 상세 화면에서 새 초안을 생성하세요.'
    : !visualPlan ? '고급 JSON에서 계획 형식을 수정하세요.'
    : stepCount === 0 ? '왼쪽에서 사용할 도구를 선택해 첫 실행 단계를 추가하세요.'
    : dirty ? '변경 내용을 초안 저장한 뒤 서버 검증을 실행하세요.'
    : currentValidation ? '현재 저장본은 검증되었습니다. 상세 화면에서 게시 여부를 결정하세요.'
    : validationLabel === '실패' ? '검증 보고서의 오류 위치와 수정 방법을 확인하세요.'
    : '서버 검증을 실행하고 보고서에서 오류를 확인하세요.';

  const parsePlan = (): Record<string, JsonValue> | null => {
    try {
      const parsed: unknown = JSON.parse(source);
      if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
        setError('실행 계획은 JSON 객체여야 합니다.');
        return null;
      }
      return parsed as Record<string, JsonValue>;
    } catch {
      setError('JSON 문법이 잘못되었습니다. 괄호와 쉼표를 확인하세요.');
      return null;
    }
  };

  const save = async () => {
    if (!workflowId || !versionId || readOnly || inFlight.current || saving || validating) return;
    setError(null);
    setSuccess(null);
    const plan = parsePlan();
    if (!plan) return;
    inFlight.current = true;
    setSaving(true);
    try {
      // Preflight detects most stale-tab overwrites. The current API does not
      // expose an atomic If-Match for WorkflowVersion plan updates.
      const latest = await getWorkflowVersion(workflowId, versionId);
      if (latest.status !== 'DRAFT' || latest.content_hash !== version?.content_hash) {
        setError('다른 곳에서 버전이 변경되었거나 게시되었습니다. 상세 화면으로 돌아가 최신 버전을 확인하세요.');
        return;
      }
      const result = await saveWorkflowPlan(workflowId, versionId, plan);
      const normalized = JSON.stringify(result.plan_definition, null, 2);
      setVersion(result);
      setSource(normalized);
      setSavedSource(normalized);
      setSuccess('초안을 서버에 저장했습니다. 저장 후 검증 상태는 미검증(INVALID)으로 초기화됩니다.');
    } catch (err) {
      setError(isApiError(err) ? err.message : '실행 계획 저장에 실패했습니다.');
    } finally { inFlight.current = false; setSaving(false); }
  };

  const validate = async () => {
    if (!workflowId || !versionId || readOnly || dirty || inFlight.current || saving || validating) return;
    setError(null);
    setSuccess(null);
    inFlight.current = true;
    setValidating(true);
    try {
      const latest = await getWorkflowVersion(workflowId, versionId);
      if (latest.status !== 'DRAFT' || latest.content_hash !== version?.content_hash) {
        setError('서버 버전이 변경되었습니다. 다시 불러온 뒤 검증해 주세요.');
        return;
      }
      const result = await validateWorkflowVersion(workflowId, versionId);
      if (result.content_hash !== latest.content_hash) {
        setError('검증 결과가 현재 저장본과 일치하지 않습니다. 상세 화면에서 최신 상태를 확인하세요.');
        return;
      }
      setVersion(prev => prev ? { ...prev, validation_status: result.validation_status, validation_report: result.validation_report } : prev);
      if (result.content_hash === latest.content_hash && isCurrentWorkflowValidation(result.validation_status, result.validation_report, result.content_hash)) {
        setSuccess('서버 검증을 통과했습니다. 검증만으로 게시되거나 실행되지는 않습니다.');
      } else if (result.validation_status === 'VALID') {
        setError('검증 결과가 현재 저장본과 일치하지 않거나 보고서가 누락되었습니다. 상세 화면에서 최신 상태를 확인하세요.');
      } else {
        setError('서버 검증에 실패했습니다. 아래 검증 보고서를 확인하고 수정하세요.');
      }
    } catch (err) {
      setError(isApiError(err) ? err.message : '실행 계획 검증에 실패했습니다.');
    } finally { inFlight.current = false; setValidating(false); }
  };

  if (loading) return <div className="p-6"><LoadingSkeleton rows={6} /></div>;
  if (!workflow || !version || !workflowId) return (
    <div className="p-6 space-y-4">
      <ErrorState message={error ?? '워크플로 또는 버전을 찾을 수 없습니다.'} />
      <Button variant="outline" onClick={() => navigate('/workflows')}>워크플로 목록으로</Button>
    </div>
  );

  return (
    <div>
      <PageHeader
        title={`${workflow.name} · v${version.version_no} ${readOnly ? '조회' : '초안 편집'}`}
        description={`버전 상태: ${labelWorkflowVersionStatus(version.status)} · 서버 검증: ${validationLabel}`}
        actions={(
          <div className="flex gap-2">
            <Button variant="outline" icon={<ArrowLeft size={13} />} disabled={busy} onClick={() => { if (dirty && !readOnly) setLeaveOpen(true); else navigate(`/workflows/${workflowId}`); }}>상세로</Button>
            {!readOnly && <>
              <Button variant="outline" icon={<ShieldCheck size={13} />} disabled={dirty || saving || validating} loading={validating} onClick={() => { void validate(); }}>서버 검증</Button>
              <Button icon={<Save size={13} />} disabled={!dirty || saving || validating} loading={saving} onClick={() => { void save(); }}>초안 저장</Button>
            </>}
          </div>
        )}
      />
      <div className={`p-6 space-y-4 ${mode === 'visual' ? 'max-w-[1800px]' : 'max-w-6xl'}`}>
        {error && <InlineAlert type="error" message={error} />}
        {success && <div role="status" className="flex gap-2 text-sm text-green-700"><CheckCircle size={17} />{success}</div>}
        <InlineAlert type="info" message={readOnly ? "실제 서버 Execution Plan v1의 저장된 내용을 조회합니다. 시각 화면 또는 고급 JSON에서 확인할 수 있습니다." : "실제 서버 Execution Plan v1입니다. 시각 편집은 지원되는 필드만 변경하고, 고급 JSON에서는 전체 계획을 편집할 수 있습니다. 비밀번호·토큰 등 비밀값은 직접 입력하지 마세요(SECRET_REF 사용)."} />
        {readOnly && <InlineAlert type="warning" message="게시되었거나 폐기된 버전은 변경할 수 없습니다. 새 초안 버전을 생성하세요." />}
        {dirty && <InlineAlert type="warning" message="저장되지 않은 변경 사항이 있습니다. 서버 검증 전에 먼저 초안을 저장하세요." />}
        <section aria-label={readOnly ? "실행 계획 조회 안내" : "초안 작성 안내"} className="rounded-xl border border-slate-200 bg-white p-4 space-y-2">
          <h2 className="text-sm font-semibold text-slate-800">{readOnly ? "실행 계획 조회" : "초안 작성 순서"}</h2>
          {!readOnly && <p className="text-xs text-slate-600">도구·연결·입력값 설정 → 완료 응답 확인 → 초안 저장 → 서버 검증</p>}
          <p className="text-xs text-slate-600">실행 단계: {stepCount === null ? "확인 불가" : `${stepCount}개`} · {dirty ? "미저장" : "저장본"} · {currentValidation && !dirty ? "현재 저장본 검증 통과" : validationLabel}</p>
          <p className="text-sm font-medium text-indigo-800" data-testid="workflow-editor-next-action">{nextAction}</p>
          {!readOnly && <p className="text-xs text-slate-500">위 안내는 편집 상태를 설명합니다. 실제 게시·실행 가능 여부는 서버의 검증 및 권한 정책에 따릅니다.</p>}
        </section>
        <div className="flex gap-2" role="group" aria-label="편집 방식">
          <button type="button" aria-pressed={mode === 'visual'} className={`rounded-md border px-3 py-2 text-sm ${mode === 'visual' ? 'bg-indigo-50 border-indigo-500 text-indigo-700' : 'border-slate-300'}`} onClick={() => setMode('visual')}>시각 편집</button>
          <button type="button" aria-pressed={mode === 'json'} className={`rounded-md border px-3 py-2 text-sm ${mode === 'json' ? 'bg-indigo-50 border-indigo-500 text-indigo-700' : 'border-slate-300'}`} onClick={() => { setFocusStep(null); setMode('json'); }}>고급 JSON</button>
        </div>
        {mode === 'visual' ? (visualPlan ? (
          <WorkflowVisualEditor
            plan={visualPlan} readOnly={readOnly || saving || validating}
            focusStep={focusStep}
            onChange={next => { setSource(JSON.stringify(next, null, 2)); setError(null); setSuccess(null); }}
          />
        ) : <InlineAlert type="warning" message="현재 JSON을 해석할 수 없어 시각 편집을 표시하지 못합니다. 고급 JSON에서 문법을 수정해 주세요." />) : <>
          <label htmlFor="workflow-plan-json" className="block text-sm font-semibold text-slate-700">실행 계획 JSON</label>
          <textarea
            ref={jsonRef} id="workflow-plan-json" aria-label="실행 계획 JSON" spellCheck={false}
            className="w-full min-h-96 rounded-md border border-slate-300 p-3 font-mono text-xs leading-relaxed focus:border-indigo-500 focus:outline-none focus:ring-1 focus:ring-indigo-500 disabled:bg-slate-50"
            value={source} disabled={readOnly || saving || validating} onChange={event => { setSource(event.target.value); setError(null); setSuccess(null); }}
          />
        </>}
        {version.validation_report && (
          <WorkflowValidationReport
            report={version.validation_report}
            status={version.validation_status}
            contentHash={version.content_hash}
            dirty={dirty}
            readOnly={readOnly}
            steps={reportSteps}
            onFocusStep={busy ? undefined : id => {
              if (readOnly || dirty || validationLabel !== '실패' || !reportSteps.some(step => step.id === id)) return;
              setFocusStep(previous => ({ id, request: (previous?.request ?? 0) + 1 }));
              setMode('visual');
            }}
            onOpenJson={busy ? undefined : () => {
              if (readOnly || dirty || validationLabel !== '실패') return;
              setFocusStep(null);
              setMode('json');
              setJsonFocus(previous => previous + 1);
            }}
          />
        )}
      </div>
      <ConfirmDialog open={leaveOpen} onClose={() => setLeaveOpen(false)} onConfirm={() => { setLeaveOpen(false); navigate(`/workflows/${workflowId}`); }} title="저장하지 않고 나갈까요?" description="현재 편집 화면의 미저장 변경만 폐기됩니다. 서버에 저장된 초안은 변경되지 않습니다." confirmLabel="변경 폐기 후 이동" />
    </div>
  );
}
