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

export type NavItem = { href: string; label: string; icon: LucideIcon };

export const NAV_ITEMS: NavItem[] = [
  { href: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
  { href: "/inbox", label: "Inbox", icon: Inbox },
  { href: "/approvals", label: "Approvals", icon: CheckCheck },
  { href: "/ai-settings", label: "AI settings", icon: Bot },
  { href: "/knowledge-base", label: "Knowledge base", icon: BookOpen },
  { href: "/integrations", label: "Integrations", icon: Plug },
  { href: "/automation", label: "Automation", icon: Workflow },
  { href: "/settings", label: "Settings", icon: Settings },
];
