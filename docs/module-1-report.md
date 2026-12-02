# IntelliSpeak: Module 1 Implementation Report

**Module:** User Registration, Profile and Personalization (SRS Module 1: mockups M1, M2 and M14)
**Branch:** `module-1-completion`, not yet committed or pushed
**Date:** 2 December 2026

---

## 1. Summary

Module 1 is implemented and working end to end against the project's live Supabase database. It covers:

- **Sign-in and registration:** email and password, or Google; password reset; account lockout after repeated failed sign-ins; optional CAPTCHA.
- **Dashboard (M2):** built from the user's real session data, with live updates.
- **Notifications:** in-app notifications with a bell and unread count.
- **Cooldown:** a fixed 12-hour practice cooldown, timed by the server.
- **Profile and settings (M14):** personal details and coaching preferences.
- **Layout:** works on desktop, tablet and phone, and at 200% browser zoom.

| Check | Result |
| --- | --- |
| Backend tests (pytest) | 42 passed (10 before this work) |
| Frontend tests (vitest) | 22 passed (new) |
| Frontend production build | Succeeds |
| Database migration | Applied to the live Supabase project |
| Browser checks (desktop, laptop, tablet, phone, 200% zoom) | No sideways scrolling, cut-off text or page errors |

Size of the change: 28 files modified (about 2,000 lines added, 700 removed) and 17 new files (about 1,700 lines).

---

## 2. Starting point and agreed decisions

Phase 0 and a first version of Phase 1 already existed on `main`:

- A React + Vite frontend and a FastAPI backend.
- Supabase authentication.
- A first database schema with the tables `profiles`, `sessions`, `analysis_results` and `feedback`.
- Basic sign-in, profile and dashboard screens.

Before building anything, I put four questions to the project owner. The answers were:

| Question | Decision |
| --- | --- |
| How complete should the dashboard be? | Fully functional, using real data |
| How should sign-up email work? | Keep email confirmation and send it through our own email server (custom SMTP) |
| Google sign-in? | Enable it now |
| UI fidelity | Match the M1, M2 and M14 mockups |

Further instructions during the work:

- The post-session cooldown is **fixed at 12 hours** and is not a user setting.
- The backend uses **Python 3.12**.
- Deviating from the SRS is acceptable where it makes the implementation better.
- Account lockout follows the owner's proposal (section 4.1).

---

## 3. Architecture

```
Browser (React 18 + Vite)
  ├── Email/password sign-in ──► FastAPI  POST /api/auth/login ──► Supabase Auth
  │                                   └── checks/updates login_attempts (service role)
  ├── Google sign-in, sign-up, password reset ──► Supabase Auth directly
  ├── Profile, sessions, notifications ──► Supabase database (RLS: own rows only)
  └── Live updates ◄── Supabase Realtime (notifications, sessions)
```

**Main design choices:**

1. **Email sign-in goes through our backend.** Supabase has no built-in "lock after N failures" feature. Routing sign-in through FastAPI lets us count failures and refuse locked accounts before contacting Supabase.
2. **The backend fails closed.** If the lockout check cannot run (for example, the database is unreachable), sign-in is refused rather than allowed without the check.
3. **Sensitive values are written only by the server.** Cooldown end times, scores, analysis progress and notifications are written with the server-only service key. Users can't change them from the browser, so for example they can't skip a cooldown.
4. **Times come from the server clock.** The cooldown counts down from the database's clock, not the computer's, so changing the system time doesn't shorten it.

---

## 4. What was built

### 4.1 Account lockout (FR1.7)

This follows the owner's three-part proposal:

| Proposal | Implementation |
| --- | --- |
| 1. Route sign-in through the backend with a `login_attempts` table | Done. `POST /api/auth/login`; the table is accessible only by the backend |
| 2. CAPTCHA and stricter Supabase settings | CAPTCHA (Cloudflare Turnstile) support is built in and switches on when a site key is configured. Strong-password rules are enforced in the app and documented for Supabase. |
| 3. (Optional) Google-first or magic-link sign-in | Google sign-in is enabled alongside email. Magic link and one-time codes were not added. |

**How the lockout works:**

