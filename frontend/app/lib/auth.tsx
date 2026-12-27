"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { z } from "zod";
import {
  clearCsrfToken,
  getApiBase,
  getCsrfToken,
  isStaticBackendMissing,
  isStaticPagesHost,
  setCsrfToken,
} from "./jarvis-chat";

export const STATIC_HOST_MESSAGE =
  "GitHub Pages only hosts the UI, not the JARVIS backend. Open http://localhost:3000 on your Mac, run ./start-tunnel.sh for an HTTPS link, or connect a backend URL below.";

export type AuthUser = {
  id: string;
  username: string;
  email: string;
  display_name: string;
  email_verified: boolean;
  role: "user" | "admin";
};

export const userIdSchema = z
  .string()
  .trim()
  .min(3, "User ID must be at least 3 characters.")
  .max(64, "User ID must be at most 64 characters.")
  .regex(/^[A-Za-z0-9][A-Za-z0-9._@\-]{2,63}$/, "Use letters, numbers, '.', '_', '-', or '@'.");

export const loginSchema = z.object({
  user_id: userIdSchema,
  password: z.string().min(1, "Enter your password.").max(128),
});

export const passwordSchema = z
  .string()
  .min(10, "Use at least 10 characters.")
  .max(128, "Use at most 128 characters.")
  .refine((v) => /[a-z]/.test(v), "Include a lowercase letter.")
  .refine((v) => /[A-Z]/.test(v), "Include an uppercase letter.")
  .refine((v) => /\d/.test(v), "Include a number.")
  .refine((v) => /[^A-Za-z0-9\s]/.test(v), "Include a symbol.");

export const signupSchema = z.object({
  user_id: userIdSchema,
  display_name: z.string().trim().max(80, "Name is too long.").optional(),
  password: passwordSchema,
});

export const forgotSchema = z.object({
  user_id: userIdSchema,
});

export const resetSchema = z.object({
  token: z.string().trim().min(10, "Reset token is missing or invalid."),
  new_password: passwordSchema,
});

type AuthContextValue = {
  user: AuthUser | null;
  loading: boolean;
  refreshUser: () => Promise<AuthUser | null>;
  login: (userId: string, password: string) => Promise<AuthUser>;
  signup: (userId: string, password: string, displayName?: string) => Promise<{ user: AuthUser }>;
  logout: () => Promise<void>;
  resendVerification: () => Promise<string>;
};

const AuthContext = createContext<AuthContextValue | null>(null);

async function authRequest<T>(path: string, init?: RequestInit): Promise<T> {
  if (isStaticBackendMissing()) {
    throw new Error(STATIC_HOST_MESSAGE);
  }
  const base = getApiBase();
  const headers = new Headers(init?.headers);
  headers.set("Content-Type", "application/json");
  const csrf = getCsrfToken();
  const method = (init?.method ?? "GET").toUpperCase();
  if (csrf && ["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
    headers.set("X-CSRF-Token", csrf);
  }

  let response: Response;
  try {
    response = await fetch(`${base}${path}`, {
      ...init,
      headers,
      credentials: "include",
      cache: "no-store",
    });
  } catch (caught) {
    if (base && caught instanceof TypeError && !isStaticPagesHost()) {
      response = await fetch(path, {
        ...init,
        headers,
        credentials: "include",
        cache: "no-store",
      });
    } else {
      throw new Error("Could not reach the JARVIS server. Please check your connection.");
    }
  }

  const data: unknown = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 405 && isStaticPagesHost()) {
      throw new Error(STATIC_HOST_MESSAGE);
    }
    const detail = data && typeof data === "object" && "detail" in data ? data.detail : undefined;
    throw new Error(typeof detail === "string" ? detail : `Request failed (${response.status})`);
  }
  return data as T;
}

export async function forgotPasswordRequest(userId: string): Promise<string> {
  const res = await authRequest<{ message?: string }>("/auth/forgot-password", {
    method: "POST",
    body: JSON.stringify({ user_id: userId }),
  });
  return res.message ?? "If an account exists for that ID, a password reset link has been prepared.";
}

export async function resetPasswordRequest(token: string, newPassword: string): Promise<void> {
  await authRequest("/auth/reset-password", {
    method: "POST",
    body: JSON.stringify({ token, new_password: newPassword }),
  });
}

export async function verifyEmailRequest(token: string): Promise<void> {
  await authRequest("/auth/verify-email", {
    method: "POST",
    body: JSON.stringify({ token }),
  });
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [loading, setLoading] = useState(true);

  const refreshUser = useCallback(async () => {
    if (isStaticBackendMissing()) {
      clearCsrfToken();
      setUser(null);
      setLoading(false);
      return null;
    }
    try {
      const data = await authRequest<{ user: AuthUser; csrf_token?: string }>("/auth/me");
      if (data.csrf_token) setCsrfToken(data.csrf_token);
      setUser(data.user);
      return data.user;
    } catch {
      clearCsrfToken();
      setUser(null);
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    const onUnauthorized = () => {
      clearCsrfToken();
      setUser(null);
    };
    window.addEventListener("jarvis:unauthorized", onUnauthorized);
    if (isStaticBackendMissing()) {
      Promise.resolve().then(() => {
        if (!active) return;
        clearCsrfToken();
        setUser(null);
        setLoading(false);
      });
      return () => {
        active = false;
        window.removeEventListener("jarvis:unauthorized", onUnauthorized);
      };
    }
    authRequest<{ user: AuthUser; csrf_token?: string }>("/auth/me")
      .then((data) => {
        if (!active) return;
        if (data.csrf_token) setCsrfToken(data.csrf_token);
        setUser(data.user);
      })
      .catch(() => {
        if (!active) return;
        clearCsrfToken();
        setUser(null);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
      window.removeEventListener("jarvis:unauthorized", onUnauthorized);
    };
  }, []);

  const login = useCallback(async (userId: string, password: string) => {
    const data = await authRequest<{ user: AuthUser; csrf_token?: string }>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ user_id: userId, password }),
    });
    if (data.csrf_token) setCsrfToken(data.csrf_token);
    setUser(data.user);
    return data.user;
  }, []);

  const signup = useCallback(async (userId: string, password: string, displayName?: string) => {
    const data = await authRequest<{ user: AuthUser; csrf_token?: string }>("/auth/signup", {
      method: "POST",
      body: JSON.stringify({ user_id: userId, password, display_name: displayName?.trim() || undefined }),
    });
    if (data.csrf_token) setCsrfToken(data.csrf_token);
    setUser(data.user);
    return { user: data.user };
  }, []);

  const logout = useCallback(async () => {
    try {
      await authRequest("/auth/logout", { method: "POST" });
    } catch {
      // Clear local auth state even if the network call fails.
    } finally {
      clearCsrfToken();
      setUser(null);
    }
  }, []);

  const resendVerification = useCallback(async () => {
    const res = await authRequest<{ status: string }>("/auth/resend-verification", { method: "POST" });
    return res.status;
  }, []);

  const value = useMemo(
    () => ({ user, loading, refreshUser, login, signup, logout, resendVerification }),
    [user, loading, refreshUser, login, signup, logout, resendVerification]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider.");
  return ctx;
}
