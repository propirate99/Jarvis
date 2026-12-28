"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AuthShell } from "../components/AuthShell";
import { Icon } from "../components/Icon";
import { loginSchema, useAuth, userIdSchema } from "../lib/auth";

export default function LoginPage() {
  const router = useRouter();
  const { user, loading, standalone, login, enterStandalone } = useAuth();
  const [userId, setUserId] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!loading && user) {
      router.replace("/");
    }
  }, [loading, user, router]);

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");

    if (standalone) {
      const parsedId = userIdSchema.safeParse(userId);
      if (!parsedId.success) {
        setError(parsedId.error.issues[0]?.message ?? "Enter a valid User ID.");
        return;
      }
      setSubmitting(true);
      try {
        enterStandalone(parsedId.data);
        router.replace("/");
      } catch (caught) {
        setError(caught instanceof Error ? caught.message : "Could not open workspace.");
      } finally {
        setSubmitting(false);
      }
      return;
    }

    const parsed = loginSchema.safeParse({ user_id: userId, password });
    if (!parsed.success) {
      setError(parsed.error.issues[0]?.message ?? "Check your ID and password.");
      return;
    }

    setSubmitting(true);
    try {
      await login(parsed.data.user_id, parsed.data.password);
      router.replace("/");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Sign in failed.");
    } finally {
      setSubmitting(false);
    }
  }

  if (loading || user) {
    return (
      <AuthShell title="Welcome back." subtitle="Checking your session…">
        <div className="auth-status" role="status">Loading workspace…</div>
      </AuthShell>
    );
  }

  return (
    <AuthShell
      title="Welcome back."
      subtitle={
        standalone
          ? "Enter your User ID to open your private browser workspace."
          : "Sign in with your ID and password."
      }
      footer={
        standalone ? (
          <span>Saved on this device by User ID · No password required here.</span>
        ) : (
          <>
            <Link href="/forgot-password" className="auth-link">Forgot password?</Link>
            <span className="auth-sep" aria-hidden="true">·</span>
            <span>
              New here? <Link href="/signup" className="auth-link strong">Create an account</Link>
            </span>
          </>
        )
      }
    >
      <form className="auth-form" onSubmit={(e) => void handleSubmit(e)} noValidate>
        {error && <div className="auth-error" role="alert">{error}</div>}

        <div className="auth-field">
          <label htmlFor="login-id">User ID</label>
          <input
            id="login-id"
            name="user_id"
            type="text"
            autoComplete="username"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            placeholder="Enter your ID"
            value={userId}
            onChange={(e) => setUserId(e.target.value)}
            required
            disabled={submitting}
          />
        </div>

        {!standalone && (
          <div className="auth-field">
            <label htmlFor="login-password">Password</label>
            <div className="auth-password-wrap">
              <input
                id="login-password"
                name="password"
                type={showPassword ? "text" : "password"}
                autoComplete="current-password"
                placeholder="Enter your password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                disabled={submitting}
              />
              <button
                type="button"
                className="auth-toggle"
                onClick={() => setShowPassword((prev) => !prev)}
                aria-label={showPassword ? "Hide password" : "Show password"}
                aria-pressed={showPassword}
              >
                {showPassword ? "Hide" : "Show"}
              </button>
            </div>
          </div>
        )}

        <button type="submit" className="primary auth-submit" disabled={submitting}>
          {submitting ? (
            "Opening…"
          ) : standalone ? (
            <>Enter workspace <Icon name="arrow" size={16} /></>
          ) : (
            <>Sign in <Icon name="arrow" size={16} /></>
          )}
        </button>
      </form>
    </AuthShell>
  );
}