- **Counting:** each wrong password for an email adds one to a counter.
- **Locking:** on the 5th consecutive failure the email is locked for 15 minutes. Both numbers can be changed in configuration.
- **While locked:** sign-in is refused straight away, even with the correct password, and Supabase is not contacted. The reply includes how long remains and a link to reset the password.
- **Success** clears the counter. An expired lock starts a fresh count.
- **Notification:** the account owner receives a "security" notification in the app when their account is locked.
- **No account checking:** an unknown email gets exactly the same replies as a real one, so the endpoint can't be used to find out whether an account exists.
- **What doesn't count:** "email not confirmed", CAPTCHA failures and Supabase outages don't add to the counter.

**Note on Supabase rate limits:** every password sign-in now reaches Supabase from the backend's IP address. Supabase's per-IP sign-in limit is therefore shared by all users and should be **kept at its default or raised, not lowered**. The per-email lockout above is the main defence.

### 4.2 Registration, sign-in and password reset (M1)

- **Login and register screens:** match the M1 mockup, with the form on the left and the SRS illustration on the right.
- **Password visibility:** a show/hide toggle on every password field.
- **Strong passwords:** at least 8 characters, with a lowercase letter, an uppercase letter and a digit. A live checklist shows which rules are met.
- **Duplicate emails:** registering an email that already exists shows a clear "already registered" message.
- **Email confirmation:** required before first sign-in, with a "resend confirmation email" button.
- **Remember me:** off by default.
  - Ticked: the session lasts 30 days.
  - Unticked: the session ends when the browser tab closes.
- **Forgot and reset password:** a single-use reset link by email, with the same password rules.
- **Google sign-in:** returns to the app after authorisation. Errors from Google are shown on the login page.
- **CAPTCHA (optional):** a Cloudflare Turnstile widget on login, sign-up and reset, enabled by setting `VITE_TURNSTILE_SITE_KEY`.

### 4.3 Dashboard (M2)

All figures come from the user's own data in Supabase:

- **Quick actions:** Upload Recording, Record a Presentation (locked during cooldown) and AI Practice.
- **Your progress:** total sessions, average score and practice time for a chosen period (7, 30 or 90 days, or all time). Each is compared with the previous period of the same length. The chosen period is remembered.
- **Skill breakdown:** speech, body language, facial engagement and content scores from the latest completed analysis.
- **Active analysis:** sessions still being analysed, with a progress bar and the current step. It updates live.
- **Coaching insight:** highlights the skill that changed most between the latest two reports, or the overall score trend if skill scores aren't available.
- **Report ready notice:** shown for reports completed in the last 24 hours.
- **Recent sessions table:** title, type, date, status, score and an "Open report" link.
- **Empty states:** friendly messages until later modules start creating sessions.

### 4.4 Notifications

- **Bell:** in the top bar, with an unread count.
- **Live:** new notifications arrive straight away through Supabase Realtime and show a short pop-up message.
- **Read state:** opening the list marks the notifications as read. Clicking one opens its link, for example a report.
- **Kinds:** info, report ready, analysis failed, security and cooldown.

### 4.5 Practice cooldown

- **Length:** fixed at 12 hours after each practice session. The old per-user setting was removed.
- **Display:** a countdown pill in the top bar (for example "Cooldown · 04:32"), and a disabled Start Recording button reading "Available in HH:MM".
- **Scope:** only Start Recording is locked. The rest of the app stays usable.
- **When it ends:** the message "Cooldown completed. You can practise again." appears.

### 4.6 Profile and settings (M14)

- **Personal details:** full name, email, role or field, institution and skill level.
- **Email changes:** a new address is confirmed by an emailed link.
- **Preferences:** preferred feedback categories, concise coaching cues, practice reminders, and real-time alert switches for pace, filler words and pauses.
- **Unsaved changes:** a warning appears before leaving the page with unsaved edits.
- **Bug fixed:** switching browser tabs used to wipe unsaved edits.
- **Practice reminder:** shown once per visit when reminders are on, no cooldown is active and the user has not practised for 3 or more days.

### 4.7 App layout and navigation

- **Sidebar:** logo, Start Recording, navigation and a link to the user's account.
- **Small screens:** on screens up to 900px wide, including desktop browsers at high zoom, the sidebar collapses behind a **Menu** button.
- **Top bar:** page title (breadcrumb), cooldown pill, notification bell and account menu with sign-out.
- **Placeholder pages:** pages for later modules show the correct SRS module numbers.
- **Accessibility:**
  - A "Skip to content" link.
  - The browser tab title shows the current page.
  - Visible keyboard focus.
  - Screen-reader labels on icon-only controls.
  - Reduced motion is respected.

