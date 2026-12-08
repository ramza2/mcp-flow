import { useEffect, useRef, useState } from 'react';
import Dialog from '../../components/ui/Dialog';
import Button from '../../components/ui/Button';
import { InlineAlert } from '../../components/ui/EmptyState';
import { isApiError } from '../../api/client';
import { testLLMProfileConnection, testEmbeddingProfileConnection, type ModelProfileConnectionResult } from '../../api/modelProfiles';
import type { ModelProfile } from './modelProfileForm';

// Render known diagnostics only; never echo remote error_message or raw response bodies.
const failureMessages: Record<string, string> = {
  NETWORK: '모델 서버에 연결하지 못했습니다.',
  TIMEOUT: '모델 서버 응답 시간이 초과되었습니다.',
  TLS: '모델 서버 TLS 연결에 실패했습니다.',
  AUTH: '모델 서버 인증에 실패했습니다.',
  HTTP: '모델 서버가 HTTP 오류를 반환했습니다.',
  PROTOCOL: '모델 서버 응답 형식이 올바르지 않습니다.',
  MODEL_NOT_FOUND: '등록된 모델이 서버의 모델 목록에 없습니다.',
  DIMENSION_MISMATCH: '반환된 Embedding 차원이 등록된 설정과 다릅니다.',
  UNSUPPORTED_PROVIDER: '지원되지 않는 Provider입니다.',
  CREDENTIAL_UNAVAILABLE: '사용 가능한 Secret 참조 인증정보를 확인하지 못했습니다.',
};

function isResult(value: ModelProfileConnectionResult | null | undefined): value is ModelProfileConnectionResult {
  return !!value && typeof value.success === 'boolean' &&
    typeof value.provider === 'string' && typeof value.model === 'string' &&
    typeof value.checked_at === 'string' && Number.isFinite(Date.parse(value.checked_at)) &&
    (value.latency_ms === null || (Number.isSafeInteger(value.latency_ms) && value.latency_ms >= 0)) &&
    (value.error_code === null || typeof value.error_code === 'string') &&
    (!value.success || value.error_code === null);
}

export default function ModelProfileConnectionDialog({ profile, onClose }: {
  profile: ModelProfile;
  onClose: () => void;
}) {
  const embedding = 'dimension' in profile;
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [attempted, setAttempted] = useState(false);
  const [result, setResult] = useState<ModelProfileConnectionResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const request = useRef<AbortController | null>(null);
  const started = useRef(false);

  useEffect(() => () => request.current?.abort(), []);

  async function run() {
    if (!confirmed || started.current) return;
    started.current = true;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setAttempted(true);
    setConfirmed(false);
    try {
      const probe = embedding ? testEmbeddingProfileConnection : testLLMProfileConnection;
      const response = await probe(profile.id, controller.signal);
      if (controller.signal.aborted) return;
      if (!isResult(response)) {
        setError('연결 테스트 응답을 확인할 수 없습니다. 성공 여부를 확정하지 않습니다.');
      } else if (response.provider !== profile.provider || response.model !== profile.model) {
        setError('조회한 프로필과 테스트 응답의 모델 정보가 다릅니다. 최신 프로필을 확인하세요.');
      } else {
        setResult(response);
      }
    } catch (err) {
      if (controller.signal.aborted) return;
      const status = isApiError(err) ? err.status : 0;
      setError(status === 403 || status === 401
        ? '연결 테스트 권한 또는 로그인 상태를 확인하세요.'
        : status === 404
          ? '모델 프로필을 찾을 수 없습니다. 최신 프로필을 확인하세요.'
          : '연결 테스트 요청의 결과를 확인하지 못했습니다. 자동으로 재실행하지 않습니다.');
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  const knownCode = result?.error_code && Object.prototype.hasOwnProperty.call(failureMessages, result.error_code)
    ? result.error_code : null;

  return <Dialog open title="모델 연결 테스트" size="lg"
    onClose={() => { if (!busy) onClose(); }}
    description="저장된 프로필을 대상으로 실제 모델 서버에 요청을 보냅니다."
    footer={<>
      <Button variant="outline" disabled={busy} onClick={onClose}>{attempted ? '닫기' : '취소'}</Button>
      <Button loading={busy} disabled={!confirmed || attempted} onClick={() => void run()}>테스트 실행</Button>
    </>}>
    <div className="space-y-4">
      <InlineAlert type="warning" message={embedding
        ? 'Embedding 서버에 실제 테스트 요청을 전송하고 반환 벡터의 차원을 확인합니다. 검색용 활성화 또는 인덱스 재생성은 수행하지 않습니다.'
        : 'LLM 서버의 모델 목록을 조회하고 등록된 모델 ID를 확인합니다. 실제 대화 생성 성공을 검증하는 테스트는 아닙니다.'} />
      <dl className="text-sm space-y-2 break-all">
        <div><dt className="font-medium">프로필</dt><dd>{profile.name}</dd></div>
        <div><dt className="font-medium">모델</dt><dd>{profile.model}</dd></div>
        <div><dt className="font-medium">Provider</dt><dd>{profile.provider}</dd></div>
        <div><dt className="font-medium">Base URL</dt><dd>{profile.base_url}</dd></div>
      </dl>
      <p className="text-xs text-slate-500">서버에 현재 저장된 설정으로 검사합니다. 테스트 결과에는 프로필 버전이 포함되지 않으며, 화면을 조회한 시점과 설정이 달라질 수 있습니다. 요청 제한 시간은 연결 테스트 전용 기본값을 사용합니다. 결과는 이번 요청에 한정되며 등록 상태를 변경하지 않습니다.</p>
      {!attempted && <label className="flex gap-2 items-start text-sm text-slate-700">
        <input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} />
        실제 모델 서버에 테스트 요청을 보내는 작업임을 확인했습니다.
      </label>}
      {busy && <p role="status" className="text-sm text-slate-600">연결 테스트 진행 중…</p>}
      {error && <div role="alert"><InlineAlert type="error" message={error} /></div>}
      {result && <div role="status" className="space-y-3">
        <InlineAlert type={result.success ? 'info' : 'error'} message={result.success
          ? embedding ? '연결 테스트 성공: Embedding 응답 및 차원 확인.' : '연결 테스트 성공: 모델 목록에서 등록 모델 확인.'
          : `연결 테스트 실패: ${knownCode ? failureMessages[knownCode] : '모델 서버 검사에 실패했습니다.'}`} />
        <dl className="text-sm space-y-1">
          <div><dt className="font-medium">테스트 응답 시간</dt><dd>{result.latency_ms === null ? '미확인' : `${result.latency_ms} ms`}</dd></div>
          <div><dt className="font-medium">확인 시각</dt><dd>{new Date(result.checked_at).toLocaleString('ko-KR')}</dd></div>
          {!result.success && knownCode && <div><dt className="font-medium">오류 코드</dt><dd>{knownCode}</dd></div>}
        </dl>
      </div>}
      {attempted && !busy && <p className="text-xs text-slate-500">다시 검사하려면 이 창을 닫은 후 새로 확인하고 실행하세요.</p>}
    </div>
  </Dialog>;
}
