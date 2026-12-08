import { useEffect, useState } from 'react';
import { useParams, useSearchParams } from 'react-router';
import PageHeader from '../../components/ui/PageHeader';
import Button from '../../components/ui/Button';
import ModelProfileFormDialog from './ModelProfileFormDialog';
import ModelProfileConnectionDialog from './ModelProfileConnectionDialog';
import EmbeddingActivationDialog from './EmbeddingActivationDialog';
import { EmptyState, ErrorState, InlineAlert, LoadingSkeleton, PermissionDenied } from '../../components/ui/EmptyState';
import { getLLMProfile, getEmbeddingProfile } from '../../api/modelProfiles';
import { isApiError } from '../../api/client';
import type { LLMProfileDto, EmbeddingProfileDto } from '../../api/types';

type Profile = LLMProfileDto | EmbeddingProfileDto;

async function readProfile(id: string, type: string | null, signal: AbortSignal): Promise<Profile> {
  if (type === 'embedding') return getEmbeddingProfile(id, signal);
  if (type === 'llm') return getLLMProfile(id, signal);
  // Preserve the existing untyped detail URL; only a genuine missing LLM
  // permits lookup in the embedding registry. Never substitute another ID.
  try {
    return await getLLMProfile(id, signal);
  } catch (error) {
    if (signal.aborted || !isApiError(error) || error.status !== 404 || error.code !== 'NOT_FOUND') throw error;
    return getEmbeddingProfile(id, signal);
  }
}

function ProfileDetail({ id, type }: { id: string; type: string | null }) {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [error, setError] = useState<number | null>(null);
  const [retry, setRetry] = useState(0);
  const [editing, setEditing] = useState(false);
  const [testing, setTesting] = useState(false);
  const [activating, setActivating] = useState(false);
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    setProfile(null);
    setError(null);
    void readProfile(id, type, controller.signal)
      .then(data => { if (!controller.signal.aborted) setProfile(data); })
      .catch(err => {
        if (!controller.signal.aborted) setError(isApiError(err) ? err.status : 0);
      });
    return () => controller.abort();
  }, [id, type, retry]);

  const kind = profile ? ('dimension' in profile ? 'embedding' : 'llm') : type;
  return (
    <div>
      <PageHeader title={profile?.name ?? '모델 프로필 상세'}
        actions={profile && <>
          {'dimension' in profile && profile.is_active_for_tools === false &&
            <Button variant="outline" disabled={editing || testing || activating} onClick={() => setActivating(true)}>Tool 검색용 활성화</Button>}
          <Button variant="outline" disabled={editing || testing || activating} onClick={() => setTesting(true)}>연결 테스트</Button>
          <Button variant="outline" disabled={editing || testing || activating} onClick={() => { setSaved(false); setEditing(true); }}>편집</Button>
        </>}
        breadcrumbs={[{ label: '모델 설정', to: `/admin/model-profiles?type=${kind === 'embedding' ? 'embedding' : 'llm'}` },
          { label: '상세' }]} />
      <div className="p-6 space-y-4">
        {error === 403 ? <PermissionDenied /> :
          error === 404 ? <EmptyState title="모델 프로필을 찾을 수 없습니다." /> :
          error !== null ? <ErrorState message="모델 프로필을 불러오지 못했습니다."
            onRetry={() => { setError(null); setRetry(n => n + 1); }} /> :
          !profile ? <div role="status" aria-label="모델 프로필 조회 중"><LoadingSkeleton /></div> :
          <>
            <InlineAlert type="info" message="등록 상태와 검색용 활성 상태는 연결 성공 또는 인덱스 준비 완료를 의미하지 않습니다. 연결 테스트는 명시적으로 실행한 경우에만 수행합니다." />
            {'dimension' in profile && <InlineAlert type="info" message={profile.is_active_for_tools
              ? '현재 Tool 검색에 활성화된 프로필입니다. 재활성화 및 주요 검색 설정 변경은 제공하지 않습니다.'
              : '검색용 활성화는 기존 활성 프로필을 전환하며 재생성 작업을 예약할 수 있습니다. 연결·차원 검증 및 운영 승인을 먼저 확인하세요.'} />}
            {saved && <div role="status"><InlineAlert type="info" message="프로필을 저장했습니다." /></div>}
            <dl className="bg-white rounded-xl border border-slate-200 p-4 space-y-3 text-sm break-all">
              <Row label="유형">{kind === 'embedding' ? 'Embedding' : 'LLM'}</Row>
              <Row label="ID">{profile.id}</Row>
              <Row label="코드">{profile.code}</Row>
              <Row label="Provider">{profile.provider}</Row>
              <Row label="모델">{profile.model}</Row>
              <Row label="Base URL">{profile.base_url}</Row>
              <Row label="Profile Secret 참조">{profile.credential_secret_id ? '설정됨' : '없음'}</Row>
              <Row label="등록 상태">{profile.status ?? '미지정'}</Row>
              <Row label="요청 제한 시간">{profile.request_timeout_ms == null ? '런타임 기본값' : `${profile.request_timeout_ms} ms`}</Row>
              {'dimension' in profile && <>
                <Row label="차원">{profile.dimension}</Row>
                <Row label="거리 척도">{profile.distance_metric}</Row>
                <Row label="Tool 검색">{profile.is_active_for_tools ? '활성' : '비활성'}</Row>
              </>}
              <Row label="수정일">{new Date(profile.updated_at).toLocaleString('ko-KR')}</Row>
              <Row label="버전">{profile.lock_version}</Row>
            </dl>
          </>}
      </div>
      {activating && profile && 'dimension' in profile &&
        <EmbeddingActivationDialog key={`${profile.id}:${profile.lock_version}`} profile={profile}
          onClose={refresh => {
            setActivating(false);
            if (refresh) { setSaved(false); setProfile(null); setRetry(n => n + 1); }
          }} />}
      {testing && profile && <ModelProfileConnectionDialog key={`${profile.id}:${profile.lock_version}`} profile={profile}
        onClose={() => setTesting(false)} />}
      {editing && profile && <ModelProfileFormDialog kind={'dimension' in profile ? 'embedding' : 'llm'} profile={profile}
        onClose={reload => { setEditing(false); if (reload) { setProfile(null); setRetry(n => n + 1); } }}
        onSaved={next => { setProfile(next); setEditing(false); setSaved(true); }} />}
    </div>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return <div className="flex items-start gap-4"><dt className="text-slate-500 w-36 shrink-0">{label}</dt>
    <dd className="text-slate-700">{children}</dd></div>;
}

export default function ModelProfileDetail() {
  const { profileId } = useParams();
  const [params] = useSearchParams();
  const type = params.get('type');
  if (!profileId) return <EmptyState title="모델 프로필을 찾을 수 없습니다." />;
  return <ProfileDetail key={`${profileId}:${type ?? ''}`} id={profileId} type={type} />;
}
