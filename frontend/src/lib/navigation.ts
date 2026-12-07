import {
  Activity,
  BarChart3,
  Bot,
  BookOpen,
  Gauge,
  Inbox,
  LayoutDashboard,
  Plug,
  ScrollText,
  Settings,
  ShieldCheck,
  Ticket,
  Users,
  UsersRound,
  Workflow,
  type LucideIcon,
} from "lucide-react";

export type NavItem = {
  href: string;
  label: string;
  icon: LucideIcon;
  description: string;
  /** Development phase in which the page becomes fully functional. */
  phase: number;
  group: "Support" | "Intelligence" | "Operations" | "Workspace";
};

export const NAV_ITEMS: NavItem[] = [
  { href: "/overview", label: "Overview", icon: LayoutDashboard, group: "Support", phase: 9,
    description: "Live queue snapshot; full KPIs, trends and AI insights from real activity." },
  { href: "/inbox", label: "Inbox", icon: Inbox, group: "Support", phase: 2,
    description: "Three-column conversation workspace with AI, Human and Copilot modes." },
  { href: "/tickets", label: "Tickets", icon: Ticket, group: "Support", phase: 2,
    description: "Full ticket lifecycle: filtering, bulk actions, merging and activity history." },
  { href: "/customers", label: "Customers", icon: UsersRound, group: "Support", phase: 2,
    description: "Customer profiles with orders, subscriptions, tickets and activity timelines." },
  { href: "/ai-agents", label: "AI Agents", icon: Bot, group: "Intelligence", phase: 3,
    description: "Model status, decision thresholds, the resolution pipeline and every AI run." },
  { href: "/knowledge", label: "Knowledge Base", icon: BookOpen, group: "Intelligence", phase: 4,
    description: "Documents and FAQs the AI answers from, with versioning and a retrieval playground." },
  { href: "/ai-quality", label: "AI Quality", icon: ShieldCheck, group: "Intelligence", phase: 5,
    description: "Response quality scoring, thresholds, calibration and evaluation runs." },
  { href: "/analytics", label: "Analytics", icon: BarChart3, group: "Intelligence", phase: 9,
    description: "Support, AI, knowledge and agent metrics computed from recorded events." },
  { href: "/automation", label: "Automation Rules", icon: Workflow, group: "Operations", phase: 7,
    description: "Trigger → conditions → actions rules, without arbitrary code execution." },
  { href: "/sla", label: "SLA Management", icon: Gauge, group: "Operations", phase: 7,
    description: "Policies, business calendars, breach-risk monitoring and escalation." },
  { href: "/integrations", label: "Integrations", icon: Plug, group: "Operations", phase: 8,
    description: "Shopify, HubSpot, email, REST adapters and the embeddable website widget." },
  { href: "/audit-logs", label: "Audit Logs", icon: ScrollText, group: "Operations", phase: 9,
    description: "Tamper-evident audit trail and AI execution inspector." },
  { href: "/team", label: "Team", icon: Users, group: "Workspace", phase: 2,
    description: "Members, invitations and role-based access control." },
  { href: "/settings", label: "Settings", icon: Settings, group: "Workspace", phase: 2,
    description: "Workspace profile, languages, AI defaults and system status." },
];

export const NAV_GROUPS = ["Support", "Intelligence", "Operations", "Workspace"] as const;

export function findNavItem(pathname: string): NavItem | undefined {
  return NAV_ITEMS.find((i) => pathname === i.href || pathname.startsWith(`${i.href}/`));
}

export const SystemIcon = Activity;
