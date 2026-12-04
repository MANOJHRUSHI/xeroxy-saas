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
| `STORAGE_DIR` | No | `./storage` | Directory for uploaded files and generated QR codes. |
| `RATE_LIMIT_ENABLED` | No | `true` | Enable SlowAPI request rate limiting. |
| `TRUSTED_PROXY_COUNT` | No | `0` | Number of trusted reverse proxies in front of the API (for `X-Forwarded-For`). |
| `EMAIL_FROM` | No | `no-reply@xeroxy.local` | Sender address for transactional emails. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_USE_TLS` | If using SMTP | — | SMTP relay settings. |
| `EMAIL_API_URL`, `EMAIL_API_KEY` | If using HTTP email | — | Optional HTTP email API endpoint and key. |
| `AGENT_LATEST_VERSION` | No | `0.1.0` | Latest Windows Print Agent version returned by `GET /agent/version`. |
| `AGENT_DOWNLOAD_URL` | No | — | Public installer download URL returned by `GET /agent/version` for auto-updates. |
| `AGENT_DOWNLOAD_SHA256` | No | — | Expected 64-char SHA256 hex checksum of the installer for auto-update verification. |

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
