# Hosting JARVIS Backend on Render (No Cloudflare Needed)

GitHub Pages (`https://propirate99.github.io/Jarvis/`) serves the static web app only.

- **Without a hosted backend:** GitHub Pages runs in **standalone browser mode** (User ID only, no password required, saved privately on each device per User ID, strict per-section topic gating, deterministic budget calculations).
- **With a hosted backend (Render / Railway):** Users get **password-protected accounts** (Argon2id + HttpOnly cookies + CSRF + per-user SQLite isolation) synced across devices.

## Deploy `backend/` to Render

1. Sign in to [Render](https://render.com) and choose **New → Blueprint**.
2. Select `https://github.com/propirate99/Jarvis` (`main`). Render reads [`render.yaml`](../render.yaml) and builds [`backend/Dockerfile`](../backend/Dockerfile).
3. In Render's environment variables, set **`JARVIS_ENCRYPTION_KEY`** to your production 32-byte Fernet key (same key stored in your password manager — **never commit it**).
4. Once live, copy your Render HTTPS URL (for example `https://jarvis-backend.onrender.com`).
5. On GitHub, go to **Settings → Secrets and variables → Actions → Variables** and add:
   - Name: `NEXT_PUBLIC_API_URL`
   - Value: `https://jarvis-backend.onrender.com` (no trailing slash)
6. Re-run the **Deploy Next.js to GitHub Pages** workflow (or push to `main`). GitHub Pages will automatically connect to Render.

## Important Honest Limitations
- **Data persistence:** Render's free tier has an ephemeral filesystem (data resets on redeploy). Attach a paid persistent disk at `/var/data` (or migrate to Postgres) for durable storage.
- **AI responses (Ollama):** Free cloud web tiers do not include a GPU or local Ollama. Set `OLLAMA_CHAT_URL` to a reachable Ollama-compatible `/api/chat` endpoint if you want LLM replies on the cloud deployment; otherwise local Mac (`./start-mobile.sh`) continues using your on-device Ollama.
- **Security:** Keep password authentication enabled on the Render backend (`backend/app/auth.py`). Only standalone GitHub Pages browser mode skips passwords.
