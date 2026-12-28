"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { z } from "zod";
import {
  clearCsrfToken,
  getApiBase,
  getCsrfToken,
  isStandaloneMode,
  isStaticBackendMissing,
  isStaticPagesHost,
  setCsrfToken,
} from "./jarvis-chat";
import {
  getStandaloneUser,
  signInStandalone,
  signOutStandalone,
} from "./standalone-store";

export const STATIC_HOST_MESSAGE =
  "GitHub Pages only hosts the UI, not the JARVIS backend. Open http://localhost:3000 on your Mac, open your ./start-tunnel.sh HTTPS link directly, or connect an HTTPS backend URL below.";

class ServerUnreachableError extends Error {
  constructor(message = "Could not reach the JARVIS server. Please check your connection.") {
    super(message);
    this.name = "ServerUnreachableError";
  }
}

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
  standalone: boolean;
  serverUnreachable: boolean;
  refreshUser: () => Promise<AuthUser | null>;
  enterStandalone: (userId: string) => AuthUser;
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
      try {
        response = await fetch(path, {
          ...init,
          headers,
          credentials: "include",
          cache: "no-store",
        });
      } catch {
        throw new ServerUnreachableError();
      }
    } else {
      throw new ServerUnreachableError();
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
  const [standalone, setStandalone] = useState(false);
  const [serverUnreachable, setServerUnreachable] = useState(false);

  const refreshUser = useCallback(async () => {
    if (isStandaloneMode()) {
      clearCsrfToken();
      const localUser = getStandaloneUser();
      setStandalone(true);
      setUser(localUser);
      setServerUnreachable(false);
      setLoading(false);
      return localUser;
    }
    setStandalone(false);
    try {
      const data = await authRequest<{ user: AuthUser; csrf_token?: string }>("/auth/me");
      if (data.csrf_token) setCsrfToken(data.csrf_token);
      setServerUnreachable(false);
      setUser(data.user);
      return data.user;
    } catch (caught) {
      if (caught instanceof ServerUnreachableError) {
        setServerUnreachable(true);
      } else {
        setServerUnreachable(false);
      }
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
      if (isStandaloneMode()) return;
      clearCsrfToken();
      setUser(null);
    };
    window.addEventListener("jarvis:unauthorized", onUnauthorized);
    if (isStandaloneMode()) {
      Promise.resolve().then(() => {
        if (!active) return;
        clearCsrfToken();
        setStandalone(true);
        setUser(getStandaloneUser());
        setServerUnreachable(false);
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
        setStandalone(false);
        setServerUnreachable(false);
        setUser(data.user);
      })
      .catch((caught: unknown) => {
        if (!active) return;
        setStandalone(false);
        setServerUnreachable(caught instanceof ServerUnreachableError);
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

  const enterStandalone = useCallback((userId: string) => {
    const localUser = signInStandalone(userId);
    setStandalone(true);
    setServerUnreachable(false);
    setUser(localUser);
    return localUser;
  }, []);

  const login = useCallback(async (userId: string, password: string) => {
    try {
      const data = await authRequest<{ user: AuthUser; csrf_token?: string }>("/auth/login", {
        method: "POST",
        body: JSON.stringify({ user_id: userId, password }),
      });
      if (data.csrf_token) setCsrfToken(data.csrf_token);
      setServerUnreachable(false);
      setUser(data.user);
      return data.user;
    } catch (caught) {
      setServerUnreachable(caught instanceof ServerUnreachableError);
      throw caught;
    }
  }, []);

  const signup = useCallback(async (userId: string, password: string, displayName?: string) => {
    try {
      const data = await authRequest<{ user: AuthUser; csrf_token?: string }>("/auth/signup", {
        method: "POST",
        body: JSON.stringify({ user_id: userId, password, display_name: displayName?.trim() || undefined }),
      });
      if (data.csrf_token) setCsrfToken(data.csrf_token);
      setServerUnreachable(false);
      setUser(data.user);
      return { user: data.user };
    } catch (caught) {
      setServerUnreachable(caught instanceof ServerUnreachableError);
      throw caught;
    }
  }, []);

  const logout = useCallback(async () => {
    if (isStandaloneMode()) {
      signOutStandalone();
      clearCsrfToken();
      setUser(null);
      return;
    }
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
    () => ({
      user,
      loading,
      standalone,
      serverUnreachable,
      refreshUser,
      enterStandalone,
      login,
      signup,
      logout,
      resendVerification,
    }),
    [user, loading, standalone, serverUnreachable, refreshUser, enterStandalone, login, signup, logout, resendVerification]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider.");
  return ctx;
}
