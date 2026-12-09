import type { Metadata } from "next";
import { Toaster } from "sonner";
import { themeScript } from "@/components/theme";
import { AuthProvider } from "@/lib/auth";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "InsightFlow AI — Turn Your Data Into Decisions", template: "%s · InsightFlow AI" },
  description: "Upload CSV or Excel files and get profiling, KPIs, charts, anomalies, AI-assisted insights and reports.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body className="min-h-screen">
        <AuthProvider>{children}</AuthProvider>
        <Toaster position="bottom-right" richColors closeButton />
      </body>
    </html>
  );
}
