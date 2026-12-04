# Xeroxy SaaS

Multi-tenant print shop platform with:
- `backend/`: FastAPI + SQLAlchemy 2 + Alembic API (`SQLite` locally, `PostgreSQL` in production)
- `frontend/`: React 18 + Vite + TypeScript + Tailwind CSS web app
- `agent/`: Windows shop PC print agent (desktop GUI, system tray, and CLI)

## Local Development

### Backend
```bash
cd backend
python -m venv .venv
# Activate venv, then:
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

### Frontend
```bash
cd frontend
npm install
npm run dev
```

## Deploy

### Backend (Render / Railway / Docker)

- **Build command**:
  ```bash
  pip install -r requirements.txt && alembic upgrade head
  ```
- **Start command**:
  ```bash
  uvicorn app.main:app --host 0.0.0.0 --port $PORT
  ```
- **Health check endpoint**: `GET /health` -> `{"status": "ok"}`
- **Database**: Supports PostgreSQL via `DATABASE_URL` (`postgres://` URLs are automatically normalized to `postgresql://`), keeping SQLite for local dev. Tables are managed via Alembic (`alembic upgrade head`).
- **Admin bootstrap**: Run once after migrations:
  ```bash
  python -m app.scripts.create_admin
  ```
  (`ADMIN_EMAIL` must use a real-looking domain accepted by login — `.local` and `.test` domains are rejected.)

#### Backend Environment Variables
Copy `backend/.env.example` and configure real secrets in your host environment (never commit `.env`):

| Variable | Required in Prod | Default (Dev) | Description |
| --- | --- | --- | --- |
| `APP_ENV` | Yes (`production`) | `development` | Set to `production` to enforce strict secret checks and hide `/docs`. |
| `DATABASE_URL` | Yes | `sqlite:///./xeroxy.db` | PostgreSQL connection URL (`postgres://` or `postgresql://`). |
| `SECRET_KEY` (or `JWT_SECRET_KEY`) | Yes (32+ chars) | Dev placeholder | Signing key for JWT access/refresh/email tokens. Fails startup in production if missing/weak. |
| `CORS_ORIGINS` | Yes | `["http://localhost:3000","http://localhost:5173"]` | Allowed frontend origins (JSON array or comma-separated URLs). |
| `FRONTEND_BASE_URL` | Yes | `http://localhost:5173` | Public frontend origin used in verification, reset-password, and shop QR links. |
| `MAX_UPLOAD_MB` | No | `20` | Maximum customer upload size in MB. |
| `PAYMENT_PROVIDER` (or `PAYMENTS_PROVIDER`) | Yes | `demo` | `demo` or `razorpay`. Production rejects `demo` unless `ALLOW_DEMO_PAYMENTS=true`. |
| `ALLOW_DEMO_PAYMENTS` | No | `false` | Explicitly allow `demo` provider in production staging only. |
| `ADMIN_EMAIL` | For `create_admin` | — | Initial `SUPER_ADMIN` email (real domain required, no `.local`/`.test`). |
| `BOOTSTRAP_ADMIN_PASSWORD` | Yes | — | Initial `SUPER_ADMIN` password. Required in production startup. |
| `SHOP_TIMEZONE` | No | `Asia/Kolkata` | IANA timezone used for monthly job quota windows. |
| `STORAGE_BACKEND` | Recommended (`supabase`) | `local` | `local` (local `STORAGE_DIR`) or `supabase` (private Supabase Storage bucket). |
| `STORAGE_DIR` | When `local` | `./storage` | Local directory for uploaded files and QR codes when `STORAGE_BACKEND=local`. |
| `SUPABASE_URL` | When `supabase` | — | Supabase project URL (e.g. `https://<project-ref>.supabase.co`). |
| `SUPABASE_SERVICE_ROLE_KEY` | When `supabase` | — | Supabase `service_role` key (server-side only; never expose to frontend/logs). |
| `SUPABASE_BUCKET` | When `supabase` | `uploads` | Private Supabase Storage bucket name for customer uploads and QR codes. |
| `FILE_RETENTION_HOURS` | No | `24` | Hours before uploaded job files expire (`expires_at`). |
| `FILE_RETENTION_DAYS` | No | `1` | Days after terminal status before automatic cleanup deletes files. |
| `CLEANUP_ENABLED` | No | `true` in prod, `false` in dev | Enable in-app background `asyncio` cleanup loop. |
| `CLEANUP_INTERVAL_MINUTES` | No | `60` | Minutes between automatic background cleanup runs. |
| `RATE_LIMIT_ENABLED` | No | `true` | Enable SlowAPI request rate limiting. |
| `TRUSTED_PROXY_COUNT` | No | `0` | Number of trusted reverse proxies in front of the API (for `X-Forwarded-For`). |
| `EMAIL_FROM` | No | `no-reply@xeroxy.local` | Sender address for transactional emails. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_USE_TLS` | If using SMTP | — | SMTP relay settings. |
| `EMAIL_API_URL`, `EMAIL_API_KEY` | If using HTTP email | — | Optional HTTP email API endpoint and key. |
| `AGENT_LATEST_VERSION` | No | `0.1.0` | Latest Windows Print Agent version returned by `GET /agent/version`. |
| `AGENT_DOWNLOAD_URL` | No | — | Public installer download URL returned by `GET /agent/version` for auto-updates. |
| `AGENT_DOWNLOAD_SHA256` | No | — | Expected 64-char SHA256 hex checksum of the installer for auto-update verification. |

#### Persistent Uploads with Supabase Storage (Private Bucket)

Customer documents must stay private and never use public URLs (downloads always stream through the authenticated FastAPI backend).

1. Open your Supabase project dashboard -> **Storage** -> **New bucket**.
2. Set the bucket name to **`uploads`** and keep **Public bucket** **OFF** (private).
3. Copy your **Project URL** and **`service_role` secret** from Supabase **Project Settings -> API**.
4. In **Render -> Environment**, set:
   - `STORAGE_BACKEND=supabase`
   - `SUPABASE_URL=https://<your-project-ref>.supabase.co`
   - `SUPABASE_SERVICE_ROLE_KEY=<your-service-role-key>`
   - `SUPABASE_BUCKET=uploads`
   - Optional retention/cleanup overrides: `FILE_RETENTION_HOURS=24`, `FILE_RETENTION_DAYS=1`, `CLEANUP_ENABLED=true`, `CLEANUP_INTERVAL_MINUTES=60`.

### Frontend (Vercel)

- **Root directory**: `frontend`
- **Build command**: `npm run build`
- **Output directory**: `dist`
- **SPA Routing**: Included via `frontend/vercel.json` rewriting `/(.*)` -> `/index.html`.

#### Frontend Environment Variables
Copy `frontend/.env.example`:

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `VITE_API_URL` | Yes in Prod | `http://localhost:8000` | Public backend API base URL (no trailing slash). |
| `VITE_MAX_UPLOAD_MB` | No | `20` | Client-side max upload size check (match backend `MAX_UPLOAD_MB`). |
| `VITE_AGENT_DOWNLOAD_URL` | No | — | Public download URL for `Xeroxy-Agent-Setup.exe` on the owner Devices page. |
