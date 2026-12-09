import { ArrowRight, BarChart3, FileSpreadsheet, MessageSquareText, ShieldCheck, Sparkles, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { Logo } from "@/components/logo";
import { ThemeToggle } from "@/components/theme";

const FEATURES = [
  { icon: FileSpreadsheet, title: "Upload CSV & Excel", text: "Encoding, delimiter and worksheet detection. Your original file is never modified." },
  { icon: BarChart3, title: "Dynamic KPIs & charts", text: "Explainable metrics and charts chosen from your columns — sales, HR, marketing, inventory or anything tabular." },
  { icon: TriangleAlert, title: "Anomalies, not alarms", text: "IQR, Z-score and time-series checks flag potential anomalies with evidence you can verify." },
  { icon: Sparkles, title: "AI-assisted insights", text: "Plain-language findings grounded in computed numbers. Works without an AI key; LLMs only with your consent." },
  { icon: MessageSquareText, title: "Chat with your data", text: "Ask questions in plain English. Answers come from controlled, validated queries — never generated code." },
  { icon: ShieldCheck, title: "Reports you can share", text: "Download PDF, Excel and CSV reports, and save dashboards to revisit later." },
];

export default function Home() {
  return (
    <div className="min-h-screen">
      <header className="mx-auto flex max-w-6xl items-center justify-between px-6 py-5">
        <Logo />
        <nav className="flex items-center gap-2">
          <ThemeToggle />
          <Link href="/login" className="rounded-md px-3 py-1.5 text-sm text-ink-2 hover:text-ink">Sign in</Link>
          <Link href="/register" className="rounded-md bg-accent px-3.5 py-1.5 text-sm font-medium text-accent-fg hover:opacity-90">Get started</Link>
        </nav>
      </header>

      <main className="mx-auto max-w-6xl px-6">
        <section className="py-20 text-center sm:py-28">
          <p className="mb-4 inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-3 py-1 text-xs text-ink-2">
            <Sparkles className="size-3.5 text-accent" /> Automated business intelligence
          </p>
          <h1 className="mx-auto max-w-3xl text-4xl font-semibold tracking-tight text-ink sm:text-6xl">Turn Your Data Into Decisions</h1>
          <p className="mx-auto mt-5 max-w-2xl text-base text-ink-2 sm:text-lg">
            Drop in a spreadsheet. InsightFlow profiles it, recommends the right KPIs and charts, flags what looks unusual and explains it — in minutes, with numbers you can trust.
          </p>
          <div className="mt-8 flex justify-center gap-3">
            <Link href="/register" className="inline-flex items-center gap-1.5 rounded-md bg-accent px-5 py-2.5 text-sm font-medium text-accent-fg hover:opacity-90">
              Analyse a file <ArrowRight className="size-4" />
            </Link>
            <Link href="/login" className="rounded-md border border-line bg-surface px-5 py-2.5 text-sm font-medium text-ink hover:bg-surface-2">Sign in</Link>
          </div>
        </section>

        <section className="grid gap-4 pb-24 sm:grid-cols-2 lg:grid-cols-3">
          {FEATURES.map((f) => (
            <div key={f.title} className="rounded-xl border border-line bg-surface p-5">
              <f.icon className="mb-3 size-5 text-accent" aria-hidden />
              <h2 className="text-sm font-semibold text-ink">{f.title}</h2>
              <p className="mt-1.5 text-[13px] leading-relaxed text-ink-2">{f.text}</p>
            </div>
          ))}
        </section>
      </main>
      <footer className="border-t border-line py-6 text-center text-xs text-ink-3">
        Numbers are computed deterministically; AI only interprets them.
      </footer>
    </div>
  );
}
