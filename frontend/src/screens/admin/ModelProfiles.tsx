import { useEffect, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router';
import Button from '../../components/ui/Button';
import ModelProfileFormDialog from './ModelProfileFormDialog';
import PageHeader from '../../components/ui/PageHeader';
import DataTable, { type Column } from '../../components/ui/DataTable';
import Pagination from '../../components/ui/Pagination';
import { ErrorState, InlineAlert, LoadingSkeleton, PermissionDenied } from '../../components/ui/EmptyState';
import { TabBar } from '../../components/ui/Tabs';
import { listLLMProfiles, listEmbeddingProfiles } from '../../api/modelProfiles';
import { isApiError } from '../../api/client';
import type { LLMProfileDto, EmbeddingProfileDto, PageDto } from '../../api/types';

type Kind = 'llm' | 'embedding';
type Profile = LLMProfileDto | EmbeddingProfileDto;
type Result = PageDto<Profile>;
const PAGE_SIZE = 20;

function ProfileList({ kind }: { kind: Kind }) {
  const [page, setPage] = useState(1);
  return <ProfilePage key={page} kind={kind} page={page} onPageChange={setPage} />;
}

function ProfilePage({ kind, page, onPageChange }: {
  kind: Kind; page: number; onPageChange: (page: number) => void;
}) {
  const [result, setResult] = useState<Result | null>(null);
  const [error, setError] = useState<number | null>(null);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setResult(null);
    setError(null);
    const load = kind === 'llm' ? listLLMProfiles : listEmbeddingProfiles;
    void load({ page, page_size: PAGE_SIZE, signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setResult(data); })
      .catch(err => {
        if (!controller.signal.aborted) setError(isApiError(err) ? err.status : 0);
      });
    return () => controller.abort();
  }, [kind, page, retry]);

  const columns: Column<Profile>[] = [
    { key: 'name', label: '이름', render: r => (
      <Link className="font-medium text-indigo-600 hover:underline"
        to={`/admin/model-profiles/${encodeURIComponent(r.id)}?type=${kind}`}>{r.name}</Link>
    ) },
    { key: 'provider', label: 'Provider' },
    { key: 'model', label: '모델' },
    { key: 'base_url', label: 'Base URL' },
    { key: 'credential_secret_id', label: 'Profile Secret 참조', render: r => r.credential_secret_id ? '설정됨' : '없음' },
    { key: 'status', label: '등록 상태', render: r => r.status ?? '미지정' },
    { key: 'updated_at', label: '수정일', render: r => new Date(r.updated_at).toLocaleString('ko-KR') },
  ];
  if (kind === 'embedding') {
    columns.push(
      { key: 'dimension', label: '차원', render: r => 'dimension' in r ? r.dimension : '—' },
      { key: 'distance_metric', label: '거리 척도' },
      { key: 'is_active_for_tools', label: 'Tool 검색', render: r =>
        'is_active_for_tools' in r && r.is_active_for_tools ? '활성' : '비활성' },
    );
  }

  if (error === 403) return <PermissionDenied />;
  if (error !== null) return <ErrorState message="모델 프로필 목록을 불러오지 못했습니다."
    onRetry={() => { setError(null); setRetry(n => n + 1); }} />;
  if (!result) return <div role="status" aria-label="모델 프로필 조회 중"><LoadingSkeleton /></div>;
  return (
    <>
      <DataTable columns={columns} data={result.items} rowKey={r => r.id}
        emptyMessage="등록된 모델 프로필이 없습니다." />
      <Pagination page={result.page} pageSize={result.page_size} total={result.total}
        hasNext={result.has_next} onPageChange={onPageChange} />
    </>
  );
}

export default function ModelProfiles() {
  const [params, setParams] = useSearchParams();
  const kind: Kind = params.get('type') === 'embedding' ? 'embedding' : 'llm';
  return <ModelProfilesContent key={kind} kind={kind} changeKind={id => setParams({ type: id })} />;
}

function ModelProfilesContent({ kind, changeKind }: { kind: Kind; changeKind: (id: string) => void }) {
  const navigate = useNavigate();
  const [creating, setCreating] = useState(false);
  const [refresh, setRefresh] = useState(0);
  return (
    <div>
      <PageHeader title="모델 설정" description="실제 등록된 LLM 및 Embedding 프로필을 조회하고 관리합니다."
        actions={<Button onClick={() => setCreating(true)}>새 프로필</Button>}
        tabs={<TabBar tabs={[{ id: 'llm', label: 'LLM Profiles' }, { id: 'embedding', label: 'Embedding Profiles' }]}
          activeTab={kind} onChange={changeKind} />} />
      <div className="p-6 space-y-4">
        <InlineAlert type="info" message="등록·수정은 실제 설정을 변경합니다. 연결 테스트는 상세 화면에서 명시적으로 실행할 수 있습니다. 비활성 Embedding 프로필의 검색용 활성화는 상세 화면에서 운영 영향을 확인한 뒤 실행합니다. Profile Secret 참조 여부는 Gateway 환경변수 인증 설정이나 연결 성공을 의미하지 않습니다." />
        <div className="bg-white rounded-xl border border-slate-200 overflow-hidden">
          <ProfileList key={`${kind}:${refresh}`} kind={kind} />
        </div>
      </div>
      {creating && <ModelProfileFormDialog kind={kind}
        onClose={reload => { setCreating(false); if (reload) setRefresh(n => n + 1); }}
        onSaved={saved => {
          setCreating(false);
          navigate(`/admin/model-profiles/${encodeURIComponent(saved.id)}?type=${kind}`);
        }} />}
    </div>
  );
}
