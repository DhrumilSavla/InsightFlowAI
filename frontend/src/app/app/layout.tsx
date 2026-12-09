import { Suspense } from "react";
import { AppShell, AppShellSkeleton } from "@/components/app-shell";

// The signed-in area renders only in the browser (the session lives in localStorage, via `use(browser())`
// in AppShell), so there is nothing for instant-navigation validation to check here. Opt the segment out.
export const instant = false;

export default function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <Suspense fallback={<AppShellSkeleton />}>
      <AppShell>{children}</AppShell>
    </Suspense>
  );
}
