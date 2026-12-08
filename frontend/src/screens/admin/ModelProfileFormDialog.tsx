import { useEffect, useRef, useState } from 'react';
import Dialog from '../../components/ui/Dialog';
import Button from '../../components/ui/Button';
import { InlineAlert } from '../../components/ui/EmptyState';
import { isApiError } from '../../api/client';
import { createLLMProfile, createEmbeddingProfile, updateLLMProfile, updateEmbeddingProfile } from '../../api/modelProfiles';
import { buildProfileSave, initialProfileForm, isActiveEmbedding, type ModelProfile, type ProfileForm, type ProfileKind } from './modelProfileForm';

export default function ModelProfileFormDialog({ kind, profile, onClose, onSaved }: {
  kind: ProfileKind;
  profile?: ModelProfile;
  onClose: (refresh?: boolean) => void;
  onSaved: (profile: ModelProfile) => void;
}) {
  const [form, setForm] = useState(() => initialProfileForm(profile));
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [blocked, setBlocked] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inFlight = useRef(false);
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const active = isActiveEmbedding(profile);
  const label = kind === 'embedding' ? 'Embedding' : 'LLM';
  const change = <K extends keyof ProfileForm>(key: K, value: ProfileForm[K]) => {
    setForm(prev => ({ ...prev, [key]: value }));
    setConfirmed(false);
    setError(null);
  };
  const close = () => { if (!inFlight.current) onClose(blocked); };
  const input = (key: 'name' | 'provider' | 'model' | 'base_url' | 'dimension' | 'distance_metric' | 'timeout' | 'secretId',
    title: string, options: { maxLength?: number; disabled?: boolean; placeholder?: string } = {}) => (
    <label className="block text-sm text-slate-700">
      <span className="block mb-1 font-medium">{title}</span>
      <input value={form[key]} onChange={event => change(key, event.target.value)}
        disabled={busy || blocked || options.disabled}
        maxLength={options.maxLength} placeholder={options.placeholder} autoComplete="off"
        className="w-full rounded-md border border-slate-300 px-3 py-2 disabled:bg-slate-100" />
    </label>
  );

  async function save() {
    if (inFlight.current || blocked || !confirmed) return;
    let plan;
    try { plan = buildProfileSave(kind, form, profile); }
    catch (err) { setError(err instanceof Error ? err.message : '입력값을 확인하세요.'); return; }
    inFlight.current = true;
    setBusy(true);
    setError(null);
    try {
      let saved: ModelProfile;
      if (plan.mode === 'create') {
        saved = plan.kind === 'llm' ? await createLLMProfile(plan.body) :
          await createEmbeddingProfile(plan.body);
      } else {
        if (!profile) throw new Error('Missing edit profile');
        saved = plan.kind === 'llm' ? await updateLLMProfile(profile.id, profile.lock_version, plan.body) :
          await updateEmbeddingProfile(profile.id, profile.lock_version, plan.body);
      }
      if (mounted.current) onSaved(saved);
    } catch (err) {
      if (!mounted.current) return;
      const status = isApiError(err) ? err.status : 0;
      const code = isApiError(err) ? err.code : '';
      if (status === 409 && code === 'RESOURCE_VERSION_CONFLICT') {
        setBlocked(true);
        setError('다른 변경 사항이 먼저 저장되었습니다. 닫고 최신 프로필을 확인한 후 다시 편집하세요.');
      } else if (status === 401 || status === 403 || status === 404) {
        setBlocked(true);
        setError('세션, 권한 또는 프로필 상태가 변경되었습니다. 닫고 최신 상태를 확인하세요.');
      } else if (status === 422 || status === 400 || status === 409) {
        setError('서버가 입력값 또는 현재 프로필 상태를 거부했습니다. 설정을 확인하세요.');
      } else {
        // A lost response may follow a committed POST; never automatically retry.
        setBlocked(true);
        setError('저장 결과를 확정할 수 없습니다. 중복 등록을 방지하기 위해 닫고 최신 목록 또는 상세를 확인하세요.');
      }
      setConfirmed(false);
    } finally {
      inFlight.current = false;
      if (mounted.current) setBusy(false);
    }
  }

  return <Dialog open onClose={close} title={`${label} 프로필 ${profile ? '수정' : '등록'}`} size="lg"
    description="기존 관리 API를 이용합니다. 저장은 실제 설정을 변경합니다."
    footer={<>
      <Button variant="outline" disabled={busy} onClick={close}>{blocked ? '닫고 최신 조회' : '취소'}</Button>
      <Button loading={busy} disabled={blocked || !confirmed} onClick={() => void save()}>저장</Button>
    </>}>
    <div className="space-y-4">
      <InlineAlert type="warning" message={active
        ? '현재 Tool 검색에 활성화된 프로필입니다. 인덱스 재생성 방지를 위해 이름과 요청 제한 시간만 수정할 수 있습니다.'
        : '기존 Agent 또는 검색 설정에 영향을 줄 수 있습니다. 등록·수정만 수행하며 연결 테스트와 검색용 활성화는 수행하지 않습니다.'} />
      {input('name', '이름', { maxLength: 255 })}
      {input('provider', 'Provider', { maxLength: 128, disabled: active })}
      {input('model', '모델명', { maxLength: 255, disabled: active })}
      {input('base_url', 'Base URL', { maxLength: 2048, disabled: active, placeholder: 'https://model-gateway.example/v1' })}
      {kind === 'embedding' && <div className="grid grid-cols-2 gap-3">
        {input('dimension', '차원', { disabled: active })}
        {input('distance_metric', '거리 척도', { maxLength: 64, disabled: active })}
      </div>}
      {input('timeout', '요청 제한 시간 (ms)', { placeholder: '비워두면 런타임 기본값' })}
      <label className="block text-sm text-slate-700">
        <span className="block mb-1 font-medium">Profile Secret 참조</span>
        <select value={form.secretMode} disabled={busy || blocked || active}
          onChange={e => { change('secretMode', e.target.value as ProfileForm['secretMode']); change('secretId', ''); }}
          className="w-full rounded-md border border-slate-300 px-3 py-2">
          {profile && <option value="keep">기존 참조 유지 ({profile.credential_secret_id ? '설정됨' : '없음'})</option>}
          <option value="none">참조 없음</option>
          <option value="replace">기존 Secret UUID 지정</option>
        </select>
      </label>
      {form.secretMode === 'replace' && input('secretId', 'Secret UUID', { maxLength: 36 })}
      <p className="text-xs text-slate-500">API Key 원문을 입력하지 않습니다. Gateway 환경변수 인증은 이 화면에서 변경하지 않습니다. 기존 LLM 고급 파라미터는 수정하지 않습니다.</p>
      {error && <div role="alert"><InlineAlert type="error" message={error} /></div>}
      <label className="flex gap-2 items-start text-sm text-slate-700">
        <input type="checkbox" checked={confirmed} disabled={busy || blocked}
          onChange={e => setConfirmed(e.target.checked)} />
        실제 프로필 설정을 저장하는 작업임을 확인했습니다.
      </label>
    </div>
  </Dialog>;
}
