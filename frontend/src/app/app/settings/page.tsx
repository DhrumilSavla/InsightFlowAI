"use client";

import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Button, Card, CardHeader, Input, Label } from "@/components/ui";
import { api, errorMessage } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { User } from "@/lib/types";

type Info = { llm_configured: boolean; llm_provider: string | null; celery_enabled: boolean; max_upload_mb: number };

export default function SettingsPage() {
  const { user, setUser } = useAuth();
  const [name, setName] = useState(user?.name ?? "");
  const [info, setInfo] = useState<Info | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api.get<Info>("/app/info").then(setInfo).catch(() => {});
  }, []);

  async function update(patch: Partial<Pick<User, "name" | "llm_consent">>) {
    setSaving(true);
    try {
      setUser(await api.patch<User>("/users/me", patch));
      toast.success("Settings saved");
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  if (!user) return null;
  return (
    <div className="max-w-2xl space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-ink">Settings</h1>
        <p className="mt-1 text-sm text-ink-2">{user.email}</p>
      </div>

      <Card>
        <CardHeader title="Profile" />
        <form className="flex items-end gap-3 px-5 py-4" onSubmit={(e) => { e.preventDefault(); if (name.trim()) void update({ name: name.trim() }); }}>
          <div className="flex-1">
            <Label htmlFor="name">Name</Label>
            <Input id="name" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} />
          </div>
          <Button type="submit" loading={saving} disabled={!name.trim() || name.trim() === user.name}>Save</Button>
        </form>
      </Card>

      <Card>
        <CardHeader title="AI interpretation" description="Controls whether summary statistics may be sent to the configured language model." />
        <div className="space-y-3 px-5 py-4 text-[13px] text-ink-2">
          <label className="flex items-start gap-3">
            <input type="checkbox" className="mt-0.5 size-4" checked={user.llm_consent} disabled={saving || !info?.llm_configured}
              onChange={(e) => void update({ llm_consent: e.target.checked })} />
            <span>
              <span className="font-medium text-ink">Allow AI-written insights and chat planning</span>
              <span className="mt-0.5 block">Only aggregated results (KPIs, group totals, trends, anomaly counts) and column names are shared — never raw rows.
                Every number the model writes is checked against the computed values; anything unverifiable is discarded and the rule-based engine is used.</span>
            </span>
          </label>
          <p className="text-xs text-ink-3">
            {info === null ? "Checking server configuration…" : info.llm_configured ? `Configured provider: ${info.llm_provider}.` : "No LLM is configured on this server, so InsightFlow uses its rule-based engine."}
          </p>
        </div>
      </Card>

      {info && (
        <Card>
          <CardHeader title="Server" />
          <dl className="grid grid-cols-2 gap-y-2 px-5 py-4 text-[13px]">
            <dt className="text-ink-2">Maximum upload size</dt><dd className="text-ink">{info.max_upload_mb} MB</dd>
            <dt className="text-ink-2">Background workers</dt><dd className="text-ink">{info.celery_enabled ? "Celery + Redis" : "In-process"}</dd>
          </dl>
        </Card>
      )}
    </div>
  );
}
