import Link from "next/link";

export function Logo({ href = "/" }: { href?: string }) {
  return (
    <Link href={href} className="flex items-center gap-2 font-semibold text-ink">
      <span className="flex size-7 items-center justify-center rounded-md bg-accent text-accent-fg">
        <svg viewBox="0 0 24 24" className="size-4" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden>
          <path d="M4 18V11M10 18V6M16 18v-4M20 6l-4 4-3-2-4 4" />
        </svg>
      </span>
      <span className="text-[15px] tracking-tight">InsightFlow AI</span>
    </Link>
  );
}
