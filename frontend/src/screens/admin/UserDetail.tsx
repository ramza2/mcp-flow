import { useCallback, useEffect, useState } from 'react';
import { useNavigate, useParams } from 'react-router';
import { ArrowLeft } from 'lucide-react';
import StatusBadge from '../../components/ui/StatusBadge';
import { TabBar } from '../../components/ui/Tabs';
import Button from '../../components/ui/Button';
import Dialog, { ConfirmDialog } from '../../components/ui/Dialog';
import { ErrorState, InlineAlert, LoadingSkeleton, PermissionDenied } from '../../components/ui/EmptyState';
import { isAbortError, isApiError } from '../../api/client';
import {
  deleteUser,
  getUser,
  listRoles,
  listUserRoles,
  replaceUserRoles,
  resetUserPassword,
  updateUser,
  type AdminRole,
  type AdminUser,
} from '../../api/administration';
import type { UserStatus } from '../../api/authTypes';
import { useAuth } from '../../auth/useAuth';
import ResourceGrantEditor from './ResourceGrantEditor';
import { formatUserDeleteError, isSelfUser } from './userDeleteUx';
import {
  formatUserManageError,
  userDeleteConfirmDescription,
  validatePasswordPair,
} from './userManageUx';

type ProfileFormState = {
  display_name: string;
  email: string;
  status: UserStatus;
};

