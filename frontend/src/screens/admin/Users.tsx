import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router';
import PageHeader from '../../components/ui/PageHeader';
import DataTable, { type Column } from '../../components/ui/DataTable';
import StatusBadge from '../../components/ui/StatusBadge';
import Pagination from '../../components/ui/Pagination';
import Button from '../../components/ui/Button';
import Dialog, { ConfirmDialog } from '../../components/ui/Dialog';
import { ErrorState, InlineAlert, LoadingSkeleton, PermissionDenied } from '../../components/ui/EmptyState';
import { isAbortError, isApiError } from '../../api/client';
import {
  createUser,
  deleteUser,
  listRoles,
  listUsers,
  type AdminRole,
  type AdminUser,
} from '../../api/administration';
import type { UserStatus } from '../../api/authTypes';
import { useAuth } from '../../auth/useAuth';
import { formatUserDeleteError, isSelfUser } from './userDeleteUx';
import {
  formatUserManageError,
  userDeleteConfirmDescription,
  validatePasswordPair,
} from './userManageUx';

const PAGE_SIZE = 20;

type CreateFormState = {
  username: string;
  display_name: string;
  email: string;
  password: string;
  password_confirm: string;
  status: UserStatus;
  role_ids: string[];
};

const emptyCreateForm = (): CreateFormState => ({
  username: '',
  display_name: '',
  email: '',
  password: '',
  password_confirm: '',
  status: 'ACTIVE',
  role_ids: [],
});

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
  const [feedbackTone, setFeedbackTone] = useState<'info' | 'error'>('info');

  const [createOpen, setCreateOpen] = useState(false);
  const [createForm, setCreateForm] = useState<CreateFormState>(emptyCreateForm);
  const [createRoles, setCreateRoles] = useState<AdminRole[]>([]);
  const [createBusy, setCreateBusy] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [rolesLoading, setRolesLoading] = useState(false);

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

  async function openCreateDialog() {
    setCreateForm(emptyCreateForm());
    setCreateError(null);
    setCreateOpen(true);
    setRolesLoading(true);
    try {
      const roles = await listRoles();
      setCreateRoles(roles);
    } catch (err) {
      setCreateError(formatUserManageError(err, '역할 목록을 불러오지 못했습니다.'));
    } finally {
      setRolesLoading(false);
    }
  }

  function toggleCreateRole(id: string) {
    setCreateForm(prev => ({
      ...prev,
      role_ids: prev.role_ids.includes(id)
        ? prev.role_ids.filter(roleId => roleId !== id)
        : [...prev.role_ids, id],
    }));
  }

  async function submitCreate() {
    if (createBusy) return;
    const username = createForm.username.trim();
    const displayName = createForm.display_name.trim();
    const email = createForm.email.trim();
    if (!username) {
      setCreateError('아이디를 입력하세요.');
      return;
    }
    if (!displayName) {
      setCreateError('이름을 입력하세요.');
      return;
    }
    if (!email) {
      setCreateError('이메일을 입력하세요.');
      return;
    }
    const passwordError = validatePasswordPair(
      createForm.password,
      createForm.password_confirm,
      { required: true },
    );
    if (passwordError) {
      setCreateError(passwordError);
      return;
    }

    setCreateBusy(true);
    setCreateError(null);
    try {
      const created = await createUser({
        username,
        display_name: displayName,
        email,
        status: createForm.status,
        password: createForm.password,
        role_ids: createForm.role_ids,
      });
      setCreateOpen(false);
      setFeedbackTone('info');
      setFeedback(`사용자 ${created.username}을(를) 등록했습니다.`);
      setRetry(n => n + 1);
    } catch (err) {
      setCreateError(formatUserManageError(err, '사용자 등록에 실패했습니다.'));
    } finally {
      setCreateBusy(false);
    }
  }

  async function confirmDelete() {
    if (!pendingDelete || deleting) return;
    setDeleting(true);
    setFeedback(null);
    try {
      await deleteUser(pendingDelete.id, pendingDelete.lock_version);
      setPendingDelete(null);
      setFeedbackTone('info');
      setFeedback(`사용자 ${pendingDelete.username}을(를) 삭제했습니다.`);
      setRetry(n => n + 1);
    } catch (err) {
      setFeedbackTone('error');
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
      <PageHeader
        title="사용자 관리"
        description="사용자별 역할과 도구·Workflow 접근 권한을 관리합니다."
        actions={
          canManageUsers && !forbidden ? (
            <Button size="sm" onClick={() => { void openCreateDialog(); }}>
              사용자 등록
            </Button>
          ) : undefined
        }
      />
      <div className="p-6 space-y-3">
        {feedback && <InlineAlert type={feedbackTone} message={feedback} />}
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
      <Dialog
        open={createOpen}
        onClose={() => {
          if (createBusy) return;
          setCreateOpen(false);
          setCreateForm(emptyCreateForm());
          setCreateError(null);
        }}
        title="사용자 등록"
        description="초기 비밀번호와 역할을 함께 지정할 수 있습니다."
        size="md"
        footer={
          <>
            <Button
              variant="outline"
              onClick={() => {
                setCreateOpen(false);
                setCreateForm(emptyCreateForm());
                setCreateError(null);
              }}
              disabled={createBusy}
            >
              취소
            </Button>
            <Button onClick={() => { void submitCreate(); }} loading={createBusy}>
              등록
            </Button>
          </>
        }
      >
        <div className="space-y-3 text-sm">
          {createError && <InlineAlert type="error" message={createError} />}
          <Field label="아이디">
            <input
              value={createForm.username}
              onChange={event => setCreateForm(prev => ({ ...prev, username: event.target.value }))}
              className="w-full border border-slate-200 rounded-lg px-3 py-1.5 font-mono text-xs"
              autoComplete="off"
            />
          </Field>
          <Field label="이름">
            <input
              value={createForm.display_name}
              onChange={event => setCreateForm(prev => ({ ...prev, display_name: event.target.value }))}
              className="w-full border border-slate-200 rounded-lg px-3 py-1.5"
            />
          </Field>
          <Field label="이메일">
            <input
              type="email"
              value={createForm.email}
              onChange={event => setCreateForm(prev => ({ ...prev, email: event.target.value }))}
              className="w-full border border-slate-200 rounded-lg px-3 py-1.5"
            />
          </Field>
          <Field label="초기 비밀번호">
            <input
              type="password"
              value={createForm.password}
              onChange={event => setCreateForm(prev => ({ ...prev, password: event.target.value }))}
              className="w-full border border-slate-200 rounded-lg px-3 py-1.5"
              autoComplete="new-password"
            />
          </Field>
          <Field label="비밀번호 확인">
            <input
              type="password"
              value={createForm.password_confirm}
              onChange={event => setCreateForm(prev => ({ ...prev, password_confirm: event.target.value }))}
              className="w-full border border-slate-200 rounded-lg px-3 py-1.5"
              autoComplete="new-password"
            />
          </Field>
          <Field label="상태">
            <select
              value={createForm.status}
              onChange={event => setCreateForm(prev => ({ ...prev, status: event.target.value as UserStatus }))}
              className="w-full border border-slate-200 rounded-lg px-3 py-1.5 bg-white"
            >
              <option value="ACTIVE">활성 (ACTIVE)</option>
              <option value="INACTIVE">비활성 (INACTIVE)</option>
              <option value="LOCKED">잠금 (LOCKED)</option>
            </select>
          </Field>
          <Field label="역할">
            {rolesLoading && <p className="text-xs text-slate-500">역할 목록을 불러오는 중…</p>}
            {!rolesLoading && createRoles.length === 0 && (
              <p className="text-xs text-slate-500">등록된 역할이 없습니다.</p>
            )}
            <div className="space-y-1.5 max-h-40 overflow-auto">
              {createRoles.map(role => (
                <label key={role.id} className="flex items-center gap-2 p-2 rounded-lg bg-slate-50 text-sm">
                  <input
                    type="checkbox"
                    checked={createForm.role_ids.includes(role.id)}
                    disabled={createBusy}
                    onChange={() => toggleCreateRole(role.id)}
                  />
                  <span>{role.name}</span>
                  <span className="text-xs text-slate-400 font-mono">({role.code})</span>
                </label>
              ))}
            </div>
          </Field>
        </div>
      </Dialog>
      <ConfirmDialog
        open={pendingDelete != null}
        onClose={() => { if (!deleting) setPendingDelete(null); }}
        onConfirm={() => { void confirmDelete(); }}
        title="사용자 삭제"
        description={
          pendingDelete
            ? userDeleteConfirmDescription(pendingDelete.display_name, pendingDelete.username)
            : ''
        }
        confirmLabel="삭제"
        danger
        loading={deleting}
      />
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block space-y-1">
      <span className="text-xs text-slate-500">{label}</span>
      {children}
    </label>
  );
}
