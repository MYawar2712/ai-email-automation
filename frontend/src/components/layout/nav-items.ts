import {
  Bot,
  BookOpen,
  CheckCheck,
  Fingerprint,
  Inbox,
  LayoutDashboard,
  type LucideIcon,
  Plug,
  Settings,
  Workflow,
} from "lucide-react";

export type NavItem = { href: string; label: string; icon: LucideIcon; count?: "approvals" };
export type NavGroup = { label: string; items: NavItem[] };

export const NAV_GROUPS: NavGroup[] = [
  {
    label: "Mail",
    items: [
      { href: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
      { href: "/inbox", label: "Inbox", icon: Inbox },
      { href: "/approvals", label: "Approvals", icon: CheckCheck, count: "approvals" },
    ],
  },
  {
    label: "Assistant",
    items: [
      { href: "/ai-settings", label: "AI settings", icon: Bot },
      { href: "/mailprint", label: "MailPrint", icon: Fingerprint },
      { href: "/knowledge-base", label: "Knowledge base", icon: BookOpen },
      { href: "/automation", label: "Automation", icon: Workflow },
    ],
  },
  {
    label: "Account",
    items: [
      { href: "/integrations", label: "Integrations", icon: Plug },
      { href: "/settings", label: "Settings", icon: Settings },
    ],
  },
];

export const NAV_ITEMS: NavItem[] = NAV_GROUPS.flatMap((group) => group.items);
