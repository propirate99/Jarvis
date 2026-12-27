# Phase 7 Report — Deploy via GitHub (PR & CI Ready — Awaiting Approval)

**Date:** 2026-12-27  
**Branch:** `agent/full-audit-2026-12-27` → PR against `main` (NOT merged yet; awaiting user approval per global rules and Phase 7 step 3)

## 1. CI/CD Workflows Configured

- **Added `.github/workflows/ci.yml`** (runs on `pull_request` to `main` and `push` to `main`/`agent/**`):
  - **Backend job (`ubuntu-latest`, Python 3.13 + `uv sync --frozen`):** syntax check, `test_auth_and_isolation.py`, `test_isolation.py`, `test_phase2_regressions.py`, `tests/security/owasp_scan.py`, and `pip-audit`.
  - **Frontend job (`ubuntu-latest`, Node 22 + `npm ci`):** `npm run lint`, `npx tsc --noEmit`, standard `npm run build`, `GITHUB_PAGES=true npm run build`, and `npm audit --audit-level=moderate`.
- **Cleaned `.github/workflows/deploy.yml`:** upgraded Node 20 → Node 22, added lint & type-check gate before Pages build, and removed the recursive `cp -r frontend/out/* frontend/out/Jarvis/` workaround now that `basePath` is prefixed cleanly across all assets (`app-logo.png`, manifest, icons, service worker).

## 2. Production DB Migration & Rollback Plan

### Safe Upgrade Procedure (for live `data/jarvis.db` or any deployed SQLite instance)
1. **Stop** the backend server so no writers hold WAL locks.
2. **Backup:** `cp -p data/jarvis.db data/backups/jarvis-pre-migrate-$(date +%Y%m%d-%H%M%S).db && chmod 600 data/backups/*.db`  
   (Already created for this host at `data/backups/jarvis-pre-phase5-2026-12-27.db`.)
3. **Set required production env vars:** `JARVIS_ENV=production`, `JARVIS_ENCRYPTION_KEY=<Fernet key>`, `JARVIS_WEB_ORIGIN=<frontend HTTPS origin>`, `JARVIS_APP_URL=<frontend HTTPS URL>`, `JARVIS_COOKIE_SECURE=true`, optional `SMTP_*`.
4. **Start** backend (or run `backend/.venv/bin/python -c "from app.main import init_db; print(init_db())"`). `001_multiuser_auth` migrates existing rows losslessly under `legacy-local-owner` (verified in `test_lossless_legacy_db_migration`: `14` messages, `7` threads, `1` recovery log preserved).
5. **Verify:** Check `GET /health` and row counts across all tables.

### Rollback Procedure
1. **Stop** the backend server.
2. **Restore backup:** `cp -p data/backups/jarvis-pre-phase5-2026-12-27.db data/jarvis.db && rm -f data/jarvis.db-wal data/jarvis.db-shm`.
3. **Revert deployment** to commit `740187b` (previous `main`) or revert the merge commit on GitHub.

## 3. Blockers / Actions Requiring User Approval

1. **Merge PR to `main`:** Held pending your explicit approval once CI checks finish green.
2. **Enable GitHub Pages in repo settings:** `GET /repos/propirate99/Jarvis/pages` currently returns `404 Not Found`. Enable **Settings → Pages → Source: GitHub Actions** so `deploy.yml` can publish the static frontend.
3. **Configure remote backend URL variable:** Set repository variable `NEXT_PUBLIC_API_URL` if deploying the hosted UI against a persistent HTTPS FastAPI backend (`GitHub Pages` serves static assets only; Ollama runs locally).
4. **Run live migration on `data/jarvis.db`:** Held pending your approval (backup ready).
5. **Delete dead file `frontend/app/fevicon.ico`:** Flagged in Phase 2, held pending approval.
