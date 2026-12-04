import { Link, Outlet } from 'react-router';
import { useAuth } from '../auth/useAuth';

/** UI guard for ADMIN-only screens. RequireAuth is the parent route. */
export default function RequireAdmin() {
  const { isAdmin } = useAuth();

  if (isAdmin()) return <Outlet />;

  return (
    <section className="p-6" role="alert">
      <h1 className="text-lg font-semibold text-slate-800">접근 권한이 없습니다</h1>
      <p className="mt-2 text-sm text-slate-600">시스템 관리자만 이 화면에 접근할 수 있습니다.</p>
      <Link to="/" className="mt-4 inline-block text-sm text-indigo-600">대시보드로 이동</Link>
    </section>
  );
}