### 4.8 Visual design and responsive layout

- **Visual identity:** a single purple palette, the Inter font (bundled with the app), one outline icon set (lucide) and a new wave-mark logo and favicon.
- **Wider pages:** Dashboard and Profile were refined to use the full screen width.
  - The content area grew from a fixed 1240px, aligned left, to up to 1680px, centred.
  - The dashboard side column now scales between 330px and 440px.
- **Larger text:** on signed-in pages, body text went from 15px to 16px and secondary text from 13px to 14px. The smallest labels went from 12px to 13px.
- **Phone fixes:** the recent-sessions table scrolls inside its card instead of widening the page.
- **Tested sizes:** 1920px desktop, 1366px laptop, 820px tablet, 390px phone and 200% zoom.

---

## 5. Database changes

New migration: `supabase/migrations/20261202000000_module1_completion.sql`. It has been applied to the live project.

| Change | Purpose |
| --- | --- |
| Dropped `profiles.cooldown_minutes` | The cooldown is now fixed at 12 hours |
| Added `sessions.progress`, `progress_label` and `report_completed_at` | Dashboard analysis progress and the "report ready" notice |
| New table `login_attempts` | Failed sign-in counter and lock per email. All browser access is blocked; only the backend can use it. |
| Functions `login_lock_status`, `record_login_failure` and `reset_login_attempts` | Lockout logic. Each update happens in one database step, so simultaneous attempts can't be miscounted. Only the backend can call them. |
| New table `notifications` | In-app notifications. Users can read their own and mark them as read, nothing else. |
| Function `server_time()` | Lets the browser read the database clock for the cooldown |
| Realtime enabled on `notifications` and `sessions` | Live dashboard and bell updates. Users only receive their own rows. |

---

## 6. Backend changes (FastAPI)

- **New `POST /api/auth/login`** in `app/api/auth_routes.py`: validates input, checks the lockout, signs in with Supabase and returns the session. Errors come back in a consistent `{detail, code}` format, for example `account_locked` with a `Retry-After` header.
- **New `app/services/supabase_gateway.py`:** all server-side calls to Supabase.
  - Turns Supabase's error replies into a small set of clear outcomes.
  - Treats outages as "temporarily unavailable" rather than as a failed password.
- **Config:** new settings for the lockout limits (5 attempts, 15 minutes) and a switch for trusting proxy headers (`TRUST_PROXY_HEADERS`). The version is now 0.2.0.
- **Main app:**
  - The sign-in route is public.
  - Cross-origin settings let the browser read the `Retry-After` header.
  - Connections are closed cleanly on shutdown.
- **Python version:** 3.12.
- **Tests:** 32 new tests, 42 in total.
  - Sign-in: success and failure; email normalisation; identical replies for unknown emails; lock on the 5th failure; correct password refused while locked; reset after success; expiry; unconfirmed emails not counted; Supabase outage; invalid input.
  - Gateway: error classification, the requests sent and outage handling.

---

## 7. Frontend changes (React)

| Area | Files |
| --- | --- |
| Pages | `AuthPage`, `ForgotPasswordPage`, `ResetPasswordPage`, `DashboardPage`, `ProfilePage`, `ComingSoonPage`, `SetupNotice` |
| New components | `AuthLayout`, `PasswordInput`, `Turnstile`, `NotificationBell` |
| Updated components | `AppLayout` (sidebar, top bar, Menu button, reminder), `CooldownIndicator` (server-clock countdown), `Toast`, `FormField`, `Logo` |
| Auth state | `AuthContext`: backend sign-in, Remember me, duplicate-email detection, Google redirect, profile reload fix |
| Logic (with tests) | `lib/dashboard.js` (period summaries, skill breakdown, insights), `lib/password.js` (password rules), `lib/format.js`, `lib/serverClock.js` |
| Styling | `styles/global.css`, rewritten to match the mockups, scale with screen size, and support reduced motion |
| Tooling | Added `lucide-react`, `@fontsource-variable/inter` and `vitest`. New `npm test` script. |

---

## 8. Testing and verification

