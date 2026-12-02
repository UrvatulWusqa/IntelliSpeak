# IntelliSpeak

An AI-powered presentation coach. IntelliSpeak gives speakers real-time and post-session feedback on
speech, body language, facial engagement and content, and tracks their progress over time.

Final-year BS Computer Science project, COMSATS University Islamabad.

## Tech stack

| Layer      | Technology                                   |
| ---------- | -------------------------------------------- |
| Frontend   | React 18 + Vite, React Router, lucide-react icons, Inter (self-hosted) |
| Backend    | FastAPI 0.115 on Python 3.12                 |
| Auth + DB  | Supabase (PostgreSQL, Auth, Row-Level Security, Realtime) |
| Bot protection | Cloudflare Turnstile (through Supabase CAPTCHA) |
| Generative AI | Google Gemini 2.5 Flash                   |
| Media storage | Cloudinary                                |

## Repository layout

```
frontend/              React + Vite web app
  src/context/         Auth state (Supabase session + profile)
  src/pages/           Sign-in/up, password reset, Dashboard (M2), Profile/Settings (M14)
  src/components/      App layout, sidebar, header, cooldown, notifications, CAPTCHA
  src/lib/             API client, Supabase client, dashboard maths, password rules (+ tests)
backend/               FastAPI service
  app/core/auth.py     Supabase JWT verification middleware
  app/api/routes.py    /api/health (public) and /api/me (authenticated)
  app/api/auth_routes.py  POST /api/auth/login with account lockout (public)
  app/services/        Server-side Supabase calls
  tests/               pytest suite
supabase/migrations/   SQL schema, applied in filename order
.env.example           Every environment variable the project uses
```

## Module 1 at a glance

Module 1 (User Registration, Profile and Personalization) covers mockups M1, M2 and M14.

- **Sign-in and registration:** email and password or Google, show/hide password, Remember me
  (30 days, otherwise the session ends with the tab), password reset by single-use link, strong
  passwords, duplicate-email check, and CAPTCHA when configured.
- **Account lockout (FR1.7):** password sign-in goes through `POST /api/auth/login`. After 5
  consecutive failures the email is locked for 15 minutes and the owner gets an in-app notification.
  Unknown and real emails are treated the same, so the response never reveals whether an account exists.
- **Dashboard:** real totals, average score and practice time with period comparison, skill breakdown,
  live analysis progress, coaching insight, report-ready notice and recent sessions. Empty states
  show until later modules create sessions.
- **Notifications:** bell with unread count, live updates, marked read when opened.
- **Cooldown:** a fixed 12 hours after each practice session, counted on the server clock. It locks
  Start Recording but not navigation.
- **Profile and settings:** personal details, skill level, feedback categories, coaching preferences
  and real-time alert toggles. Practice reminders appear when a user returns after 3 or more days.

## Prerequisites

