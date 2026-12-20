# Simple Social

A small media-sharing app. Users sign up, log in, upload photos and videos with captions, scroll a shared feed (newest first), and delete their own posts.

- **Backend:** FastAPI REST API with JWT authentication
- **Frontend:** Streamlit web app
- **Media storage:** [ImageKit](https://imagekit.io) (files live on ImageKit's CDN; the database stores only their URLs)

## Tech stack

| Area | Tools |
|---|---|
| API | FastAPI, Uvicorn |
| Auth | fastapi-users (JWT bearer tokens, Argon2 password hashing) |
| Database | SQLite via async SQLAlchemy 2.0 + aiosqlite |
| Media | ImageKit (`imagekitio` SDK) |
| Frontend | Streamlit + requests |
| Tooling | uv, Docker, Python 3.12 |

## Project structure

```
app/
  app.py        FastAPI app: auth routes, /upload, /feed, /posts/{id}
  db.py         Database engine, User and Post models, session dependency
  users.py      Auth setup (user manager, JWT strategy)
  schemas.py    Pydantic schemas for users
  images.py     ImageKit client
frontend.py     Streamlit frontend
main.py         Starts the API locally
Dockerfile      Runs the API and frontend in one container
```

## Getting started

### Prerequisites
- [uv](https://docs.astral.sh/uv/)
- An ImageKit account (the free tier works)

### 1. Install dependencies
```
uv sync
```

### 2. Add your ImageKit keys
Create a `.env` file in the project root:
```
IMAGEKIT_PRIVATE_KEY=your_private_key
IMAGEKIT_URL=https://ik.imagekit.io/your_imagekit_id
```
Don't put spaces around `=` or quotes around values. Docker's `--env-file` rejects spaces and keeps quotes as part of the value.

### 3. Run it
Use two terminals:
```
# Terminal 1: API on http://localhost:8000
uv run main.py

# Terminal 2: frontend on http://localhost:8501
uv run streamlit run frontend.py
```

Open http://localhost:8501 to use the app. Interactive API docs are at http://localhost:8000/docs.

The SQLite database (`test.db`) is created automatically on first start.

## Running with Docker

```
docker build -t simple-social .
docker run -p 8000:8000 -p 8501:8501 --env-file .env simple-social
```

The container runs both the API and the frontend. The database lives inside the container, so data is lost when the container is removed.

## API

| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/auth/register` | – | Create an account (JSON: `email`, `password`) |
| POST | `/auth/jwt/login` | – | Log in (form data: `username`, `password`); returns an access token |
| GET | `/users/me` | ✓ | Current user's profile |
| POST | `/upload` | ✓ | Upload a file (multipart: `file`, `caption`) |
| GET | `/feed` | ✓ | All posts, newest first |
| DELETE | `/posts/{post_id}` | ✓ | Delete one of your own posts |

Authenticated routes need the header `Authorization: Bearer <token>`. Tokens expire after 1 hour.

## Known limitations

This is a learning project, not production-ready:
- The JWT secret is hardcoded in `app/users.py`; it should come from an environment variable.
- The database schema isn't migrated: if you change a model, delete `test.db` and restart.
- The feed has no pagination.
- Deleting a post doesn't delete the file from ImageKit.
- There are no automated tests.
