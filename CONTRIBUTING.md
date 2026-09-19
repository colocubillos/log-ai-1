# Contributing to Log-AI

## Branches
- `main` — production, always deployable, protected
- `staging` — integration branch, all PRs target here
- `feat/*`, `fix/*`, `chore/*` — short-lived branches off `staging`

## Flow
```
feat/my-feature → PR → staging → PR → main
```

## Local Setup

### Backend (FastAPI)
```bash
cd logai-server
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # fill in your values
uvicorn app.main:app --reload --port 8080
```

### Database (Supabase Local)
```bash
supabase start          # starts local Supabase (Docker required)
supabase db push        # applies migrations
supabase db seed        # loads seed data
```

### Web App (Next.js)
```bash
cd web-app
pnpm install
cp .env.example .env.local  # fill in your values
pnpm dev
```

## Commit Messages
Use conventional commits: `feat:`, `fix:`, `chore:`, `docs:`, `test:`

## PR Rules
- All PRs target `staging`, never `main` directly
- Fill out the PR template completely
- Check the Architecture Impact and Data & Privacy sections
