# How to run IntelliSpeak

This guide gets IntelliSpeak running on your own computer. Commands are written for Windows
(PowerShell), with macOS and Linux versions next to them where they differ.

The app has two parts. Both must be running at the same time, each in its own terminal:

| Part | Folder | Address |
| --- | --- | --- |
| Backend (FastAPI, Python) | `backend/` | <http://localhost:8000> |
| Frontend (React, Vite) | `frontend/` | <http://localhost:5173>, the page you open |

Both parts read **one** settings file, `.env`, in the repository's root folder.

---

## 1. Install the tools (once)

- **Node.js 18 or newer:** <https://nodejs.org>. Check with `node --version`.
- **Python 3.12:** <https://www.python.org/downloads/>. On Windows, tick "Add python.exe to PATH"
  during installation. Check with `py -3.12 --version` (macOS/Linux: `python3.12 --version`).
- **Git**, to get the code.
- *Optional:* **LibreOffice 7.6 or later**, installed in its default folder. Without it, PowerPoint
  import still works for `.pptx` files, but slides show as text instead of pictures, and old `.ppt`
  files are refused.
- *Optional, only for the database tests:* **PostgreSQL 15 or later**. The tests start their own
  temporary copy; no service or password is needed.

## 2. Get the code

```powershell
git clone <repository-url>
cd IntelliSpeak
```

## 3. Create the `.env` file (once)

```powershell
Copy-Item .env.example .env        # macOS/Linux: cp .env.example .env
```

Open `.env` and fill in the values.

**Using the team's Supabase project.** Ask the project owner for these values and paste them in:

| Variable | What it is |
| --- | --- |
| `SUPABASE_URL` and `VITE_SUPABASE_URL` | The Supabase project URL (the same value twice) |
| `SUPABASE_ANON_KEY` and `VITE_SUPABASE_ANON_KEY` | The public (anon) key (the same value twice) |
| `SUPABASE_SERVICE_ROLE_KEY` | The secret server key |
| `GEMINI_API_KEY` | The Google Gemini key, for AI scripts and chat |

Leave everything else as it is in `.env.example`.

**Setting up your own Supabase project instead.** Follow **Setup**, steps 1 to 3, in
[README.md](README.md). It covers creating the database from `supabase/migrations/` and the sign-in
settings.

> **Keep `.env` private.** It is ignored by git: never commit it, paste it in chat, or share
> screenshots of it. The service role key and the Gemini key must never go into a variable that
> starts with `VITE_`, because those are sent to the browser.

**No Gemini key, or the daily limit is used up?** Set `GEMINI_FAKE=1` in `.env`. The app then
plays back recorded AI replies instead of calling Gemini, so every screen still works for a demo.
Set it back to `0` for real AI output.

## 4. Install the dependencies (once, and after pulling new changes)

**Backend:**

```powershell
cd backend
py -3.12 -m venv .venv             # macOS/Linux: python3.12 -m venv .venv
.venv\Scripts\activate             # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
cd ..
```

If PowerShell refuses to run `activate` ("running scripts is disabled"), run this once, then
try again:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

**Frontend:**

```powershell
cd frontend
npm install
cd ..
```

## 5. Start the app (every time)

Open **two terminals** in the `IntelliSpeak` folder.

**Terminal 1: backend**

```powershell
cd backend
.venv\Scripts\activate             # macOS/Linux: source .venv/bin/activate
uvicorn app.main:app --reload --port 8000
```

Wait for `Application startup complete`. To check it, open <http://localhost:8000/api/health>: it
should show `"status": "ok"`. The API documentation is at <http://localhost:8000/docs>.

**Terminal 2: frontend**

```powershell
cd frontend
npm run dev
```

Open <http://localhost:5173>. Create an account and confirm it from the email you receive, or
sign in with Google.

**To stop**, press `Ctrl+C` in each terminal.

## 6. Run the tests (optional)

| What | Where | Command |
| --- | --- | --- |
| Backend tests | `backend/`, with the virtual environment active | `pytest` |
| Frontend tests | `frontend/` | `npm test` |
| Production build | `frontend/` | `npm run build` |

The backend's database tests need PostgreSQL. If it isn't installed they are skipped; if it's
installed somewhere unusual, point to its `bin` folder first:

```powershell
$env:PG_BIN = "C:\Program Files\PostgreSQL\18\bin"
pytest
```

The browser checks (`npm run check:flow`, `check:layout`, `check:live` and others) use Microsoft
Edge. [README.md](README.md), section **5. Frontend**, explains how to run them.

## 7. When something goes wrong

| What you see | Likely cause and fix |
| --- | --- |
| "Could not reach the IntelliSpeak server" | The backend isn't running, or isn't on port 8000. Start it (step 5) and check `/api/health`. |
| Email sign-in says "Sign-in is temporarily unavailable" | The backend is running but can't use the database: check the Supabase values in `.env`, and that every migration is applied. |
| The page loads but nothing works, or the browser console shows CORS errors | `VITE_API_BASE_URL` must be `http://localhost:8000`, and `CORS_ORIGINS` must include `http://localhost:5173`. Restart both parts after changing `.env`. |
| A `.env` change has no effect | Both parts read `.env` only at startup. Stop them with `Ctrl+C` and start them again. |
| "Port 8000 (or 5173) is already in use" | An earlier copy is still running. Close its terminal, or stop it with `Get-NetTCPConnection -LocalPort 8000 -State Listen \| % { Stop-Process -Id $_.OwningProcess }` (macOS/Linux: `lsof -ti :8000 \| xargs kill`). |
| `uvicorn` or `pytest` is "not recognized" | The virtual environment isn't active. Run `.venv\Scripts\activate` in `backend/` first. |
| Creating an outline or script fails with a 503, or the Exercises page can't reach the database | A database migration is missing. Apply every file in `supabase/migrations/` in filename order (README, **Setup → 2. Database**). |
| "You've used today's AI generations" (or "refine messages") | Each user gets 5 generations and 15 chat messages a day, reset at midnight US Pacific time. Wait for the reset, or set `GEMINI_FAKE=1` for a demo. |
| "AI is busy today" or "The AI didn't respond" | The project's daily Gemini limit is used up, or `GEMINI_API_KEY` is missing or wrong. Use `GEMINI_FAKE=1` meanwhile. |
| No confirmation email arrives | Check spam. The project needs custom SMTP set up in Supabase (README, **Setup → 3**), because Supabase's built-in mailer sends only a few emails an hour. |
| Imported slides show as text, not pictures | LibreOffice isn't installed, or isn't in its default folder. Install it, or set `SOFFICE_PATH` in `.env`, then restart the backend. `/api/health` shows whether it was found. |