export default function UserDetail() {
  const { userId } = useParams();
  const navigate = useNavigate();
  const { user: currentUser, isAdmin } = useAuth();
  const canManageUsers = isAdmin();
  const [tab, setTab] = useState('profile');
  const [user, setUser] = useState<AdminUser | null>(null);
  const [roles, setRoles] = useState<AdminRole[]>([]);
  const [selectedRoles, setSelectedRoles] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [forbidden, setForbidden] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [profileSaving, setProfileSaving] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [feedbackTone, setFeedbackTone] = useState<'info' | 'error'>('info');
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [profileForm, setProfileForm] = useState<ProfileFormState | null>(null);
  const [passwordOpen, setPasswordOpen] = useState(false);
  const [password, setPassword] = useState('');
  const [passwordConfirm, setPasswordConfirm] = useState('');
  const [passwordBusy, setPasswordBusy] = useState(false);
  const [passwordError, setPasswordError] = useState<string | null>(null);

  const selfTarget = isSelfUser(userId, currentUser?.id);

  const reload = useCallback(async (signal?: AbortSignal) => {
    if (!userId) throw new Error('잘못된 사용자 주소입니다.');
    const [nextUser, assigned, allRoles] = await Promise.all([
      getUser(userId, signal), listUserRoles(userId, signal), listRoles(signal),
    ]);
    setUser(nextUser);
    setRoles(allRoles);
    setSelectedRoles(assigned.map(role => role.id));
    setProfileForm({
      display_name: nextUser.display_name,
      email: nextUser.email,
      status: nextUser.status,
    });
  }, [userId]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setForbidden(false);
    setError(null);
    setFeedback(null);
    setFeedbackTone('info');
    setDeleteOpen(false);
    setPasswordOpen(false);
    setUser(null);
    reload(controller.signal)
      .catch((err: unknown) => {
        if (isAbortError(err) || controller.signal.aborted) return;
        if (isApiError(err) && err.status === 403) setForbidden(true);
        else setError(isApiError(err) ? err.message : '사용자 정보를 불러오지 못했습니다.');
      })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [reload]);

  async function saveProfile() {
    if (!user || !userId || !profileForm || profileSaving) return;
    const displayName = profileForm.display_name.trim();
    const email = profileForm.email.trim();
    if (!displayName) {
      setFeedbackTone('error');
      setFeedback('이름을 입력하세요.');
      return;
    }
    if (!email) {
      setFeedbackTone('error');
      setFeedback('이메일을 입력하세요.');
      return;
    }
    setProfileSaving(true);
    setFeedback(null);
    setFeedbackTone('info');
    try {
      await updateUser(userId, user.lock_version, {
        display_name: displayName,
        email,
        status: profileForm.status,
      });
      await reload();
      setFeedbackTone('info');
      setFeedback('기본 정보를 저장했습니다.');
    } catch (err) {
      setFeedbackTone('error');
      setFeedback(formatUserManageError(err, '기본 정보 저장에 실패했습니다.'));
      if (isApiError(err) && err.code === 'RESOURCE_VERSION_CONFLICT') {
        try { await reload(); } catch { /* keep conflict guidance */ }
      }
    } finally {
      setProfileSaving(false);
    }
  }

  async function saveRoles() {
    if (!user || !userId || saving) return;
    setSaving(true);
    setFeedback(null);
    setFeedbackTone('info');
    try {
      await replaceUserRoles(userId, selectedRoles, user.lock_version);
      await reload();
      setFeedbackTone('info');
      setFeedback('사용자 역할을 저장했습니다.');
    } catch (err) {
      setFeedbackTone('error');
      setFeedback(formatUserManageError(err, '역할 저장에 실패했습니다.'));
      if (isApiError(err) && err.code === 'RESOURCE_VERSION_CONFLICT') {
        try { await reload(); } catch { /* keep conflict guidance */ }
      }
    } finally {
      setSaving(false);
    }
  }

  async function submitPasswordReset() {
    if (!user || !userId || passwordBusy) return;
    const passwordErrorMessage = validatePasswordPair(password, passwordConfirm, { required: true });
    if (passwordErrorMessage) {
      setPasswordError(passwordErrorMessage);
      return;
    }
    setPasswordBusy(true);
    setPasswordError(null);
    try {
      await resetUserPassword(userId, user.lock_version, password);
      setPasswordOpen(false);
      setPassword('');
      setPasswordConfirm('');
      await reload();
      setFeedbackTone('info');
      setFeedback('비밀번호를 재설정했습니다. 기존 세션은 무효화되었습니다.');
    } catch (err) {
      setPasswordError(formatUserManageError(err, '비밀번호 재설정에 실패했습니다.'));
      if (isApiError(err) && err.code === 'RESOURCE_VERSION_CONFLICT') {
        try { await reload(); } catch { /* keep conflict guidance */ }
      }
    } finally {
      setPasswordBusy(false);
    }
  }

  async function handleDelete() {
    if (!user || !userId || deleting || selfTarget) return;
    setDeleting(true);
    setFeedback(null);
    try {
      await deleteUser(userId, user.lock_version);
      setDeleteOpen(false);
      navigate('/admin/users');
    } catch (err) {
      setFeedbackTone('error');
      if (isApiError(err) && err.code === 'RESOURCE_VERSION_CONFLICT') {
        setDeleteOpen(false);
        setFeedback(formatUserDeleteError(err));
        try {
          await reload();
        } catch {
          /* keep conflict guidance */
        }
      } else {
        setFeedback(formatUserDeleteError(err));
      }
    } finally {
      setDeleting(false);
    }
  }

  function toggleRole(id: string) {
    setSelectedRoles(current => current.includes(id) ? current.filter(v => v !== id) : [...current, id]);
  }

  return (
    <div>
      <div className="bg-white border-b border-slate-200 px-6 py-4">
        <button onClick={() => navigate('/admin/users')} className="flex items-center gap-1.5 text-sm text-slate-500 hover:text-slate-700 mb-3">
          <ArrowLeft size={14} /> 사용자 목록
        </button>
        <div className="flex items-start justify-between gap-3">
          <div>
            <h1 className="text-lg font-semibold text-slate-900">사용자 상세 및 권한</h1>
            {user && <div className="flex items-center gap-2 mt-1">
              <span className="text-sm text-slate-700">{user.display_name}</span>
              <StatusBadge status={user.status} size="sm" />
              <span className="font-mono text-xs text-slate-400">{user.username}</span>
            </div>}
          </div>
          {user && !forbidden && !error && (
            <Button
              size="sm"
              variant="danger"
              disabled={selfTarget || !canManageUsers}
              title={
                !canManageUsers
                  ? 'ADMIN 역할이 필요합니다.'
                  : selfTarget
                    ? '자기 자신은 삭제할 수 없습니다.'
                    : '사용자 삭제'
              }
              onClick={() => {
                setFeedback(null);
                setFeedbackTone('info');
                setDeleteOpen(true);
              }}
            >
              삭제
            </Button>
          )}
        </div>
      </div>
      <div className="bg-white border-b border-slate-200 px-6">
        <TabBar
          tabs={[
            { id: 'profile', label: '기본 정보' },
            { id: 'roles', label: '역할 관리' },
            { id: 'grants', label: '도구·Workflow 접근 권한' },
          ]}
          activeTab={tab}
          onChange={setTab}
        />
      </div>
      <div className="p-6 max-w-3xl space-y-3">
        {loading && <LoadingSkeleton rows={4} />}
        {!loading && forbidden && <PermissionDenied />}
        {!loading && error && <ErrorState message={error} onRetry={() => {
          setLoading(true);
          setError(null);
          void reload().catch(err => setError(isApiError(err) ? err.message : '다시 불러오지 못했습니다.')).finally(() => setLoading(false));
        }} />}
        {!loading && user && profileForm && !error && !forbidden && (
          <>
            {feedback && <InlineAlert type={feedbackTone} message={feedback} />}
            {selfTarget && (
              <InlineAlert type="info" message="현재 로그인한 계정입니다. 자기 자신은 삭제할 수 없습니다." />
            )}
            {tab === 'profile' && (
              <div className="bg-white rounded-xl border border-slate-200 p-4 space-y-3 text-sm">
                <Field label="아이디">
                  <input
                    value={user.username}
                    disabled
                    className="w-full border border-slate-200 rounded-lg px-3 py-1.5 font-mono text-xs bg-slate-50 text-slate-500"
                  />
                  <p className="text-xs text-slate-400 mt-1">아이디는 변경할 수 없습니다.</p>
                </Field>
                <Field label="이름">
                  <input
                    value={profileForm.display_name}
                    disabled={!canManageUsers || profileSaving}
                    onChange={event => setProfileForm(prev => prev ? { ...prev, display_name: event.target.value } : prev)}
                    className="w-full border border-slate-200 rounded-lg px-3 py-1.5"
                  />
                </Field>
                <Field label="이메일">
                  <input
                    type="email"
                    value={profileForm.email}
                    disabled={!canManageUsers || profileSaving}
                    onChange={event => setProfileForm(prev => prev ? { ...prev, email: event.target.value } : prev)}
                    className="w-full border border-slate-200 rounded-lg px-3 py-1.5"
                  />
                </Field>
                <Field label="상태">
                  <select
                    value={profileForm.status}
                    disabled={!canManageUsers || profileSaving}
                    onChange={event => setProfileForm(prev => prev ? { ...prev, status: event.target.value as UserStatus } : prev)}
                    className="w-full border border-slate-200 rounded-lg px-3 py-1.5 bg-white"
                  >
                    <option value="ACTIVE">활성 (ACTIVE)</option>
                    <option value="INACTIVE">비활성 (INACTIVE)</option>
                    <option value="LOCKED">잠금 (LOCKED)</option>
                  </select>
                </Field>
                <Row label="마지막 로그인">{user.last_login_at ? new Date(user.last_login_at).toLocaleString('ko-KR') : '기록 없음'}</Row>
                <div className="flex flex-wrap gap-2 pt-2">
                  <Button
                    size="sm"
                    loading={profileSaving}
                    disabled={!canManageUsers}
                    onClick={() => { void saveProfile(); }}
                  >
                    기본 정보 저장
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={!canManageUsers}
                    onClick={() => {
                      setPassword('');
                      setPasswordConfirm('');
                      setPasswordError(null);
                      setPasswordOpen(true);
                    }}
                  >
                    비밀번호 재설정
                  </Button>
                </div>
              </div>
            )}
            {tab === 'roles' && (
              <div className="bg-white rounded-xl border border-slate-200 p-4 space-y-3">
                <div className="flex justify-between items-center gap-3">
                  <div>
                    <h3 className="text-sm font-semibold text-slate-800">사용자 역할</h3>
                    <p className="text-xs text-slate-500 mt-1">역할의 기능 권한은 [역할 및 권한] 메뉴에서 설정합니다.</p>
                  </div>
                  <Button size="sm" loading={saving} disabled={!canManageUsers} onClick={() => void saveRoles()}>역할 저장</Button>
                </div>
                {roles.length === 0 && <p className="text-sm text-slate-500">등록된 역할이 없습니다.</p>}
                {roles.map(role => (
                  <label key={role.id} className="flex items-center gap-2 p-2.5 rounded-lg bg-slate-50 text-sm">
                    <input type="checkbox" checked={selectedRoles.includes(role.id)} disabled={saving || !canManageUsers} onChange={() => toggleRole(role.id)} />
                    <span>{role.name}</span>
                    <span className="text-xs text-slate-400 font-mono">({role.code})</span>
                  </label>
                ))}
              </div>
            )}
            {tab === 'grants' && userId && <ResourceGrantEditor owner="user" ownerId={userId} />}
          </>
        )}
      </div>
      <Dialog
        open={passwordOpen}
        onClose={() => {
          if (passwordBusy) return;
          setPasswordOpen(false);
          setPassword('');
          setPasswordConfirm('');
          setPasswordError(null);
        }}
        title="비밀번호 재설정"
        description="새 비밀번호로 변경하면 해당 사용자의 기존 세션이 모두 무효화됩니다."
        size="sm"
        footer={
          <>
            <Button
              variant="outline"
              onClick={() => {
                setPasswordOpen(false);
                setPassword('');
                setPasswordConfirm('');
                setPasswordError(null);
              }}
              disabled={passwordBusy}
            >
              취소
            </Button>
            <Button onClick={() => { void submitPasswordReset(); }} loading={passwordBusy}>
              재설정
            </Button>
          </>
        }
      >
        <div className="space-y-3 text-sm">
          {passwordError && <InlineAlert type="error" message={passwordError} />}
          <Field label="새 비밀번호">
            <input
              type="password"
              value={password}
              onChange={event => setPassword(event.target.value)}
              className="w-full border border-slate-200 rounded-lg px-3 py-1.5"
              autoComplete="new-password"
            />
          </Field>
          <Field label="비밀번호 확인">
            <input
              type="password"
              value={passwordConfirm}
              onChange={event => setPasswordConfirm(event.target.value)}
              className="w-full border border-slate-200 rounded-lg px-3 py-1.5"
              autoComplete="new-password"
            />
          </Field>
        </div>
      </Dialog>
      <ConfirmDialog
        open={deleteOpen}
        onClose={() => { if (!deleting) setDeleteOpen(false); }}
        onConfirm={() => { void handleDelete(); }}
        title="사용자 삭제"
        description={
          user
            ? userDeleteConfirmDescription(user.display_name, user.username)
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

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-center gap-4">
      <span className="text-slate-400 w-28 shrink-0 text-xs">{label}</span>
      <span className="text-slate-700">{children}</span>
    </div>
  );
}