- Node.js 18 or newer
- Python 3.12
- A free [Supabase](https://supabase.com) project
- A Gmail account (or other SMTP provider) for sign-up and password emails
- A Google Cloud project for "Continue with Google"
- (Optional) a free Cloudflare account for Turnstile CAPTCHA

## Setup

### 1. Environment variables

```bash
cp .env.example .env
```

Fill in `.env` from your Supabase dashboard (**Project Settings → API**). The frontend and backend both
read this one file. Never commit `.env`; it is git-ignored.

- `SUPABASE_URL`, `VITE_SUPABASE_URL`: your project URL.
- `SUPABASE_ANON_KEY`, `VITE_SUPABASE_ANON_KEY`: the publishable (anon) key.
- `SUPABASE_SERVICE_ROLE_KEY`: the secret (service role) key. Server only: it bypasses RLS, so never
  put it in a `VITE_` variable.
- `SUPABASE_JWT_SECRET`: only for projects still on the legacy HS256 JWT secret. Newer projects use
  asymmetric keys, which the backend verifies through JWKS automatically.
- `VITE_TURNSTILE_SITE_KEY`: optional; see step 3.

### 2. Database

Apply every file in `supabase/migrations/` **in filename order**:

- **Dashboard:** open **SQL Editor**, paste each file's contents and run it.
- **Supabase CLI:** `supabase link --project-ref <your-ref>` then `supabase db push`.

This creates the tables, turns on RLS, adds the lockout functions (callable only by the service role),
creates the notifications table and enables Realtime for notifications and sessions.

> Email sign-in returns "temporarily unavailable" until the second migration is applied. This is
> deliberate: the backend fails closed instead of skipping the lockout.

### 3. Supabase Auth settings

**Authentication → URL Configuration**
- Site URL: `http://localhost:5173`
- Redirect URLs: `http://localhost:5173/**`

**Authentication → Providers → Email**
- Keep **Confirm email** on.
- Minimum password length: `8`. Password requirements: *Lowercase, uppercase letters and digits*.

**Authentication → Emails → SMTP Settings** (the built-in mailer only sends a few emails per hour)
- Turn on custom SMTP. For Gmail: host `smtp.gmail.com`, port `465`, username your Gmail address,
  password a [Google app password](https://myaccount.google.com/apppasswords) (needs 2-Step Verification).

**Authentication → Providers → Google**
1. In [Google Cloud Console](https://console.cloud.google.com/apis/credentials), configure the OAuth
   consent screen, then create an **OAuth client ID** of type *Web application*.
2. Authorized redirect URI: `https://<your-project-ref>.supabase.co/auth/v1/callback`.
3. Paste the client ID and secret into Supabase and enable the provider.

**Authentication → Attack Protection** (optional but recommended)
1. Create a Turnstile widget in the [Cloudflare dashboard](https://dash.cloudflare.com/?to=/:account/turnstile)
   for `localhost` (and your deployed domain later).
2. In Supabase, enable CAPTCHA protection, choose Turnstile and paste the **secret** key.
3. Put the **site** key in `VITE_TURNSTILE_SITE_KEY` and restart `npm run dev`.

**Rate limits:** password sign-ins reach Supabase from the backend's IP address, so all users share
Supabase's per-IP sign-in limit. Keep the default sign-in limit (or raise it); the backend's own
per-email lockout is the main defence.

### 4. Backend

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload --port 8000
```

Check it: <http://localhost:8000/api/health>. Interactive docs are at <http://localhost:8000/docs>.
The backend must be running for email sign-in to work.

Run the tests:

```bash
pytest
```

### 5. Frontend

```bash
cd frontend
npm install
npm run dev
```

Open <http://localhost:5173>, create an account, and confirm it from the email you receive.

Run the tests with `npm test`.

## How authentication works

1. **Email and password:** the React app posts the credentials (and a CAPTCHA token, if enabled) to
   `POST /api/auth/login`. The backend checks the lockout, signs in with Supabase, and returns the
   session tokens, which the app passes to supabase-js with `setSession`.
2. **Google, sign-up and password reset** go straight from the browser to Supabase Auth.
3. The frontend reads and writes the user's own rows directly through Supabase; RLS limits every
   query to that user.
4. For backend calls, `frontend/src/lib/api.js` sends the token as `Authorization: Bearer <token>`.
   `SupabaseAuthMiddleware` verifies the signature, expiry, audience and issuer for every `/api` route
   except `/api/health` and `/api/auth/login`.

## Database overview

| Table              | Purpose                                                     | User access via RLS        |
| ------------------ | ----------------------------------------------------------- | -------------------------- |
| `profiles`         | Personal info, skill level, goals, coaching and alert preferences, cooldown end | Read and edit own row (preference columns only) |
| `sessions`         | Practice sessions, recordings and uploads, analysis progress | Read, create, rename, delete own |
| `analysis_results` | Per-module scores and metrics for a session                 | Read own                   |
| `feedback`         | Feedback items and recommendations for a session            | Read own                   |
| `notifications`    | In-app notifications                                        | Read own, mark as read     |
| `login_attempts`   | Failed sign-in counter and lock per email                   | None (backend only)        |

Status, scores, progress, `cooldown_until`, notifications and analysis output are written by the
backend with the service-role key, so users cannot change them from the browser (for example, they
cannot skip a cooldown).

## Roadmap

- [x] Phase 0: monorepo, environment template, README
- [x] Module 1: registration, sign-in with lockout, profile and personalization, dashboard
- [ ] Module 2: AI script, outline and slide generation (Gemini)
- [ ] Module 3: live practice and real-time assistance
- [ ] Module 4: speech intelligence and vocal performance analysis
- [ ] Modules 5 to 9: body language, facial engagement, content analysis, evaluation and feedback
- [ ] Module 10: video upload, history and analytics
