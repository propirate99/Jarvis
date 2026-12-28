"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AuthShell } from "../components/AuthShell";
import { Icon } from "../components/Icon";
import { signupSchema, useAuth } from "../lib/auth";

export default function SignupPage() {
  const router = useRouter();
  const { user, loading, standalone, signup } = useAuth();
  const [userId, setUserId] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!loading && user) {
      router.replace("/");
    } else if (!loading && standalone) {
      router.replace("/login");
    }
  }, [loading, user, standalone, router]);

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    const parsed = signupSchema.safeParse({
      user_id: userId,
      password,
      display_name: displayName || undefined,
    });
    if (!parsed.success) {
      setError(parsed.error.issues[0]?.message ?? "Check your details and try again.");
      return;
    }

    setSubmitting(true);
    try {
      await signup(parsed.data.user_id, parsed.data.password, parsed.data.display_name);
      router.replace("/");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Account creation failed.");
    } finally {
      setSubmitting(false);
    }
  }

  if (loading || user || standalone) {
    return (
      <AuthShell title="Create account." subtitle={standalone ? "No signup needed in standalone mode…" : "Checking your session…"}>
        <div className="auth-status" role="status">{standalone ? "Redirecting to User ID sign in…" : "Loading workspace…"}</div>
      </AuthShell>
    );
  }

  const rules = [
    { label: "10+ characters", met: password.length >= 10 },
    { label: "Upper & lowercase", met: /[a-z]/.test(password) && /[A-Z]/.test(password) },
    { label: "Number & symbol", met: /\d/.test(password) && /[^A-Za-z0-9\s]/.test(password) },
  ];

  return (
    <AuthShell
      title="Make room for your day."
      subtitle="Pick a unique ID and password to create your private workspace."
      footer={
        <span>
          Already have an account? <Link href="/login" className="auth-link strong">Sign in</Link>
        </span>
      }
    >
      <form className="auth-form" onSubmit={(e) => void handleSubmit(e)} noValidate>
        {error && <div className="auth-error" role="alert">{error}</div>}

        <div className="auth-field">
          <label htmlFor="signup-id">User ID</label>
          <input
            id="signup-id"
            name="user_id"
            type="text"
            autoComplete="username"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            placeholder="e.g. punith or alice_01"
            maxLength={64}
            value={userId}
            onChange={(e) => setUserId(e.target.value)}
            required
            disabled={submitting}
          />
        </div>

        <div className="auth-field">
          <label htmlFor="signup-name">Display name (optional)</label>
          <input
            id="signup-name"
            name="display_name"
            type="text"
            autoComplete="name"
            placeholder="How JARVIS should greet you"
            maxLength={80}
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            disabled={submitting}
          />
        </div>

        <div className="auth-field">
          <label htmlFor="signup-password">Password</label>
          <div className="auth-password-wrap">
            <input
              id="signup-password"
              name="password"
              type={showPassword ? "text" : "password"}
              autoComplete="new-password"
              placeholder="Create a strong password"
              aria-describedby="password-rules"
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
          <ul id="password-rules" className="auth-rules" aria-live="polite">
            {rules.map((rule) => (
              <li key={rule.label} className={rule.met ? "met" : ""}>
                <span aria-hidden="true">{rule.met ? "✓" : "○"}</span> {rule.label}
              </li>
            ))}
          </ul>
        </div>

        <button type="submit" className="primary auth-submit" disabled={submitting}>
          {submitting ? "Creating account…" : <>Create account <Icon name="arrow" size={16} /></>}
        </button>
      </form>
    </AuthShell>
  );
}
