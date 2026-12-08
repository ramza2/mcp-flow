import { useEffect, useRef, useState } from 'react';
import Dialog from '../../components/ui/Dialog';
import Button from '../../components/ui/Button';
import { InlineAlert } from '../../components/ui/EmptyState';
import { isApiError } from '../../api/client';
import { activateEmbeddingProfileForTools } from '../../api/modelProfiles';
import type { EmbeddingProfileDto } from '../../api/types';

export default function EmbeddingActivationDialog({ profile, onClose }: {
  profile: EmbeddingProfileDto;
  onClose: (refresh: boolean) => void;
}) {
  const [confirmed, setConfirmed] = useState(false);
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [attempted, setAttempted] = useState(false);
  const [success, setSuccess] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const started = useRef(false);
  const inFlight = useRef(false);
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  // Never expose the server's already-active activation/rebuild operation.
  const eligible = profile.is_active_for_tools === false &&
    typeof profile.code === 'string' && profile.code.length > 0 &&
    Number.isSafeInteger(profile.lock_version) && profile.lock_version >= 1;
  const ready = eligible && confirmed && code === profile.code && !attempted;
  const close = () => { if (!inFlight.current) onClose(started.current); };

  async function activate() {
    if (!ready || started.current) return;
    started.current = true;
    inFlight.current = true;
    setAttempted(true);
    setBusy(true);
    try {
      const response = await activateEmbeddingProfileForTools(profile.id, profile.lock_version);
      if (!mounted.current) return;
      // An unexpected response may follow a committed transaction. Do not retry.
      if (!response || response.id !== profile.id || response.is_active_for_tools !== true ||
          response.lock_version !== profile.lock_version + 1 ||
          response.model !== profile.model || response.provider !== profile.provider ||
          response.dimension !== profile.dimension || response.base_url !== profile.base_url ||
          response.distance_metric !== profile.distance_metric ||
          response.credential_secret_id !== profile.credential_secret_id) {
        setError('활성화 결과를 확정할 수 없습니다. 닫고 최신 상태를 확인하세요. 자동으로 재실행하지 않습니다.');
      } else {
        setSuccess(true);
      }
    } catch (err) {
      if (!mounted.current) return;
      const status = isApiError(err) ? err.status : 0;
      setError(status === 409
        ? '프로필 버전 또는 활성화 상태가 충돌했습니다. 닫고 최신 상태를 확인하세요.'
        : status === 401 || status === 403 || status === 404
          ? '권한, 로그인 또는 프로필 상태가 변경되었습니다. 닫고 최신 상태를 확인하세요.'
          : '활성화 결과를 확정할 수 없습니다. 닫고 최신 상태를 확인하세요. 자동으로 재실행하지 않습니다.');
    } finally {
      inFlight.current = false;
      if (mounted.current) setBusy(false);
    }
  }

  return <Dialog open title="Tool 검색용 Embedding 활성화" size="lg" onClose={close}
    description="검색에 사용할 실제 운영 Embedding 설정을 전환합니다."
    footer={<>
      <Button variant="outline" disabled={busy} onClick={close}>{attempted ? '닫고 최신 조회' : '취소'}</Button>
      <Button variant="danger" loading={busy} disabled={!ready} onClick={() => void activate()}>검색용 활성화 실행</Button>
    </>}>
    <div className="space-y-4">
      <InlineAlert type="warning" message="기존 활성 프로필이 있으면 비활성화되고 이 프로필이 검색용으로 전환됩니다. 누락되거나 갱신이 필요한 Tool 임베딩의 재생성 작업이 예약될 수 있으며 실제 모델 호출 및 검색 품질에 영향을 줄 수 있습니다." />
      <dl className="space-y-2 text-sm break-all">
        <div><dt className="font-medium">대상 프로필</dt><dd>{profile.name}</dd></div>
        <div><dt className="font-medium">프로필 코드</dt><dd>{profile.code}</dd></div>
        <div><dt className="font-medium">모델</dt><dd>{profile.model}</dd></div>
        <div><dt className="font-medium">Provider</dt><dd>{profile.provider}</dd></div>
        <div><dt className="font-medium">Base URL</dt><dd>{profile.base_url}</dd></div>
        <div><dt className="font-medium">차원 / 거리 척도</dt><dd>{profile.dimension} / {profile.distance_metric}</dd></div>
        <div><dt className="font-medium">대상 버전</dt><dd>{profile.lock_version}</dd></div>
      </dl>
      <p className="text-xs text-slate-500">대상 프로필 버전으로 충돌을 확인합니다. 기존 활성 프로필의 상태는 서버가 실행 시점에 판단합니다. 연결 테스트 및 재생성 완료 여부는 이 활성화 응답으로 확인할 수 없습니다.</p>
      {!eligible && <InlineAlert type="warning" message="이미 활성화되었거나 유효한 대상 버전을 확인할 수 없어 실행할 수 없습니다." />}
      {!attempted && <>
        <label className="flex gap-2 items-start text-sm text-slate-700">
          <input type="checkbox" checked={confirmed} disabled={!eligible} onChange={e => setConfirmed(e.target.checked)} />
          연결·차원 검증 및 운영 전환 승인을 별도로 확인했으며, 검색 전환과 재생성 영향에 동의합니다.
        </label>
        <label className="block text-sm text-slate-700">
          <span className="block font-medium mb-1">대상 프로필 코드 확인 입력</span>
          <input value={code} disabled={!eligible} autoComplete="off"
            onChange={e => setCode(e.target.value)}
            className="w-full rounded-md border border-slate-300 px-3 py-2" />
        </label>
      </>}
      {busy && <p role="status" className="text-sm text-slate-600">활성화 요청 처리 중…</p>}
      {error && <div role="alert"><InlineAlert type="error" message={error} /></div>}
      {success && <div role="status"><InlineAlert type="info" message="서버가 검색용 활성화 변경을 반환했습니다. 인덱스 재생성 완료 및 연결 성공은 확인되지 않았습니다. 닫고 최신 상태를 조회하세요." /></div>}
    </div>
  </Dialog>;
}
