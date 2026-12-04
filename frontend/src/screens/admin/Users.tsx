import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router';
import PageHeader from '../../components/ui/PageHeader';
import DataTable, { type Column } from '../../components/ui/DataTable';
import StatusBadge from '../../components/ui/StatusBadge';
import Pagination from '../../components/ui/Pagination';
import Button from '../../components/ui/Button';
import { ConfirmDialog } from '../../components/ui/Dialog';
import { ErrorState, InlineAlert, LoadingSkeleton, PermissionDenied } from '../../components/ui/EmptyState';
import { isAbortError, isApiError } from '../../api/client';
import { deleteUser, listUsers, type AdminUser } from '../../api/administration';
import { useAuth } from '../../auth/useAuth';
import { formatUserDeleteError, isSelfUser } from './userDeleteUx';

const PAGE_SIZE = 20;

export default function Users() {
  const navigate = useNavigate();
  const { user: currentUser, isAdmin } = useAuth();
  const canManageUsers = isAdmin();
  const [page, setPage] = useState(1);
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [total, setTotal] = useState(0);
  const [hasNext, setHasNext] = useState(false);
  const [loading, setLoading] = useState(true);
  const [forbidden, setForbidden] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const [pendingDelete, setPendingDelete] = useState<AdminUser | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    setForbidden(false);
    listUsers({ page, page_size: PAGE_SIZE, signal: controller.signal })
      .then(data => {
        if (controller.signal.aborted) return;
        setUsers(data.items);
        setTotal(data.total);
        setHasNext(data.has_next);
      })
      .catch((err: unknown) => {
        if (isAbortError(err) || controller.signal.aborted) return;
        setUsers([]);
        if (isApiError(err) && err.status === 403) setForbidden(true);
        else setError(isApiError(err) ? err.message : '사용자 목록을 불러오지 못했습니다.');
      })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [page, retry]);

  async function confirmDelete() {
    if (!pendingDelete || deleting) return;
    setDeleting(true);
    setFeedback(null);
    try {
      await deleteUser(pendingDelete.id, pendingDelete.lock_version);
      setPendingDelete(null);
      setFeedback(`사용자 ${pendingDelete.username}을(를) 삭제했습니다.`);
      setRetry(n => n + 1);
    } catch (err) {
      if (isApiError(err) && err.code === 'RESOURCE_VERSION_CONFLICT') {
        setPendingDelete(null);
        setFeedback(formatUserDeleteError(err));
        setRetry(n => n + 1);
      } else {
        setFeedback(formatUserDeleteError(err));
      }
    } finally {
      setDeleting(false);
    }
  }

  const columns: Column<AdminUser>[] = [
    { key: 'display_name', label: '이름', render: user => <span className="font-medium text-slate-800">{user.display_name}</span> },
    { key: 'username', label: '계정', render: user => <span className="font-mono text-xs">{user.username}</span> },
    { key: 'email', label: '이메일', render: user => <span className="text-xs">{user.email}</span> },
    { key: 'status', label: '상태', render: user => <StatusBadge status={user.status} size="sm" /> },
    { key: 'last_login_at', label: '마지막 로그인', render: user => <span className="text-xs text-slate-500">{user.last_login_at ? new Date(user.last_login_at).toLocaleString('ko-KR') : '기록 없음'}</span> },
    {
      key: 'actions',
      label: '',
      render: user => {
        const self = isSelfUser(user.id, currentUser?.id);
        const disabled = self || !canManageUsers;
        return (
          <div className="flex justify-end" onClick={event => event.stopPropagation()}>
            <Button
              size="sm"
              variant="danger"
              disabled={disabled}
              title={
                !canManageUsers
                  ? 'ADMIN 역할이 필요합니다.'
                  : self
                    ? '자기 자신은 삭제할 수 없습니다.'
                    : '사용자 삭제'
              }
              onClick={() => {
                setFeedback(null);
                setPendingDelete(user);
              }}
            >
              삭제
            </Button>
          </div>
        );
      },
    },
  ];

  return (
    <div>
      <PageHeader title="사용자 관리" description="사용자별 역할과 도구·Workflow 접근 권한을 관리합니다." />
      <div className="p-6 space-y-3">
        {feedback && (
          <InlineAlert
            type={feedback.includes('삭제했습니다') ? 'info' : 'error'}
            message={feedback}
          />
        )}
        {loading && <LoadingSkeleton />}
        {!loading && forbidden && <PermissionDenied />}
        {!loading && error && <ErrorState message={error} onRetry={() => setRetry(n => n + 1)} />}
        {!loading && !forbidden && !error && (
          <div className="bg-white rounded-xl border border-slate-200 overflow-hidden">
            <DataTable columns={columns} data={users} rowKey={user => user.id}
              onRowClick={user => navigate(`/admin/users/${user.id}`)} />
            <Pagination page={page} pageSize={PAGE_SIZE} total={total} hasNext={hasNext} onPageChange={setPage} />
          </div>
        )}
      </div>
      <ConfirmDialog
        open={pendingDelete != null}
        onClose={() => { if (!deleting) setPendingDelete(null); }}
        onConfirm={() => { void confirmDelete(); }}
        title="사용자 삭제"
        description={
          pendingDelete
            ? `${pendingDelete.display_name}(@${pendingDelete.username}) 사용자를 삭제합니다. 세션과 직접 권한이 회수되며, 실행·승인·감사 이력은 보존됩니다. 계정명과 이메일은 재사용할 수 없습니다.`
            : ''
        }
        confirmLabel="삭제"
        danger
        loading={deleting}
      />
    </div>
  );
}
