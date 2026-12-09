"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { api, setUnauthorizedHandler, tokenStore } from "./api";
import type { User } from "./types";

type AuthResponse = { access_token: string; user: User };

type AuthCtx = {
  user: User | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<void>;
  register: (name: string, email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  refresh: () => Promise<void>;
  setUser: (u: User) => void;
};

const Ctx = createContext<AuthCtx | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async () => {
    if (!tokenStore.get()) {
      setUser(null);
      setLoading(false);
      return;
    }
    try {
      setUser(await api.get<User>("/auth/me"));
    } catch {
      tokenStore.clear();
      setUser(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => setUser(null));
    // Initial session check runs once on mount; state updates happen after the async call resolves.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh();
    return () => setUnauthorizedHandler(null);
  }, [refresh]);

  const value = useMemo<AuthCtx>(() => ({
    user,
    loading,
    refresh,
    setUser,
    async login(email, password) {
      const r = await api.post<AuthResponse>("/auth/login", { email, password });
      tokenStore.set(r.access_token);
      setUser(r.user);
    },
    async register(name, email, password) {
      const r = await api.post<AuthResponse>("/auth/register", { name, email, password });
      tokenStore.set(r.access_token);
      setUser(r.user);
    },
    async logout() {
      try {
        await api.post("/auth/logout");
      } catch {
        /* token may already be invalid */
      }
      tokenStore.clear();
      setUser(null);
    },
  }), [user, loading, refresh]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth must be used inside AuthProvider");
  return v;
}
