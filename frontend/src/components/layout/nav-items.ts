import {
  Bot,
  BookOpen,
  CheckCheck,
  Inbox,
  LayoutDashboard,
  type LucideIcon,
  Plug,
  Settings,
  Workflow,
} from "lucide-react";

export type NavItem = { href: string; label: string; icon: LucideIcon; phase?: number };

export const NAV_ITEMS: NavItem[] = [
  { href: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
  { href: "/inbox", label: "Inbox", icon: Inbox, phase: 4 },
  { href: "/approvals", label: "Approvals", icon: CheckCheck, phase: 5 },
  { href: "/ai-settings", label: "AI settings", icon: Bot, phase: 2 },
  { href: "/knowledge-base", label: "Knowledge base", icon: BookOpen, phase: 6 },
  { href: "/integrations", label: "Integrations", icon: Plug, phase: 3 },
  { href: "/automation", label: "Automation", icon: Workflow, phase: 5 },
  { href: "/settings", label: "Settings", icon: Settings },
];