1. **Automated tests:** 42 backend and 22 frontend tests, all passing. The production build succeeds.
2. **Live lockout test:** against the real Supabase project, 4 wrong passwords returned "incorrect" and the 5th locked the email for 15 minutes.
3. **End-to-end browser tests:**
   - **Setup:** a temporary confirmed user was created and given sample sessions, scores and notifications. The user signed in through the real login form in Microsoft Edge (Playwright).
   - **Checked:** the dashboard, profile, notification bell, live updates (new notification and progress change), the cooldown lock and sign-out.
   - **Cleanup:** the user and test data were deleted afterwards.
4. **Layout tests:**
   - **Sizes:** both main pages were captured at five sizes, from 1920px desktop down to 390px phone and 200% zoom.
   - **Automatic checks:** sideways scrolling, cut-off text and page errors. None were found.
5. **Manual test:** the project owner signed in with Google successfully.

---

## 9. Problems found and fixed during the work

| Problem | Cause | Fix |
| --- | --- | --- |
| Lock message said "16 more minutes" for a 15-minute lock | This computer's clock is slightly behind the database's | The countdown is capped at the lock length |
| Blank page after Google sign-in | A "scroll to top" line returned a value React doesn't accept (newer Chrome returns one from `scrollTo`) | The code no longer returns that value. The whole frontend was checked for the same pattern. |
| At 200% zoom the whole first screen was navigation | The sidebar stacked on top of the page | Collapsible Menu button on screens up to 900px wide |
| Dashboard scrolled sideways on phones | The sessions table stretched the page, and a hidden screen-reader label sat outside the table's scroll area | The table scrolls inside its card, and the label stays inside it |
| Pages opened partway down after navigating | The previous page's scroll position was kept | Each new page starts at the top |
| Profile edits lost when switching browser tabs | The profile reloaded every time the tab regained focus | It reloads only when the signed-in user actually changes |
| Test tool couldn't load password helpers | A helper imported the Supabase client | Formatting helpers moved to their own file |
| Login illustration scrolled away on the long register form | The image was not fixed in place | The image now stays in place while the form scrolls |

---

## 10. Deviations from the SRS and mockups

- **Labels:** form fields have visible labels as well as the mockups' placeholder text, because placeholders disappear while typing.
- **Remember me unticked:** a new browser tab asks the user to sign in again. This is the trade-off for ending the session when the tab closes.
- **Lockout specifics:** the lockout is per email (5 failures, 15-minute lock), plus a security notification to the owner. The SRS asks for a lockout without these details.
- **Cooldown setting:** the cooldown is fixed at 12 hours rather than configurable, as instructed.
- **Phone account button:** shows only the user's initials. The full name is in its menu and read out by screen readers.

---

## 11. Supabase setup status

| Step | Status |
| --- | --- |
| Apply the Module 1 migration | Done |
| Google sign-in provider | Working (tested by the owner) |
| Redirect URLs include `http://localhost:5173/**` | Required for Google sign-in and email links (see README) |
| Password rules in Supabase (8+ characters, lowercase, uppercase and digits) | To confirm in Supabase (the app enforces them already) |
| Custom SMTP (Gmail app password) | To confirm in Supabase. Until it's set, Supabase sends only a few emails per hour. |
| Cloudflare Turnstile CAPTCHA | Optional, not yet configured |
| Sign-in rate limit | Keep at default or higher (see 4.1) |

Full instructions are in the README under **Setup → Supabase Auth settings**.

---

## 12. Known limitations and next steps

**Limitations**

- **Laptop wrapping:** on a 1366px screen, the "report ready" card wraps "2 hours ago" onto a second line.
- **Error screen:** a crash on any page still shows a blank screen. An error screen with a reload button is a recommended small addition.
- **Missing pages:** links to reports, history, upload and practice open placeholder pages until those modules are built.
- **Tab sessions:** without Remember me, each new tab needs a new sign-in (see section 10).

**Next steps**

1. Confirm the remaining Supabase settings (section 11).
2. Review the changes in VS Code's Source Control panel, then commit to `module-1-completion` and open a pull request into `main`.
3. Begin **Module 2**: AI script, outline and slide generation with Gemini.

**Housekeeping:** the development servers write logs to `vite.log` and `uvicorn.log` in the `Desktop\FYP` folder, outside the repository. They can be deleted once the servers are stopped.
