# ElastiChef

## Tech Stack
- Frontend: React (Vite)
- Backend: Flask
- Database: PostgreSQL

## Project Structure
```
ElastiChef/
├── Frontend/        # React app
├── Backend/         # Flask app
│   ├── app/
│   │   ├── models/  # SQLAlchemy models
│   │   ├── routes/  # API endpoints
│   │   └── extensions.py
│   ├── migrations/
│   ├── config.py
│   └── wsgi.py
└── README.md
```

## Prerequisites
Install these before starting:
- [Node.js](https://nodejs.org/) (includes npm)
- [Python 3.11+](https://www.python.org/downloads/)
- [PostgreSQL](https://www.postgresql.org/download/) — during install, set a password for the `postgres` superuser and **remember it**

## 1. Clone the repo
```
git clone <repo-url>
cd ElastiChef
```

## 2. Set up PostgreSQL
Open a terminal and connect as the superuser:
```
psql -U postgres
```
Then run:
```sql
CREATE DATABASE elastichef;
CREATE USER elastichef_user WITH PASSWORD 'devpass';
GRANT ALL PRIVILEGES ON DATABASE elastichef TO elastichef_user;
\c elastichef
GRANT ALL ON SCHEMA public TO elastichef_user;
\q
```

> Note: On Postgres 15+, the `GRANT ALL ON SCHEMA public` step is required — without it you'll hit a `permission denied for schema public` error later when running migrations.

## 3. Set up the Backend (Flask)
```
cd Backend
python -m venv venv
```
Activate the virtual environment:
- Windows (PowerShell): `.\venv\Scripts\Activate.ps1`
- Mac/Linux: `source venv/bin/activate`

Install dependencies:
```
pip install -r requirements.txt
```

Create a `.env` file inside `Backend/` with:
```
DATABASE_URL=postgresql://elastichef_user:devpass@localhost:5432/elastichef
```

Run the database migrations:
```
$env:FLASK_APP = "wsgi.py"     # Windows PowerShell
export FLASK_APP=wsgi.py       # Mac/Linux

flask db upgrade
```

Run the backend:
```
flask run
```
The API should now be running at `http://localhost:5000`.

## 4. Set up the Frontend (React)
In a separate terminal:
```
cd Frontend
npm install
npm run dev
```
The app should now be running at `http://localhost:5173`.

## Notes
- Use the same `elastichef_user` / `devpass` / `elastichef` names shown above so everyone's `DATABASE_URL` matches — this avoids config drift across machines.
- `Backend/venv/`, `Frontend/node_modules/`, and all `.env` files are gitignored — never commit them.
- If you add or change a model, generate a new migration with `flask db migrate -m "description"` before running `flask db upgrade`, and commit the generated file in `Backend/migrations/versions/`.
