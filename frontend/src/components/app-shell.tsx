"use client";

import { Database, LayoutDashboard, LogOut, Settings } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { use, useEffect } from "react";
import { browser } from "react-dom";
import { Logo } from "@/components/logo";
import { ThemeToggle } from "@/components/theme";
import { Spinner } from "@/components/ui";
import { useAuth } from "@/lib/auth";
import { cn } from "@/lib/utils";

const NAV = [
  { href: "/app", label: "Datasets", icon: Database, match: (p: string) => p === "/app" || p.startsWith("/app/datasets") },
  { href: "/app/dashboards", label: "Dashboards", icon: LayoutDashboard, match: (p: string) => p.startsWith("/app/dashboards") },
  { href: "/app/settings", label: "Settings", icon: Settings, match: (p: string) => p.startsWith("/app/settings") },
];

export function AppShellSkeleton() {
  return (
    <div className="flex min-h-screen items-center justify-center">
      <Spinner className="size-5" />
    </div>
  );
}

/** Browser-only: the session token lives in localStorage, so this subtree never prerenders. */
export function AppShell({ children }: { children: React.ReactNode }) {
  use(browser("Authenticated app: session token is stored in the browser."));
  const { user, loading, logout } = useAuth();
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    if (!loading && !user) router.replace("/login");
  }, [loading, user, router]);

  if (loading || !user) return <AppShellSkeleton />;

  return (
    <div className="flex min-h-screen">
      <aside className="sticky top-0 hidden h-screen w-56 shrink-0 flex-col border-r border-line bg-surface px-3 py-4 md:flex">
        <div className="px-2"><Logo href="/app" /></div>
        <nav className="mt-6 space-y-0.5">
          {NAV.map((n) => (
            <Link key={n.href} href={n.href}
              className={cn("flex items-center gap-2.5 rounded-md px-2.5 py-2 text-sm",
                n.match(pathname) ? "bg-surface-2 font-medium text-ink" : "text-ink-2 hover:bg-surface-2 hover:text-ink")}>
              <n.icon className="size-4" aria-hidden /> {n.label}
            </Link>
          ))}
        </nav>
        <div className="mt-auto border-t border-line pt-3">
          <div className="flex items-center justify-between px-2">
            <div className="min-w-0">
              <p className="truncate text-[13px] font-medium text-ink">{user.name}</p>
              <p className="truncate text-xs text-ink-3">{user.email}</p>
            </div>
            <ThemeToggle />
          </div>
          <button onClick={async () => { await logout(); router.replace("/login"); }}
            className="mt-2 flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-sm text-ink-2 hover:bg-surface-2 hover:text-ink">
            <LogOut className="size-4" aria-hidden /> Sign out
          </button>
        </div>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-between border-b border-line bg-surface px-4 py-3 md:hidden">
          <Logo href="/app" />
          <div className="flex items-center gap-1">
            {NAV.map((n) => (
              <Link key={n.href} href={n.href} aria-label={n.label} className={cn("rounded-md p-2", n.match(pathname) ? "text-ink" : "text-ink-2")}>
                <n.icon className="size-4" />
              </Link>
            ))}
            <ThemeToggle />
          </div>
        </header>
        <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-8 sm:py-8">{children}</main>
      </div>
    </div>
  );
}
