import { useMemo, useState } from 'react';
import { Outlet, NavLink, useNavigate, useLocation } from 'react-router';
import {
  LayoutDashboard, Play, Calendar, CheckSquare,
  Bot, GitBranch, Server, Wrench, Globe, Factory,
  Users, Shield, Clock, ScrollText, Settings, Briefcase,
  ChevronDown, ChevronRight, Bell, User,
  LogOut, ChevronLeft, Zap, Activity
} from 'lucide-react';
import PermissionGate from '../PermissionGate';
import { hasPermission, type Permission } from '../../domain';
import { useAuth } from '../../auth/useAuth';
import { isApiError } from '../../api/client';

interface NavItem {
  label: string;
  path?: string;
  icon?: React.ReactNode;
  children?: NavItem[];
  /**
   * Formal permission code only (docs/06 catalog).
   * Omit when mapping is unclear — preserve prior always-visible UX (RBAC-UX01 gaps).
   * Frontend PermissionGate is UX only. Backend authorization remains authoritative.
   */
  permission?: Permission;
  /** Require live ADMIN Role membership (OPS-USER-01). Not a Permission code. */
  requireAdmin?: boolean;
}

/**
 * RBAC-UX01 formal mapping. Gaps (ungated, prior visibility preserved):
 * - /workflows — no workflow.read (only workflow.execute)
 * - /admin/model-profiles, /admin/jobs, /admin/settings — no admin.* bootstrap codes
 * - /admin/users, /admin/roles — gated by live ADMIN Role (OPS-USER-01)
 * - /run (에이전트 실행) — no dedicated agent.execute UX code beyond grants
 */
const navConfig: NavItem[] = [
  { label: '대시보드', path: '/', icon: <LayoutDashboard size={16} /> },
  {
    label: '업무 실행',
    icon: <Briefcase size={16} />,
    children: [
      { label: '에이전트 실행', path: '/run', icon: <Play size={14} /> },
      { label: '실행 이력', path: '/executions', icon: <Activity size={14} />, permission: 'execution.read' },
      { label: '예약 실행', path: '/schedules', icon: <Calendar size={14} />, permission: 'schedule.manage' },
      { label: '승인 요청', path: '/approvals', icon: <CheckSquare size={14} />, permission: 'approval.decide' },
    ],
  },
  {
    label: '구성 관리',
    icon: <Zap size={16} />,
    children: [
      { label: '에이전트 관리', path: '/agents', icon: <Bot size={14} />, permission: 'agent.read' },
      // Gap: no workflow.read — leave ungated
      { label: '워크플로 관리', path: '/workflows', icon: <GitBranch size={14} /> },
    ],
  },
  {
    label: 'MCP',
    icon: <Server size={16} />,
    children: [
      { label: 'MCP 서버', path: '/mcp/servers', icon: <Server size={14} />, permission: 'mcp.server.read' },
      { label: 'MCP 도구', path: '/mcp/tools', icon: <Wrench size={14} />, permission: 'mcp.tool.read' },
      { label: '외부 MCP 탐색', path: '/mcp/discovery', icon: <Globe size={14} />, permission: 'mcp.server.read' },
      { label: 'Factory 실제 작업', path: '/tool-factory/jobs', icon: <Factory size={14} />, permission: 'mcp.server.read' },
      { label: '도구 생성 (시연)', path: '/tool-factory', icon: <Factory size={14} />, permission: 'mcp.server.read' },
    ],
  },
  {
    label: '시스템 관리',
    icon: <Shield size={16} />,
    children: [
      // Gaps: model-profiles/jobs/settings — no formal admin.* codes
      { label: '사용자 관리', path: '/admin/users', icon: <Users size={14} />, requireAdmin: true },
      { label: '역할 및 권한', path: '/admin/roles', icon: <Shield size={14} />, requireAdmin: true },
      { label: '승인 정책', path: '/admin/approval-policies', icon: <CheckSquare size={14} />, permission: 'approval.policy.manage' },
      { label: '모델 설정', path: '/admin/model-profiles', icon: <Bot size={14} /> },
      { label: '감사 기록', path: '/admin/audit-logs', icon: <ScrollText size={14} />, permission: 'audit.read' },
      { label: '백그라운드 작업', path: '/admin/jobs', icon: <Clock size={14} /> },
      { label: '시스템 설정', path: '/admin/settings', icon: <Settings size={14} /> },
    ],
  },
];

