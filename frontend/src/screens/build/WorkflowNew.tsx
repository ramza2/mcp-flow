import { useRef, useState } from 'react';
import { useNavigate } from 'react-router';
import PageHeader from '../../components/ui/PageHeader';
import Button from '../../components/ui/Button';
import { InlineAlert } from '../../components/ui/EmptyState';
import { createWorkflow } from '../../api/workflows';
import { isApiError } from '../../api/client';
import { WORKFLOW_VISIBILITIES, type WorkflowVisibility } from '../../domain/types';
import { labelWorkflowVisibility } from '../../domain';

const inputClass = 'w-full rounded-md border border-slate-300 p-2 text-sm focus:border-indigo-500 focus:outline-none focus:ring-1 focus:ring-indigo-500';

export default function WorkflowNew() {
  const navigate = useNavigate();
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [visibility, setVisibility] = useState<WorkflowVisibility>('PRIVATE');
  const [saving, setSaving] = useState(false);
  const submitting = useRef(false);
  const [error, setError] = useState<string | null>(null);

  const save = async () => {
    if (!name.trim() || submitting.current || saving) return;
    submitting.current = true;
    setError(null);
    setSaving(true);
    try {
      const row = await createWorkflow({ name: name.trim(), description: description.trim() || null, visibility });
      navigate(`/workflows/${row.id}`);
    } catch (err) {
      setError(isApiError(err) ? err.message : '워크플로 등록에 실패했습니다.');
    } finally {
      submitting.current = false;
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader title="새 워크플로" description="저장 전까지는 서버에 생성되지 않습니다." />
      <form className="p-6 max-w-2xl space-y-5" onSubmit={event => { event.preventDefault(); void save(); }}>
        {error && <InlineAlert type="error" message={error} />}
        <section aria-label="워크플로 만들기 순서" className="rounded-xl border border-slate-200 bg-white p-4 space-y-2">
          <h2 className="text-sm font-semibold text-slate-800">업무 자동화 만들기</h2>
          <ol className="list-decimal pl-5 text-sm text-slate-600 space-y-1">
            <li className="font-medium text-indigo-700" aria-current="step">이름과 공개 범위 등록 (현재 단계)</li>
            <li>초안 버전에서 도구와 실행 순서 설정</li>
            <li>초안 저장 후 서버 검증</li>
            <li>게시 후 별도 활성화 및 실행</li>
          </ol>
          <p className="text-xs text-slate-500">지금은 기본 정보만 등록합니다. 도구 실행이나 예약 등록은 발생하지 않습니다.</p>
        </section>
        <label className="block text-sm font-medium text-slate-700">
          이름 (필수)
          <input className={`${inputClass} mt-2`} value={name} placeholder="예: 매일 업무 현황 조회" disabled={saving} maxLength={255} onChange={event => setName(event.target.value)} required />
        </label>
        <label className="block text-sm font-medium text-slate-700">
          설명
          <textarea className={`${inputClass} mt-2`} rows={3} placeholder="어떤 업무를 자동화할지 적어 주세요 (선택)" disabled={saving} value={description} onChange={event => setDescription(event.target.value)} />
        </label>
        <label className="block text-sm font-medium text-slate-700">
          공개 범위
          <select className={`${inputClass} mt-2`} value={visibility} disabled={saving} onChange={event => setVisibility(event.target.value as WorkflowVisibility)}>
            {WORKFLOW_VISIBILITIES.map(value => <option key={value} value={value}>{labelWorkflowVisibility(value)}</option>)}
          </select>
        </label>
        <InlineAlert type="info" message="워크플로 등록과 실행 계획 버전 작성은 별도 단계입니다. 등록 직후에는 초안 상태이며 실제 실행되지 않습니다." />
        <div className="flex gap-2">
          <Button type="submit" loading={saving} disabled={!name.trim() || saving}>워크플로 등록</Button>
          <Button type="button" variant="outline" disabled={saving} onClick={() => navigate('/workflows')}>취소</Button>
        </div>
      </form>
    </div>
  );
}
