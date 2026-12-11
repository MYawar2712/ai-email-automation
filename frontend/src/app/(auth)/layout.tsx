import { BookOpen, CheckCheck, ShieldCheck } from "lucide-react";

import { BrandMark } from "@/components/layout/app-shell";

const POINTS = [
  { icon: CheckCheck, title: "Drafts, not surprises", text: "Every reply waits for your approval until you choose otherwise." },
  { icon: BookOpen, title: "Grounded in your business", text: "Answers come from your rules, prices and documents." },
  { icon: ShieldCheck, title: "Safe by default", text: "Complaints and payments always go to a human." },
];

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <main className="grid flex-1 lg:grid-cols-2">
      <section className="bg-brand-gradient relative hidden overflow-hidden p-12 text-white lg:flex lg:flex-col lg:justify-between">
        <div className="pointer-events-none absolute -top-24 -left-16 size-80 rounded-full bg-white/10 blur-3xl" aria-hidden />
        <div className="pointer-events-none absolute right-0 bottom-0 size-96 rounded-full bg-white/10 blur-3xl" aria-hidden />
        <div className="relative flex items-center gap-2.5 text-lg font-semibold">
          <BrandMark className="size-9" onGradient />
          AI Email Automation
        </div>
        <div className="relative max-w-md">
          <h2 className="text-3xl font-semibold leading-tight tracking-tight">
            Your inbox, answered in your voice.
          </h2>
          <p className="mt-3 text-white/80">
            The assistant reads new Gmail messages, drafts replies the way you would, and lets you approve them in one click.
          </p>
          <ul className="mt-8 flex flex-col gap-4">
            {POINTS.map(({ icon: Icon, title, text }) => (
              <li key={title} className="flex gap-3">
                <span className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-white/15">
                  <Icon className="size-4" aria-hidden />
                </span>
                <span>
                  <span className="block text-sm font-medium">{title}</span>
                  <span className="block text-sm text-white/75">{text}</span>
                </span>
              </li>
            ))}
          </ul>
        </div>
        <p className="relative text-xs text-white/60">Private workspace · your data stays in your mailbox and database.</p>
      </section>
      <section className="flex items-center justify-center p-6 sm:p-10">
        <div className="flex w-full max-w-sm flex-col gap-6">
          <div className="flex items-center justify-center gap-2.5 text-lg font-semibold lg:hidden">
            <BrandMark />
            AI Email Automation
          </div>
          {children}
        </div>
      </section>
    </main>
  );
}
