"use client";

import { Suspense, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { AuthShell } from "../components/AuthShell";
import { resetPasswordRequest, resetSchema } from "../lib/auth";

function ResetPasswordInner() {
  const params = useSearchParams();
  const token = params.get("token") ?? "";
  const [newPassword, setNewPassword] = useState("");
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    const parsed = resetSchema.safeParse({ token, new_password: newPassword });
    if (!parsed.success) {
      setError(parsed.error.issues[0]?.message ?? "Check your reset link and password.");
      return;
    }

    setSubmitting(true);
    try {
      await resetPasswordRequest(parsed.data.token, parsed.data.new_password);
      setDone(true);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not reset password.");
    } finally {
      setSubmitting(false);
    }
  }

  if (done) {
    return (
      <AuthShell
        title="Password updated."
        subtitle="All previous sessions were signed out for your safety."
        footer={<Link href="/login" className="auth-link strong">Sign in with your new password</Link>}
      >
        <div className="auth-success" role="status">Your password has been reset successfully.</div>
      </AuthShell>
    );
  }

  return (
    <AuthShell
      title="Choose a new password."
      subtitle="Use at least 10 characters with upper/lowercase letters, a number, and a symbol."
      footer={<Link href="/login" className="auth-link strong">Back to sign in</Link>}
    >
      <form className="auth-form" onSubmit={(e) => void handleSubmit(e)} noValidate>
        {error && <div className="auth-error" role="alert">{error}</div>}
        <div className="auth-field">
          <label htmlFor="reset-password">New password</label>
          <input
            id="reset-password"
            name="new_password"
            type="password"
            autoComplete="new-password"
            placeholder="Enter new strong password"
            value={newPassword}
            onChange={(e) => setNewPassword(e.target.value)}
            required
            disabled={submitting}
          />
        </div>
        <button type="submit" className="primary auth-submit" disabled={submitting}>
          {submitting ? "Updating…" : "Update password"}
        </button>
      </form>
    </AuthShell>
  );
}

export default function ResetPasswordPage() {
  return (
    <Suspense fallback={<AuthShell title="Reset password." subtitle="Loading…"><div className="auth-status">Preparing form…</div></AuthShell>}>
      <ResetPasswordInner />
    </Suspense>
  );
}