function navItemAllowed(
  item: NavItem,
  permissions: readonly string[],
  isAdminUser: boolean,
): boolean {
  if (item.children?.length) {
    return item.children.some(child => navItemAllowed(child, permissions, isAdminUser));
  }
  if (item.requireAdmin && !isAdminUser) return false;
  if (!item.permission) return true;
  return hasPermission(item.permission, permissions);
}

function NavSection({
  item,
  collapsed,
  level = 0,
  permissions,
  isAdminUser,
}: {
  item: NavItem;
  collapsed: boolean;
  level?: number;
  permissions: readonly string[];
  isAdminUser: boolean;
}) {
  const location = useLocation();
  const [open, setOpen] = useState(() => {
    if (!item.children) return false;
    return item.children.some(c => c.path && location.pathname.startsWith(c.path));
  });

  if (!navItemAllowed(item, permissions, isAdminUser)) {
    return null;
  }

  const wrapPermission = (node: React.ReactNode, permission?: Permission) => {
    if (!permission) return node;
    // Frontend PermissionGate is UX only. Backend authorization remains authoritative.
    return <PermissionGate permission={permission}>{node}</PermissionGate>;
  };

  if (item.path) {
    const isActive = item.path === '/'
      ? location.pathname === '/'
      : location.pathname.startsWith(item.path);
    return wrapPermission(
      <NavLink
        to={item.path}
        title={collapsed ? item.label : undefined}
        className={`flex items-center gap-2.5 px-3 py-2 rounded-md text-sm transition-colors duration-100
          ${level > 0 ? 'ml-4 pl-2.5' : ''}
          ${isActive
            ? 'bg-indigo-600 text-white font-medium'
            : 'text-slate-400 hover:text-slate-100 hover:bg-slate-800'
          }`}
      >
        {item.icon && <span className="shrink-0">{item.icon}</span>}
        {!collapsed && <span className="truncate">{item.label}</span>}
      </NavLink>,
      item.permission,
    );
  }

  const visibleChildren = (item.children ?? []).filter(c =>
    navItemAllowed(c, permissions, isAdminUser),
  );
  if (visibleChildren.length === 0) {
    return null;
  }

  const hasActiveChild = visibleChildren.some(c => c.path && location.pathname.startsWith(c.path));

  return (
    <div>
      <button
        onClick={() => setOpen(v => !v)}
        title={collapsed ? item.label : undefined}
        className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-md text-sm transition-colors duration-100
          ${hasActiveChild ? 'text-slate-100' : 'text-slate-400 hover:text-slate-100 hover:bg-slate-800'}`}
      >
        {item.icon && <span className="shrink-0">{item.icon}</span>}
        {!collapsed && (
          <>
            <span className="flex-1 truncate text-left font-medium">{item.label}</span>
            {open ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
          </>
        )}
      </button>
      {!collapsed && open && (
        <div className="mt-0.5 space-y-0.5">
          {visibleChildren.map(child => (
            <NavSection
              key={child.label}
              item={child}
              collapsed={collapsed}
              level={level + 1}
              permissions={permissions}
              isAdminUser={isAdminUser}
            />
          ))}
        </div>
      )}
    </div>
  );
}

function userInitial(displayName: string | undefined, username: string | undefined): string {
  const source = (displayName || username || '?').trim();
  return source.charAt(0).toUpperCase() || '?';
}

export default function AppShell() {
  const [collapsed, setCollapsed] = useState(false);
  const [userMenuOpen, setUserMenuOpen] = useState(false);
  const [logoutError, setLogoutError] = useState('');
  const [logoutLoading, setLogoutLoading] = useState(false);
  const navigate = useNavigate();
  const { user, logout, permissions, isAdmin } = useAuth();
  const isAdminUser = isAdmin();

  const visibleNav = useMemo(
    () => navConfig.filter(item => navItemAllowed(item, permissions, isAdminUser)),
    [permissions, isAdminUser],
  );

  const handleLogout = async () => {
    if (logoutLoading) return;
    setLogoutError('');
    setLogoutLoading(true);
    try {
      await logout();
      navigate('/login', { replace: true });
    } catch (error) {
      if (isApiError(error) && error.status === 401 && error.code === 'AUTH_SESSION_INVALID') {
        navigate('/login', { replace: true });
        return;
      }
      setLogoutError(isApiError(error) ? error.message : '로그아웃에 실패했습니다. 다시 시도하세요.');
    } finally {
      setLogoutLoading(false);
    }
  };

  const displayName = user?.display_name || user?.username || 'User';
  const email = user?.email ?? '';
  const initial = userInitial(user?.display_name, user?.username);

  return (
    <div className="flex h-full bg-slate-50">
      {/* Sidebar */}
      <aside
        className={`sidebar-transition flex-shrink-0 flex flex-col bg-slate-900 border-r border-slate-700/50 ${collapsed ? 'w-14' : 'w-60'}`}
        style={{ height: '100vh', position: 'sticky', top: 0 }}
      >
        {/* Logo */}
        <div className="flex items-center gap-2.5 px-3 py-4 border-b border-slate-700/50">
          <div className="w-7 h-7 rounded-lg bg-indigo-600 flex items-center justify-center shrink-0">
            <Zap size={14} className="text-white" />
          </div>
          {!collapsed && (
            <div className="min-w-0">
              <div className="text-sm font-semibold text-white">MCPFlow</div>
              <div className="text-[10px] text-slate-400 truncate">AI 업무 자동화 플랫폼</div>
            </div>
          )}
        </div>

        {/* Nav */}
        <nav className="flex-1 overflow-y-auto py-3 px-2 space-y-0.5">
          {visibleNav.map(item => (
            <NavSection
              key={item.label}
              item={item}
              collapsed={collapsed}
              permissions={permissions}
              isAdminUser={isAdminUser}
            />
          ))}
        </nav>

        {/* Collapse toggle */}
        <div className="border-t border-slate-700/50 p-2">
          <button
            onClick={() => setCollapsed(v => !v)}
            aria-label={collapsed ? '메뉴 펼치기' : '메뉴 접기'}
            className="w-full flex items-center justify-center p-2 rounded-md text-slate-400 hover:text-slate-100 hover:bg-slate-800 transition-colors"
          >
            {collapsed ? <ChevronRight size={14} /> : <ChevronLeft size={14} />}
          </button>
        </div>
      </aside>

      {/* Main area */}
      <div className="flex-1 flex flex-col min-w-0 overflow-hidden">
        {/* Top bar */}
        <header className="flex items-center justify-between h-12 bg-white border-b border-slate-200 px-4 shrink-0">
          <div className="flex items-center gap-2 text-sm text-slate-500">
            {/* breadcrumb injected by screens */}
          </div>
          <div className="flex items-center gap-2">
            <button aria-label="알림" className="p-1.5 rounded-md text-slate-500 hover:text-slate-700 hover:bg-slate-100 relative">
              <Bell size={16} />
              <span className="absolute top-1 right-1 w-1.5 h-1.5 bg-red-500 rounded-full" />
            </button>
            <div className="relative">
              <button
                onClick={() => setUserMenuOpen(v => !v)}
                className="flex items-center gap-2 px-2.5 py-1.5 rounded-md text-sm text-slate-700 hover:bg-slate-100 transition-colors"
              >
                <div className="w-6 h-6 rounded-full bg-indigo-600 flex items-center justify-center text-white text-xs font-medium">
                  {initial}
                </div>
                <div className="text-left hidden sm:block">
                  <div className="text-xs font-medium leading-none">{displayName}</div>
                  <div className="text-[10px] text-slate-400 leading-none mt-0.5">{user?.username ?? ''}</div>
                </div>
                <ChevronDown size={12} className="text-slate-400" />
              </button>
              {userMenuOpen && (
                <div className="absolute right-0 top-full mt-1 w-48 bg-white rounded-lg shadow-lg border border-slate-200 py-1 z-50">
                  <div className="px-3 py-2 border-b border-slate-100">
                    <div className="text-xs font-semibold text-slate-800">{displayName}</div>
                    {email ? <div className="text-xs text-slate-500">{email}</div> : null}
                    {user?.username ? <div className="text-xs text-slate-400 mt-0.5">@{user.username}</div> : null}
                  </div>
                  <button type="button" className="w-full flex items-center gap-2 px-3 py-2 text-sm text-slate-700 hover:bg-slate-50">
                    <User size={13} /> 프로필
                  </button>
                  {logoutError ? (
                    <div className="px-3 py-2 text-xs text-red-600 border-t border-slate-100">{logoutError}</div>
                  ) : null}
                  <button
                    type="button"
                    onClick={() => void handleLogout()}
                    disabled={logoutLoading}
                    className="w-full flex items-center gap-2 px-3 py-2 text-sm text-red-600 hover:bg-red-50 disabled:opacity-60"
                  >
                    <LogOut size={13} /> {logoutLoading ? '로그아웃 중…' : '로그아웃'}
                  </button>
                </div>
              )}
            </div>
          </div>
        </header>

        {/* Page content */}
        <main className="flex-1 overflow-auto">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
