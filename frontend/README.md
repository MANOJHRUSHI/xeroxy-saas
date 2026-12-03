# Xeroxy Frontend

Web client for the Xeroxy Smart Print Shop platform built with React 18, Vite, TypeScript, Tailwind CSS, React Router, and TanStack Query.

## Prerequisites

- Node.js 18 or newer (`node -v`)
- npm (`npm -v`)
- Running Xeroxy backend API (default `http://localhost:8000`)

## Setup

1. Open a terminal inside the `frontend/` folder:

   ```bash
   cd frontend
   ```

2. Install dependencies:

   ```bash
   npm install
   ```

3. Create a `.env` file from `.env.example` (optional if your backend already runs at `http://localhost:8000`):

   ```bash
   cp .env.example .env
   ```

   Edit `VITE_API_URL` in `.env` if your backend runs on a different host or port.

## Running in Development

Start the Vite dev server (runs at `http://localhost:5173`):

```bash
npm run dev
```

### Backend CORS Note

The backend defaults `CORS_ORIGINS` to `["http://localhost:3000", "http://localhost:5173"]`, so `http://localhost:5173` works out of the box. If you set a custom `CORS_ORIGINS` value in `backend/.env`, make sure `http://localhost:5173` is included in that list.

## Running Tests & Building

- Run unit and component tests:

  ```bash
  npm test
  ```

- Type-check and create a production build in `dist/`:

  ```bash
  npm run build
  ```

## Deploy (Vercel)

- Root directory: `frontend`
- Build command: `npm run build`
- Output directory: `dist`
- SPA rewrite: configured in `vercel.json` (`/(.*)` -> `/index.html`)
- Environment variables:
  - `VITE_API_URL`: deployed backend URL (e.g. `https://your-api.onrender.com`)
  - `VITE_MAX_UPLOAD_MB`: max upload MB matching backend `MAX_UPLOAD_MB` (default `20`)
