import { createBrowserRouter } from 'react-router';
import AppShell from './components/layout/AppShell';
import RequireAuth from './components/RequireAuth';
import RequireAdmin from './components/RequireAdmin';

// Auth
import Login from './screens/Login';

// Work
import Dashboard from './screens/Dashboard';
import AgentRun from './screens/work/AgentRun';
import AgentRunLive from './screens/work/AgentRunLive';
import Executions from './screens/work/Executions';
import ExecutionDetail from './screens/work/ExecutionDetail';
import Approvals from './screens/work/Approvals';
import ApprovalDetail from './screens/work/ApprovalDetail';
import Schedules from './screens/work/Schedules';
import ScheduleEdit from './screens/work/ScheduleEdit';

// Build
import Agents from './screens/build/Agents';
import AgentDetail from './screens/build/AgentDetail';
import AgentEdit from './screens/build/AgentEdit';
import Workflows from './screens/build/Workflows';
import WorkflowDetail from './screens/build/WorkflowDetail';
import WorkflowNew from './screens/build/WorkflowNew';
import WorkflowPlanEditor from './screens/build/WorkflowPlanEditor';

// MCP
import MCPServers from './screens/mcp/MCPServers';
import MCPServerNew from './screens/mcp/MCPServerNew';
import MCPServerDetail from './screens/mcp/MCPServerDetail';
import MCPTools from './screens/mcp/MCPTools';
import MCPToolDetail from './screens/mcp/MCPToolDetail';
import ExternalDiscovery from './screens/mcp/ExternalDiscovery';
import ToolFactory from './screens/mcp/ToolFactory';
import FactoryJobs from './screens/mcp/FactoryJobs';
import FactoryJobNew from './screens/mcp/FactoryJobNew';
import FactoryJobDetail from './screens/mcp/FactoryJobDetail';
import FactoryJobCandidates from './screens/mcp/FactoryJobCandidates';
import FactoryBuildRecord from './screens/mcp/FactoryBuildRecord';
import FactoryPackageDetail from './screens/mcp/FactoryPackageDetail';
import FactoryTestRunDetail from './screens/mcp/FactoryTestRunDetail';
import FactoryReviewDetail from './screens/mcp/FactoryReviewDetail';
import ToolFactoryNew from './screens/mcp/ToolFactoryNew';
import FactoryBuildDetail from './screens/mcp/FactoryBuildDetail';

// Admin
import Users from './screens/admin/Users';
import UserDetail from './screens/admin/UserDetail';
import Roles from './screens/admin/Roles';
import ApprovalPolicies from './screens/admin/ApprovalPolicies';
import ModelProfiles from './screens/admin/ModelProfiles';
import ModelProfileDetail from './screens/admin/ModelProfileDetail';
import AuditLogs from './screens/admin/AuditLogs';
import Jobs from './screens/admin/Jobs';
import JobDetail from './screens/admin/JobDetail';
import SystemSettings from './screens/admin/SystemSettings';

export const router = createBrowserRouter([
  {
    path: '/login',
    Component: Login,
  },
  {
    path: '/',
    Component: RequireAuth,
    children: [
      {
        Component: AppShell,
        children: [
          { index: true, Component: Dashboard },

          // Work
          { path: 'run', Component: AgentRunLive },
          { path: 'run/:conversationId', Component: AgentRunLive },
          { path: 'run/demo', Component: AgentRun },
          { path: 'executions', Component: Executions },
          { path: 'executions/:executionId', Component: ExecutionDetail },
          { path: 'approvals', Component: Approvals },
          { path: 'approvals/:approvalId', Component: ApprovalDetail },
          { path: 'schedules', Component: Schedules },
          { path: 'schedules/new', Component: ScheduleEdit },
          { path: 'schedules/:id/edit', Component: ScheduleEdit },

          // Build
          { path: 'agents', Component: Agents },
          { path: 'agents/:agentId', Component: AgentDetail },
          { path: 'agents/:agentId/versions/:versionId/edit', Component: AgentEdit },
          { path: 'workflows', Component: Workflows },
          { path: 'workflows/new', Component: WorkflowNew },
          { path: 'workflows/:workflowId', Component: WorkflowDetail },
          { path: 'workflows/:workflowId/versions/:versionId/edit', Component: WorkflowPlanEditor },

          // MCP
          { path: 'mcp/servers', Component: MCPServers },
          { path: 'mcp/servers/new', Component: MCPServerNew },
          { path: 'mcp/servers/:serverId', Component: MCPServerDetail },
          { path: 'mcp/tools', Component: MCPTools },
          { path: 'mcp/tools/:toolId', Component: MCPToolDetail },
          { path: 'mcp/discovery', Component: ExternalDiscovery },
          { path: 'tool-factory', Component: ToolFactory },
          { path: 'tool-factory/jobs', Component: FactoryJobs },
          { path: 'tool-factory/jobs/new', Component: FactoryJobNew },
          { path: 'tool-factory/jobs/:jobId', Component: FactoryJobDetail },
          { path: 'tool-factory/jobs/:jobId/candidates', Component: FactoryJobCandidates },
          { path: 'tool-factory/builds/:buildId', Component: FactoryBuildRecord },
          { path: 'tool-factory/artifacts/:packageId', Component: FactoryPackageDetail },
          { path: 'tool-factory/test-runs/:testRunId', Component: FactoryTestRunDetail },
          { path: 'tool-factory/reviews/:reviewId', Component: FactoryReviewDetail },
          { path: 'tool-factory/new', Component: ToolFactoryNew },
          { path: 'tool-factory/:buildId', Component: FactoryBuildDetail },

          // Admin-only screens (UX guard; backend remains authoritative).
          {
            Component: RequireAdmin,
            children: [
              { path: 'admin/users', Component: Users },
              { path: 'admin/users/:userId', Component: UserDetail },
              { path: 'admin/roles', Component: Roles },
              { path: 'admin/model-profiles', Component: ModelProfiles },
              { path: 'admin/model-profiles/:profileId', Component: ModelProfileDetail },
              { path: 'admin/jobs', Component: Jobs },
              { path: 'admin/jobs/:jobId', Component: JobDetail },
              { path: 'admin/settings', Component: SystemSettings },
            ],
          },
          // Explicitly delegated permissions remain independent of ADMIN.
          { path: 'admin/approval-policies', Component: ApprovalPolicies },
          { path: 'admin/audit-logs', Component: AuditLogs },
        ],
      },
    ],
  },
]);
