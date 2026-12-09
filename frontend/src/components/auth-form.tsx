"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";
import { Logo } from "@/components/logo";
import { Button, Card, Input, Label } from "@/components/ui";
import { errorMessage } from "@/lib/api";
import { useAuth } from "@/lib/auth";

export function AuthForm({ mode }: { mode: "login" | "register" }) {
  const { login, register } = useAuth();
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    setBusy(true);
    setError(null);
    try {
      if (mode === "login") await login(String(f.get("email")), String(f.get("password")));
      else await register(String(f.get("name")), String(f.get("email")), String(f.get("password")));
      toast.success(mode === "login" ? "Welcome back" : "Account created");
      router.replace("/app");
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-h-screen flex-col items-center justify-center px-4 py-12">
      <div className="mb-8"><Logo /></div>
      <Card className="w-full max-w-sm p-6">
        <h1 className="text-lg font-semibold text-ink">{mode === "login" ? "Sign in" : "Create your account"}</h1>
        <p className="mt-1 text-[13px] text-ink-2">
          {mode === "login" ? "Pick up where you left off." : "Start turning spreadsheets into decisions."}
        </p>
        <form onSubmit={onSubmit} className="mt-6 space-y-4">
          {mode === "register" && (
            <div>
              <Label htmlFor="name">Name</Label>
              <Input id="name" name="name" autoComplete="name" required maxLength={120} />
            </div>
          )}
          <div>
            <Label htmlFor="email">Email</Label>
            <Input id="email" name="email" type="email" autoComplete="email" required />
          </div>
          <div>
            <Label htmlFor="password">Password</Label>
            <Input id="password" name="password" type="password" required minLength={mode === "register" ? 8 : 1} maxLength={72}
              autoComplete={mode === "login" ? "current-password" : "new-password"} />
            {mode === "register" && <p className="mt-1 text-xs text-ink-3">At least 8 characters, with a letter and a number.</p>}
          </div>
          {error && <p role="alert" className="text-[13px] text-bad">{error}</p>}
          <Button type="submit" variant="primary" className="w-full" loading={busy}>
            {mode === "login" ? "Sign in" : "Create account"}
          </Button>
        </form>
      </Card>
      <p className="mt-5 text-[13px] text-ink-2">
        {mode === "login" ? (
          <>No account? <Link className="font-medium text-accent hover:underline" href="/register">Create one</Link></>
        ) : (
          <>Already registered? <Link className="font-medium text-accent hover:underline" href="/login">Sign in</Link></>
        )}
      </p>
    </div>
  );
}
