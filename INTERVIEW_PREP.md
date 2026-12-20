# Interview Prep: Simple Social (FastAPI + Streamlit media-sharing app)

Study notes for explaining this project in interviews, from "explain it simply" to "defend your design to a senior engineer".

Every section gives the **plain-English version first**, then the **technical layer**. Lines marked 🎤 are answers you can say almost word for word.

> **Honesty rule for interviews:** this is a learning prototype, so some choices were made for simplicity, not after a careful comparison. These notes say so where that's true and give the production alternative. "I chose X because it was the simplest thing that worked, and at scale I'd switch to Y because Z" is a strong senior-level answer. Inventing a justification you can't defend under follow-up questions is not.

---

## Quick reference (memorise this)

| Thing | Value |
|---|---|
| What it is | A small Instagram-style app: sign up, log in, upload a photo or video with a caption, see everyone's posts in a feed, delete your own posts |
| Backend | FastAPI 0.165, async, served by Uvicorn on port **8000** |
| Frontend | Streamlit 1.68, on port **8501**, talks to the backend over HTTP using `requests` |
| Auth | `fastapi-users` 15: JWT bearer tokens (HS256, **3600 s** lifetime), passwords hashed with **Argon2** (via `pwdlib`) |
| Database | SQLite file `test.db` via SQLAlchemy 2.0 **async** + `aiosqlite` |
| Media storage | ImageKit (cloud storage + CDN). The database stores only the URL, never the file bytes |
| Packaging | `uv` (lockfile `uv.lock`), Python 3.12, Docker image running both processes |
| Endpoints | `POST /auth/register`, `POST /auth/jwt/login`, `GET /users/me`, `POST /upload`, `GET /feed`, `DELETE /posts/{id}` (plus fastapi-users' password reset and verify routes) |

**Files**

| File | Job |
|---|---|
| `app/app.py` | Creates the FastAPI app, mounts the auth routers, defines `/upload`, `/feed` and `/posts/{id}` |
| `app/db.py` | Database connection, `User` and `Post` tables, per-request session dependency |
| `app/users.py` | Auth setup: user manager, JWT strategy, bearer transport, `current_active_user` dependency |
| `app/schemas.py` | Pydantic schemas for user read/create/update (plus two unused post schemas) |
| `app/images.py` | Creates the ImageKit client from environment variables |
| `main.py` | Starts Uvicorn locally (`uv run main.py`) |
| `frontend.py` | The Streamlit UI |
| `Dockerfile`, `.dockerignore` | Container build |

---

## 1. The Big Picture

### Plain English
It's a mini social network. You make an account, post a picture or video with a caption, and everyone who's logged in sees a feed of posts, newest first. You can delete your own posts but nobody else's.

It exists as a hands-on project to learn how a real web backend fits together: user accounts and logins, a database, file uploads to cloud storage, and a separate frontend that talks to the backend.

### Technical layer
- **Problem category:** a CRUD web service with authentication and media handling. It's the same shape as most product backends: identity, ownership of resources, persistent storage, and delegation of large binary files to object storage and a CDN.
- **Architecture:** a classic **two-tier client–server** setup.
  - A **REST API** (FastAPI) owns all business rules and data.
  - A **thin client** (Streamlit) only renders data and calls the API. It has no database access.
- **Key pattern: "store the file elsewhere, store the pointer here."** The image or video bytes go to ImageKit. The relational database holds metadata only: URL, owner, caption, type, timestamp. This is how real apps handle media (S3 + CloudFront, Cloudinary, ImageKit), because databases are bad at serving large binary files.

🎤 *"It's a small Instagram-style app. Users authenticate with JWTs, upload images or videos that go to a CDN, and the API stores only metadata in a relational database. The point was to build the full path, from auth through storage to the feed, end to end."*

---

## 2. The Main Goal

### Plain English
Let a logged-in person share a photo or video and have everyone else see it, while making sure only the owner can delete it.

### Technical layer (how an interviewer would frame it)

| | |
|---|---|
| **Input** | An authenticated HTTP request. For upload: `multipart/form-data` with a `file` and an optional `caption`, plus `Authorization: Bearer <JWT>` |
| **Output** | JSON. Upload returns the created post. Feed returns `{"posts": [...]}` with `id, user_id, caption, url, file_type, file_name, created_at, is_owner, email` |
| **Side effects** | The file is stored on ImageKit, and a row is inserted into the `posts` table |

**What "done" means, concretely.** These are functional acceptance criteria, not measured performance numbers:
1. `POST /auth/register` with a new email returns **201**. Registering the same email again returns **400** `REGISTER_USER_ALREADY_EXISTS`.
2. `POST /auth/jwt/login` with correct credentials returns **200** and `{"access_token": ..., "token_type": "bearer"}`. Wrong credentials return **400** `LOGIN_BAD_CREDENTIALS`.
3. The token works for **3600 seconds (1 hour)**. After that, protected routes return **401**.
4. `POST /upload` returns **200** with the new post, whose `url` loads the media from the CDN.
5. `GET /feed` returns every post, sorted by `created_at` **descending**, with `is_owner` true only for the caller's own posts.
6. `DELETE /posts/{id}` returns **200** for the owner. For anyone else it is *intended* to return **403**. ⚠️ It currently returns **500** because of a bug (see Section 8). Know this before an interviewer finds it.
7. Every route except register and login returns **401** without a valid token.

🎤 *"Success was functional: the full register → login → upload → feed → delete loop works, ownership is enforced on delete, and tokens expire after an hour. I didn't set or measure performance targets. That's a prototype, and Section 7 covers how I'd measure it."*

---

## 3. How It Works (Step by Step)

### 3.0 Startup
**Plain:** when the server starts, it makes sure the database tables exist.

**Technical:**
- `FastAPI(lifespan=lifespan)` uses an `@asynccontextmanager`. Code before `yield` runs at startup; code after it would run at shutdown.
- Startup calls `create_db_and_tables()`, which opens a transaction (`engine.begin()`) and runs `Base.metadata.create_all` through `conn.run_sync(...)`. `create_all` is a synchronous API, and `run_sync` bridges it onto the async connection.
- **Why `lifespan`:** it's the current FastAPI way. `@app.on_event("startup")` is deprecated.
- **Limitation:** `create_all` only creates **missing tables**. It never alters existing ones. This caused a real bug (Section 8).

### 3.1 Register
**Plain:** you send an email and password, and an account is created.

**Technical:**
- The route comes from `fastapi_users.get_register_router(UserRead, UserCreate)`, mounted at `/auth`.
- Body: JSON validated by `UserCreate` (a Pydantic model: `email: EmailStr`, `password`).
- The register router calls `UserManager.create(user_create, safe=True)`.
  - `safe=True` **strips `is_superuser`, `is_active` and `is_verified`** from the input. A client can't register as an admin by sending `"is_superuser": true`. This is a mass-assignment protection.
- The password is hashed with **Argon2** before it's stored. `fastapi-users` 15 uses `pwdlib.PasswordHash([Argon2Hasher(), BcryptHasher()])`: Argon2 for new hashes, bcrypt kept only to verify older hashes.
- The response is **201 Created**, with the user serialized through `UserRead`. `hashed_password` is never returned.
- The `on_after_register` hook prints the new user's id.
- **Note:** the default `validate_password` does nothing, so **any password is accepted, even one character long**. Overriding it to enforce a minimum length would be an easy improvement.

### 3.2 Log in
**Plain:** you send email and password, and get back a temporary pass (a token) that proves who you are.

**Technical:**
- `POST /auth/jwt/login` uses FastAPI's `OAuth2PasswordRequestForm`, so the body is **form-encoded** with fields `username` (the email) and `password`, not JSON. That's why the frontend sends `data=` instead of `json=`. It's the OAuth2 password-flow convention, and it's also what makes Swagger UI's "Authorize" button work (`BearerTransport(tokenUrl="auth/jwt/login")`).
- On success, `JWTStrategy.write_token` creates a JWT:
  - Claims: `sub` = user id, `aud` = `["fastapi-users:auth"]`, `exp` = now + 3600 s.
  - Signed with **HS256** (HMAC-SHA256) using `SECRET`.
- The response is `{"access_token": "...", "token_type": "bearer"}`.
- **Why JWT:** it's **stateless**. The server doesn't need a sessions table; it checks the signature and expiry on each request.
- **Trade-off:** a JWT can't be revoked before it expires. "Logout" just means the client forgets the token. A stolen token stays valid for up to an hour.

### 3.3 Every protected request (authentication dependency)
**Plain:** each request shows the token. The server checks it and looks up who you are.

**Technical:**
- Endpoints declare `user: User = Depends(current_active_user)`, where `current_active_user = fastapi_users.current_user(active=True)`.
- That dependency:
  1. Reads `Authorization: Bearer <token>`.
  2. Decodes it with HS256, checking the signature, the audience and `exp`.
  3. Loads the user from the database through `UserManager` → `SQLAlchemyUserDatabase`.
  4. Checks `is_active`.
  - Any failure returns **401**.
- **Dependency injection chain:** `current_active_user` → `get_user_manager` → `get_user_db` → `get_async_session`.
  - FastAPI caches a dependency within one request, so the auth check and the endpoint share **the same database session**.
- **Why DI:** endpoints declare *what* they need and stay free of wiring code. In tests you can override a dependency, for example with `app.dependency_overrides[get_async_session] = ...`.

### 3.4 Database session per request
**Technical:**
- `get_async_session` is an async generator. `async with async_session_maker() as session: yield session` opens a session for the request and closes it afterwards, even if an error occurs.
- `async_sessionmaker(engine, expire_on_commit=False)`: **important interview point.**
  - By default, SQLAlchemy *expires* every loaded attribute after `commit()`, so the next access reloads it from the database.
  - In async code, that reload would be implicit I/O, which async SQLAlchemy forbids (it raises `MissingGreenlet`).
  - `expire_on_commit=False` keeps the values in memory, so you can return `post` after committing.

### 3.5 Upload (`POST /upload`)
**Plain:** the file goes to the server, the server forwards it to ImageKit, ImageKit returns a public link, and the server saves a post row pointing at that link.

**Technical, in order:**
1. **Receive.** FastAPI parses the multipart body into `file: UploadFile = File(...)` and `caption: str = Form("")`. `UploadFile` is backed by a `SpooledTemporaryFile`: it stays in memory while small and moves to disk when large.
2. **Copy to a named temp file.** `tempfile.NamedTemporaryFile(delete=False, suffix=<original extension>)` plus `shutil.copyfileobj` (streamed in chunks, not loaded into memory all at once).
   - `delete=False` lets the file be closed and reopened by name; Windows won't reopen a temp file that's still open.
   - Honest note: the SDK accepts a file object, so passing `file.file` directly would probably work and remove this step.
3. **Upload to ImageKit.** `imagekit.files.upload(file=f, file_name=..., tags=["backend-upload"], use_unique_file_name=True)`.
   - `use_unique_file_name=True` makes ImageKit add a random suffix, so two `cat.png` uploads don't overwrite each other (for example `diagram_2oPSJ1Blj.png`).
   - The v5 SDK raises an exception on failure, so success is assumed if no exception is raised.
4. **Decide the type.** `"video"` if `content_type` starts with `video/`, otherwise `"image"`.
5. **Insert the row.** `Post(user_id=user.id, caption, url=upload_result.url, file_type, file_name=upload_result.name)`, then `session.add` → `await session.commit()` → `await session.refresh(post)`.
6. **Return the ORM object.** FastAPI's `jsonable_encoder` serializes it. It runs with `sqlalchemy_safe=True`, which skips SQLAlchemy's internal `_sa_*` attributes. Returning a Pydantic response model would be cleaner and would document the response.
7. **Error handling.** Any exception becomes **500** with `detail=str(e)`. The `finally` block always deletes the temp file and closes the upload.

**Why the server uploads instead of the browser uploading straight to ImageKit:**
- It's simpler, and the private key never leaves the server.
- Alternative: the server issues a short-lived signed upload token, and the client uploads directly to ImageKit. That saves the backend's bandwidth and CPU, and it's what you'd do at scale.

### 3.6 Feed (`GET /feed`)
**Plain:** get all posts, newest first, each labelled with who posted it and whether it's yours.

**Technical:**
- Query 1: `select(Post).order_by(Post.created_at.desc())`.
- Query 2: `select(User)`, turned into a dict `{user.id: email}` for O(1) lookups.
- For each post, it builds a dict. `is_owner = post.user_id == user.id` is compared **in Python**, where both are `uuid.UUID` objects.
- **Why two queries and a dict instead of `post.user.email`:**
  - Reading `post.user` would lazy-load one user per post. That's the **N+1 query problem**, and in async SQLAlchemy an implicit lazy load raises an error anyway.
  - Two queries is a constant number of round trips.
- **Better version:** a single `select(Post, User.email).join(User)`, or `selectinload(Post.user)`, plus pagination with `limit` and a cursor.
  - ⚠️ The join **won't work with the current schema** because of the UUID storage mismatch (Section 8). Saying this unprompted shows deep understanding.
- **Limitations:**
  - No pagination, so the response grows with every post: O(N).
  - It loads every user row (including password hashes) into memory just to map emails.
  - It shows posters' email addresses to every logged-in user, which is a privacy issue.

### 3.7 Delete (`DELETE /posts/{post_id}`)
**Plain:** you can delete a post only if it's yours.

**Technical:**
- Parse `post_id` with `uuid.UUID(...)`, fetch the post with `select(...).where(Post.id == ...)`, then:
  - 404 if it doesn't exist.
  - 403 if `post.user_id != user.id`.
  - Otherwise `session.delete` → `commit`.
- This is **authorization**: object-level ownership checking, which is separate from **authentication** (who you are).
- **Bug:** the whole body is wrapped in `except Exception`, which also catches the `HTTPException`s raised for 404 and 403 and turns them into 500. Fix: add `except HTTPException: raise` before the general handler, or type the path parameter as `uuid.UUID` and remove the try block.
- **Gap:** the file is not deleted from ImageKit. `Post` doesn't store ImageKit's `file_id`, so the backend *can't* delete it later.

### 3.8 Frontend (`frontend.py`, Streamlit)
**Plain:** a web page with a login/sign-up screen, then a sidebar to switch between Feed and Upload.

**Technical:**
- **Streamlit's model:** the whole script reruns from top to bottom on every interaction. State that must survive reruns lives in `st.session_state`: `token`, `user`, `flash`, `page`.
- **`api()` helper:** every HTTP call goes through it. It:
  - adds the bearer header and a 60 s timeout;
  - turns `ConnectionError` and `Timeout` into friendly messages instead of tracebacks;
  - on **401**, logs the user out and shows "session expired". This handles the 1-hour token expiry.
- **`error_detail()`:** maps fastapi-users error codes (for example `REGISTER_USER_ALREADY_EXISTS`) to readable messages, and flattens Pydantic validation errors.
- **Login:** form-encoded `username`/`password` → store the token → `GET /users/me` to fetch the profile.
- **Upload:**
  - Shows a preview before posting.
  - Sends the MIME type explicitly, falling back to `mimetypes.guess_type`.
  - After success, it queues a toast and a jump to the Feed.
  - The jump uses a `next_page` key applied *before* the sidebar radio is drawn, because Streamlit forbids changing a widget's value after the widget exists.
- **"Flash" messages:** `st.rerun()` discards messages drawn during the current run, so messages are stored in session state and shown as a toast on the next run.
- **Feed:** each post is a bordered card with the email, a relative time ("5m ago"), the media and the caption. Owners get a delete button that opens an `st.dialog` confirmation.
  - `time_ago` treats `created_at` as UTC, because the backend stores naive `datetime.utcnow()` values.
- **Videos** use an ImageKit **URL transformation**, `tr:w-400,h-200,cm-pad_resize,bg-blurred`: ImageKit resizes on the fly from the URL alone, with no re-upload.
  - An earlier version burned the caption into images with a text-overlay transformation (`l-text,...,fs-100`). It was removed because a fixed 100 px font covered small images.

### 3.9 Deployment (Docker)
**Technical:**
- **Base image:** `ghcr.io/astral-sh/uv:python3.12-bookworm-slim`, which has Python 3.12 and `uv` preinstalled on slim Debian 12.
- **Layer caching:**
  - Copy `pyproject.toml` and `uv.lock` first.
  - Run `uv sync --locked --no-install-project --no-dev`. `--locked` fails the build if the lockfile is stale, which keeps builds reproducible.
  - Copy the code afterwards. Code changes then don't reinstall dependencies.
- **What gets copied:** only `app/`, `main.py` and `frontend.py`. `.dockerignore` also excludes `.env`, `*.db` and `.venv/`. The secret is injected at runtime with `--env-file .env`, so it's never baked into an image layer.
- **CMD:**
  - `uvicorn ... &` runs the backend in the background.
  - `exec streamlit run ...` replaces the shell with Streamlit, so Streamlit becomes PID 1 and receives `SIGTERM` on `docker stop`.
- **Why one container:** the frontend calls `localhost:8000`, which only reaches the backend inside the same container.
  - Trade-off: nothing supervises Uvicorn. If it crashes, the container keeps running with a broken frontend.
  - Production version: two services in `docker-compose` with an `API_URL` environment variable, or a process supervisor.

---

## 4. Tech Stack: justify each choice

For each tool: what it is → why it was chosen here → trade-offs → a ready answer to "why X instead of Y?"

### Python 3.12
- **What:** the language. The project pins 3.12 in `.python-version`.
- **Why:** it has the richest web and data ecosystem, it's fast to write, and FastAPI, SQLAlchemy and Streamlit are all Python.
- **Trade-offs:** slower raw CPU than Go or Java, and the GIL limits CPU-bound threading. Neither matters here: the work is I/O-bound (network, database), which async handles well.
- 🎤 *"The workload is I/O-bound, so Python's async is enough, and I could keep backend and frontend in one language."*

### FastAPI
- **What:** an async Python web framework built on Starlette (the ASGI layer) and Pydantic (validation).
- **Why:**
  - Type hints drive request validation and serialization.
  - It generates **OpenAPI/Swagger docs automatically** at `/docs`, which was used for testing.
  - It has native `async`.
  - Its dependency injection (`Depends`) makes auth and database sessions declarative.
- **vs Flask:** Flask is synchronous by default, with no built-in validation or OpenAPI.
- **vs Django REST Framework:** Django is heavier and comes with its own ORM, admin and auth. That's great for big apps, more than a small API needs.
- **Trade-offs:**
  - A blocking call inside `async def` blocks the whole event loop. This project does exactly that with the ImageKit SDK.
  - The ecosystem is smaller than Django's.
- 🎤 *"I wanted async I/O, automatic validation and free Swagger docs. Flask would have needed several extensions for the same thing, and Django brings an ORM and admin I didn't need."*

### Uvicorn
- **What:** an ASGI server. It runs the event loop and speaks HTTP. FastAPI is only the application.
- **Why:** it's the standard server for FastAPI. `uvicorn[standard]` adds `uvloop` (a faster event loop, Linux/macOS only) and `httptools`.
- **Trade-offs:** it runs a single process by default. In production you'd run several workers (`--workers N`, or Gunicorn with Uvicorn workers) behind a reverse proxy like Nginx. `main.py` uses `reload=True`, which is for development only.

### Pydantic (through FastAPI and fastapi-users)
- **What:** data validation using Python type hints.
- **Why:** it validates request bodies (for example `EmailStr`) and controls which fields are exposed. `UserRead` never includes `hashed_password`.
- **Note:** `PostCreate` and `PostResponse` in `schemas.py` are unused leftovers whose fields (`title`, `content`) don't match the `Post` model. Upload and feed return a raw ORM object and dicts instead of response models.

### SQLAlchemy 2.0 (async)
- **What:** Python's most widely used ORM and SQL toolkit. Version 2.0 adds a first-class asyncio API: `create_async_engine`, `AsyncSession`.
- **Why:**
  - `fastapi-users` ships a SQLAlchemy adapter.
  - It's database-agnostic: switching from SQLite to Postgres is mostly a URL change.
  - The async API matches FastAPI.
- **vs raw SQL:** the ORM brings safety (parameterized queries prevent SQL injection), portability and models.
- **vs SQLModel/Tortoise:** SQLAlchemy is the most mature, and fastapi-users supports it directly.
- **Trade-offs:**
  - Async SQLAlchemy forbids implicit lazy loading.
  - `create_all` doesn't migrate schemas, so you need Alembic.
  - The legacy `Column(...)` style is used here instead of the 2.0 `Mapped[...]` typed style.

### SQLite + aiosqlite
- **What:** SQLite is a serverless database stored in one file. `aiosqlite` gives it an async interface (by running SQLite calls in a background thread).
- **Why:** zero setup (no database server to install), which makes it ideal for a prototype.
- **Trade-offs:**
  - **Only one writer at a time**, because the whole file is locked during writes.
  - Not suitable for several app servers.
  - Foreign keys aren't enforced unless you turn on `PRAGMA foreign_keys=ON`.
  - In Docker, the file is lost when the container is removed.
- 🎤 *"SQLite was the zero-setup choice for a prototype. Because I used SQLAlchemy, moving to Postgres means changing the connection URL to `postgresql+asyncpg://...` and adding Alembic for migrations. I'd do that before more than one user writes at the same time."*

### fastapi-users
- **What:** a library that provides registration, login, password reset, email verification and user management routes for FastAPI.
- **Why:** writing auth by hand is where security bugs happen. The library provides:
  - Argon2 hashing;
  - timing-safe password checks (it runs a dummy hash when the user doesn't exist, so response time doesn't reveal which emails are registered);
  - JWTs with an audience claim;
  - mass-assignment protection.
- **Trade-offs:**
  - It's opinionated: a fixed `user` table, string error codes like `LOGIN_BAD_CREDENTIALS`.
  - It's in maintenance mode, so a long-lived product might move to something like Authlib, or a hosted provider (Auth0, Clerk, Cognito).
- 🎤 *"I used a well-tested auth library instead of writing my own, because password hashing, token handling and timing attacks are easy to get subtly wrong."*

### JWT (HS256) + Bearer transport
- **What:** a JSON Web Token is signed JSON with claims (`sub`, `aud`, `exp`). It's sent as `Authorization: Bearer <token>`.
- **Why:** stateless (no session lookup), and easy for a separate client like Streamlit to use.
- **vs server-side sessions or cookies:** sessions can be revoked instantly but need shared storage (a database or Redis). Cookies need CSRF protection when the frontend is a browser.
- **Trade-offs:**
  - No revocation before expiry.
  - HS256 uses one shared secret, so whoever can verify can also sign.
  - The secret is currently **hardcoded** (`"absolutVodka"`), which must move to an environment variable.
  - At scale you'd use short-lived access tokens with refresh tokens, or RS256 if other services need to verify tokens without being able to create them.

### Argon2 (via pwdlib)
- **What:** a memory-hard password hashing algorithm, winner of the 2015 Password Hashing Competition.
- **Why:** memory-hardness makes GPU and ASIC brute-forcing expensive.
- **vs bcrypt:** bcrypt is still fine but isn't memory-hard and has a 72-byte password input limit. **vs SHA-256:** it's far too fast for passwords, so it's wrong for this job.
- **Detail:** `pwdlib` checks a hash with any listed hasher, and `verify_and_update` re-hashes old bcrypt hashes as Argon2 on the next login.

### ImageKit (`imagekitio` SDK v5)
- **What:** media storage plus a global CDN, with **real-time URL transformations** (resize, crop, overlays and format conversion, all through URL parameters).
- **Why:**
  - Offloads storage and bandwidth.
  - Serves media from edge servers close to users.
  - Gives thumbnails and resizing without writing any image-processing code (seen in the video `tr:w-400,h-200,...` URL).
  - Has a free tier.
- **vs AWS S3 + CloudFront:** more control, cheaper at scale, but more setup (IAM, buckets, CDN config) and no built-in transformations.
- **vs Cloudinary:** very similar product. Either would work.
- **vs storing files on the server's disk:** doesn't scale past one server, and is lost when a container restarts.
- **Trade-offs:**
  - Vendor lock-in.
  - Cost grows with bandwidth.
  - The upload call is synchronous here, which blocks the event loop.
  - Files are orphaned when database writes fail, or when posts are deleted.

### python-dotenv
- **What:** loads `.env` into environment variables when running locally.
- **Why:** keeps secrets (the ImageKit private key) out of source code.
- **Gotcha:** Docker's `--env-file` is stricter than python-dotenv. It rejects spaces around `=` and doesn't remove quotes (Section 8).

### Streamlit
- **What:** a Python framework that turns a script into a web UI, with no HTML, CSS or JavaScript.
- **Why:** the fastest way for a Python developer to get a working UI for login forms, file upload, and image and video display.
- **vs React/Vue:** much more control and better UX, but a separate language, a build toolchain and far more code.
- **Trade-offs:**
  - It reruns the whole script on every interaction.
  - Little control over layout.
  - Not built for many concurrent users, or for a polished consumer product.
  - State handling is awkward (the `next_page` workaround).
- 🎤 *"The goal was the backend. Streamlit let me build a usable client in one Python file. For a real product I'd write a React or mobile client against the same API, and the API wouldn't change."*

### requests
- **What:** a synchronous HTTP client.
- **Why:** it comes installed with Streamlit, and Streamlit scripts are synchronous anyway, so async `httpx` would add nothing here.

### uv
- **What:** a very fast Python package and project manager from Astral, written in Rust. It replaces pip, venv and pip-tools.
- **Why:**
  - Fast installs.
  - A **lockfile** (`uv.lock`) pins exact versions for reproducible builds.
  - `uv run` uses the project's environment automatically.
- **vs pip + requirements.txt:** no proper lock of indirect dependencies by default. **vs Poetry:** similar features but slower.

### Docker
- **What:** packages the app and its dependencies into an image that runs the same way everywhere.
- **Why:** removes "works on my machine" problems, and gives a reproducible way to run it.
- **Trade-offs:** see 3.9. Both processes share one container, and SQLite state is lost when the container is removed.

---

## 5. Who Does What (components and boundaries)

This is a **single-developer project**, so there are no team roles. The boundaries are between modules.

| Component | Responsibility | Owns | Must NOT do |
|---|---|---|---|
| **Streamlit client** (`frontend.py`) | Presentation and user flow | UI state (token in `session_state`), error messages | Business rules or database access. It never decides ownership; it only *displays* `is_owner` from the API |
| **API layer** (`app/app.py`) | HTTP routes, input parsing, orchestration (receive file → store media → save row) | Endpoint contracts | Password hashing or token logic (delegated to fastapi-users) |
| **Auth module** (`app/users.py`) | Who is calling, and are they active | `UserManager` lifecycle hooks, JWT strategy, `current_active_user` | Knowledge of posts |
| **Persistence** (`app/db.py`) | Tables, engine, session lifecycle | `User` and `Post` models, `get_async_session` | HTTP concerns |
| **Media adapter** (`app/images.py`) | Configured ImageKit client from the environment | The ImageKit connection | Database writes |
| **Schemas** (`app/schemas.py`) | Shapes of the data that comes in and goes out | `UserRead`, `UserCreate`, `UserUpdate` | — |
| **ImageKit** (external) | Store and serve media, transform it from the URL | File bytes | Knowing who owns what |
| **SQLite** (external) | Durable metadata | Rows | — |

### Architecture points to mention
- **Separation of concerns:**
  - Media bytes and metadata live in different systems.
  - Auth is isolated in its own module and plugged in through dependencies.
  - The client is replaceable because everything goes over a documented REST API (`/docs`).
- **Trust boundary:** the server never trusts the client.
  - The client sends only a token, never "my user id". The server takes the identity from the verified JWT.
  - Ownership is checked on the server.
- **Dependency inversion through `Depends`:** endpoints depend on abstract providers (a session, the current user), which can be swapped in tests.
- **What's missing:** a *service layer*. Business logic sits directly in route handlers. Fine at this size, but at scale you'd move it into `services/posts.py` so it can be tested without HTTP and reused (for example by a background job).

---

## 6. Key Engineering Decisions and Constraints

| Rule | Why it exists |
|---|---|
| **Never store raw passwords.** Argon2 hashes only, and `hashed_password` is never in any response | **Security.** A leaked database must not leak passwords |
| **Identity comes from the verified token, never from client input** | **Security.** Prevents impersonation (`user_id` in the request body would be trivially forged) |
| **Ownership is checked on the server before delete** | **Authorization / IDOR prevention.** Without it, anyone could delete any post by guessing or enumerating ids |
| **UUID primary keys, not auto-increment integers** | **Security and scale.** Ids can't be enumerated (`/posts/1`, `/posts/2`...) and can be generated without asking the database |
| **`safe=True` on register** | **Mass-assignment protection.** Clients can't set `is_superuser` |
| **Media in object storage, metadata in the database** | **Performance and cost.** Databases are poor at serving large files, while CDNs cache them close to users |
| **Secrets from the environment, never baked into the image** (`.env`, `.dockerignore`, `--env-file`) | **Security.** Images get pushed and shared, and their layers are easy to inspect |
| **Lockfile plus `--locked` builds** | **Reproducibility.** The same versions are used everywhere, and the build fails instead of quietly drifting |
| **Temp file always cleaned up in `finally`** | **Reliability.** No disk leak, even on errors |
| **Tokens expire (3600 s)** | **Security.** Limits how long a stolen token is useful, given that JWTs can't be revoked |
| **Per-request database session through a `yield` dependency** | **Correctness.** Each request gets its own transaction scope, and the session is always closed |

**Constraints that were accepted, not designed.** Name them before the interviewer does:
- The JWT secret is hardcoded in `users.py`. It must come from the environment.
- SQLite allows only one writer at a time.
- There are no automated tests.
- There are no schema migrations.

---

## 7. Metrics and Evaluation (the math)

**Be upfront:** this project has **no instrumentation, benchmarks or automated tests**. Nothing below was measured. Here's how you *would* evaluate it, with the formulas, which is what interviewers want to hear.

🎤 *"I validated it by hand, through Swagger and the UI, against functional criteria. I didn't instrument it. If I were taking it to production, these are the metrics I'd add."*

### 7.1 Functional correctness: pass rate of acceptance tests
- **Formula:** `pass rate = tests passed / total tests`, over the cases in Section 2 (register, duplicate register, login success and failure, 401 without a token, upload, feed order, owner delete, non-owner delete → 403).
- **What it measures:** whether the API meets its contract.
- **Why:** for a CRUD API, correctness comes before speed.
- **Follow-up:** *"How would you test upload without calling ImageKit?"*
  🎤 *"I'd move the ImageKit call behind a dependency and override it in tests with a fake that returns a fixed URL. I'd use FastAPI's `TestClient` and an in-memory SQLite database. Then the tests are fast, deterministic and free."*

### 7.2 Latency: p50 / p95 / p99
- **Formula:** sort the response times. The p-th percentile is the value at position `ceil(p/100 × n)`. For example, p95 of 200 requests is the 190th fastest.
- **What it measures:** what typical users (p50) and unlucky users (p95, p99) experience.
- **Why percentiles, not the average:** averages hide tail latency. One 10 s upload among 99 at 100 ms gives an average of ~200 ms, which describes nobody's experience.
- **Expectations here:**
  - `/feed` latency grows linearly with the number of posts, because there's no pagination.
  - `/upload` latency is dominated by the ImageKit round trip and the file size.
- **Follow-up:** *"Upload p99 spikes when several users upload at once. Why?"*
  🎤 *"The ImageKit SDK call is synchronous inside an `async def`, so it blocks the event loop. While one upload runs, every other request waits. The fix is `AsyncImageKit` or `run_in_threadpool`."*

### 7.3 Upload success rate
- **Formula:** `successful uploads (200) / upload attempts`.
- **What it measures:** reliability of the main feature, including ImageKit and the database.
- **Follow-up:** *"What failure does this metric miss?"*
  🎤 *"Partial failures. If ImageKit succeeds but the database commit fails, the user sees a 500, but a file is still stored and billed. I'd also track the orphan rate."*

### 7.4 Orphaned media rate
- **Formula:** `orphan rate = (ImageKit files with no matching post row) / total ImageKit files`.
- **Why it matters:** cost (you pay for storage of files nobody can see) and privacy (deleted posts stay online).
- **Current state:**
  - Every deleted post leaves an orphan, because the file isn't deleted on ImageKit.
  - Every database failure after an upload also leaves one.
  - Fix: store `file_id` and delete the remote file on post delete. Add a periodic cleanup job that compares ImageKit files to database rows.

### 7.5 Error rate by class
- **Formula:** `5xx rate = 5xx responses / total responses`, tracked separately from the 4xx rate.
- **Why separate them:** 4xx means client mistakes (expected); 5xx means server bugs.
- **This project's catch:** the delete endpoint reports 403 and 404 cases as 500, which *inflates the 5xx rate with client errors*. That's a concrete reason the `except Exception` bug matters beyond being "untidy".

### 7.6 Feed payload size and complexity
- **Feed cost:** O(P + U) work and memory per request, where P = total posts and U = total users. Both full tables are loaded on every request.
- **With pagination:** O(k) for a page of k posts, with a cursor such as `WHERE created_at < :cursor ORDER BY created_at DESC LIMIT k` and an index on `created_at`.
- **Follow-up:** *"Why a cursor instead of OFFSET?"*
  🎤 *"`OFFSET n` still scans and throws away n rows, so deep pages get slower. It also skips or duplicates posts when new ones arrive between page loads. A cursor on `created_at`, with `id` as a tie-breaker, is stable and uses the index."*

### 7.7 Security metric: token exposure window
- **Formula:** worst-case misuse window for a stolen token = `lifetime_seconds` = **3600 s**.
- **Trade-off:** shorter tokens are safer but force users to log in more often. Short access tokens (~15 min) plus refresh tokens get both.

---

## 8. Challenges and Trade-offs

### Real problems hit while building this (good interview stories)

1. **`table posts has no column named user_id` (500 on upload)**
   - **Cause:** the `posts` table was created by an earlier model version without `user_id`. On restart, `create_all` saw the table existed and did nothing, because it doesn't migrate.
   - **Fix:** delete `test.db` so the tables are rebuilt.
   - **Lesson:** use migrations (Alembic) as soon as the schema changes.
   - 🎤 *"That taught me `create_all` is bootstrapping, not migration."*

2. **An orphaned file on ImageKit from that same failure**
   - The upload to ImageKit succeeded *before* the database insert failed, so the file stayed on ImageKit with no post pointing to it.
   - **Lesson:** a request that writes to two systems (ImageKit and the database) isn't atomic.
   - **Fixes:**
     - Catch the database error and delete the remote file (a compensating action).
     - Or write the row first as "pending", then upload, then mark it "ready".
     - Plus a periodic cleanup job.

3. **UUID storage mismatch (hidden bug)**
   - `user.id` uses fastapi-users' `GUID` type, stored on SQLite as 36-character strings *with* hyphens.
   - `posts.user_id` uses `sqlalchemy.dialects.postgresql.UUID`. On SQLite its values are stored as 32-character hex strings *without* hyphens.
   - **Checked on the real database:** with 4 posts, `SELECT COUNT(*) FROM posts JOIN user ON posts.user_id = user.id` returned **0**. Value lengths: 32 vs 36.
   - The current code works because it compares the values in Python, where both become `uuid.UUID` objects. A raw SQL join on `posts.user_id = user.id` matches nothing.
   - **Fix:** use the same type for both columns, e.g. fastapi-users' `GUID` or SQLAlchemy's `Uuid`.
   - **Lesson:** don't use dialect-specific types with a different database.

4. **Delete returns 500 instead of 403/404**
   - `except Exception` catches `HTTPException` too.
   - **Fix:** re-raise `HTTPException`, or narrow the `except`.
   - **Lesson:** broad exception handlers hide intended error responses, and leak internals through `detail=str(e)`.

5. **Upload can crash on unusual clients**
   - `file.content_type` or `file.filename` can be `None`, and calling `.startswith` or `splitext` on `None` raises an error.
   - The frontend now always sends a MIME type, but the backend should still validate it, because the API is the trust boundary.

6. **Frontend couldn't connect (`ConnectionRefusedError`)**
   - The backend wasn't running.
   - The frontend now shows a friendly "start the backend" message instead of a traceback.

7. **Docker: daemon not running, then `--env-file` rejected `KEY = value`**
   - Docker's env-file format is strict: no spaces around `=`, and quotes are kept as part of the value. python-dotenv is lenient, so the bug only appeared in Docker.

8. **Caption overlay covered the photo**
   - A fixed `fs-100` (100 px font) ImageKit text overlay was huge on small images.
   - Captions were moved to normal text under the media.

9. **Streamlit state quirks**
   - Messages disappeared after `st.rerun()`. Solved with "flash" messages stored in session state.
   - Changing the sidebar's selected page after it's drawn raises an error. Solved by queuing a `next_page` value and applying it before the widget is drawn.

### Known limitations (current code)
- Hardcoded JWT secret. Password-reset and verification tokens are printed to stdout.
- No password rules (`validate_password` isn't overridden).
- No file size or type limits on upload; anything that isn't a video is labelled "image".
- The synchronous ImageKit call blocks the async event loop.
- Feed: no pagination, loads every user, exposes all emails.
- `datetime.utcnow` (deprecated in 3.12) stores times without a timezone.
- SQLite: one writer at a time, and data is lost with the container.
- No tests, no logging or metrics, no rate limiting on login (brute-force risk).
- Docker: Uvicorn isn't supervised inside the container.
- Unused code: `PostCreate`/`PostResponse`, `URL_ENDPOINT`, the caption-overlay helpers in the frontend.

### What changes at scale
| Area | Now | At scale |
|---|---|---|
| Database | SQLite, `create_all` | PostgreSQL + Alembic migrations, connection pooling, index on `posts(created_at)` and `posts(user_id)` |
| Uploads | Through the API server, synchronous | Direct-to-ImageKit/S3 uploads with signed, short-lived tokens; a webhook or callback to confirm |
| Feed | Every post, every user | Cursor pagination, a join or `selectinload`, caching (Redis), perhaps fan-out to per-user timelines if a follow graph is added |
| Auth | One-hour HS256 JWT, hardcoded secret | Secret from a manager (Vault or AWS Secrets Manager), short access tokens plus refresh tokens, rate limiting on login |
| Processes | One container, background Uvicorn | Separate API and frontend services, several Uvicorn workers, a load balancer, health checks |
| Observability | `print` | Structured logs, request IDs, metrics (Prometheus), tracing |
| Media lifecycle | Orphans possible | Store `file_id`, delete on post delete, periodic cleanup job |

---

## 9. Anticipated Interview Questions (with answers)

**1. Walk me through what happens when a user uploads a photo.**
- The client sends `multipart/form-data` with the file, the caption and a bearer token.
- FastAPI validates the token through the `current_active_user` dependency and opens a per-request database session.
- The handler streams the file to a temp file and uploads it to ImageKit with a unique-name suffix.
- It inserts a `Post` row with the returned CDN URL and the owner's id from the token, then commits.
- The temp file is always removed in `finally`.

**2. Why store files in ImageKit rather than in the database or on disk?**
- Databases are inefficient at serving large files, and local disk doesn't survive container restarts or scale past one server.
- A CDN serves files from nearby edge servers and can resize them through the URL.
- The database keeps only small, queryable metadata.

**3. How does authentication work?**
- Register: fastapi-users hashes the password with Argon2.
- Login: credentials are sent as OAuth2 form data, and the server returns an HS256-signed JWT containing `sub` (user id), `aud` and a one-hour `exp`.
- Every protected request: the server checks the signature, audience and expiry, loads the user and checks that they're active. Any failure is 401.

**4. Authentication vs authorization: where is each in your code?**
- Authentication (who you are) is the `current_active_user` dependency.
- Authorization (what you're allowed to do) is the ownership check in `delete_post`: `post.user_id != user.id` → 403.

**5. Why JWTs instead of sessions? What's the downside?**
- JWTs are stateless: no session store, and easy for a separate client.
- The downside: you can't revoke one before it expires, so logout is client-side only, and a stolen token works for up to an hour.
- Fixes: short access tokens plus refresh tokens, or a denylist.

**6. Why Argon2?**
- It's memory-hard, which makes GPU brute-forcing expensive, and it's the current recommendation.
- Fast hashes like SHA-256 are wrong for passwords.
- pwdlib also upgrades old bcrypt hashes as users log in.

**7. Why is `expire_on_commit=False` set?**
- After a commit, SQLAlchemy normally expires attributes and reloads them on the next access.
- In async code that reload would be hidden I/O, which raises `MissingGreenlet`.
- Turning expiry off lets the endpoint return the post object after committing.

**8. Your feed runs two queries instead of using `post.user`. Why?**
- `post.user` would lazy-load one user per post: the N+1 problem.
- In async SQLAlchemy, implicit lazy loads aren't allowed at all.
- Two queries plus a dictionary is a fixed number of round trips.
- The better version is a join with pagination, but it requires fixing the UUID type mismatch first.

**9. What's the UUID mismatch?**
- `user.id` is stored as 36-character text with hyphens.
- `posts.user_id` uses a Postgres-specific type that stores 32 characters without hyphens on SQLite.
- Python comparisons work, SQL joins don't. I checked: a join across 4 posts matched 0. The fix is the same column type for both.

**10. Is your upload endpoint actually asynchronous?**
- Not fully. The ImageKit SDK call is synchronous inside `async def`, so it blocks the event loop and every other request waits during an upload.
- Fixes: the SDK's `AsyncImageKit` client, or `await run_in_threadpool(imagekit.files.upload, ...)`.
- Changing the endpoint to plain `def` would *not* work here, because it awaits `session.commit()` on an `AsyncSession`.

**11. What happens if ImageKit succeeds but the database write fails?**
- You get an orphaned file: stored and billed, but referenced by nothing. This actually happened during development.
- Fixes:
  - A compensating delete on failure.
  - Or record the post as pending before uploading.
  - And a cleanup job. Storing `file_id` is a prerequisite for any of them.

**12. Find the bug in your delete endpoint.**
- The `except Exception` also catches the 404 and 403 `HTTPException`s and turns them into 500s, and it leaks internal error text.
- Fix: re-raise `HTTPException` first, or type the path parameter as `uuid.UUID` and drop the try/except.

**13. Why SQLite, and how would you move to Postgres?**
- Zero setup for a prototype.
- Because I used SQLAlchemy, the switch is mostly the connection URL (`postgresql+asyncpg://`).
- I'd add Alembic migrations, since `create_all` can't change existing tables. That limitation already caused a missing-column bug.

**14. How would you paginate the feed?**
- A cursor on `(created_at, id)`: `WHERE (created_at, id) < (:c, :i) ORDER BY created_at DESC, id DESC LIMIT 20`, with an index, returning the next cursor.
- OFFSET gets slower on deep pages and shifts when new posts arrive.

**15. How do you keep secrets safe?**
- The ImageKit key comes from `.env` via python-dotenv. `.dockerignore` keeps it out of the image, and it's injected at runtime with `--env-file`.
- Weak spot to admit: the JWT secret is hardcoded in `users.py`. It should come from the environment or a secret manager, because anyone who has it can forge tokens for any user.

**16. Explain your Dockerfile choices.**
- A slim uv base image.
- Dependencies are installed from the lockfile in their own cached layer (`--locked` keeps builds reproducible), and only then is the code copied.
- Secrets and the local database are excluded.
- Both processes run in one container because the frontend calls `localhost:8000`. Uvicorn runs in the background and Streamlit is started with `exec`, so it gets stop signals.
- In production I'd split them into two compose services and supervise each one.

**17. Why Streamlit for the frontend?**
- The focus was the backend, and Streamlit gave a working UI in one Python file.
- Because the API is a clean REST contract with auto-generated docs, a React or mobile client could replace it without backend changes.

**18. How would you test this?**
- pytest with FastAPI's `TestClient` (or `httpx.AsyncClient`).
- A temporary SQLite database per test.
- Override `get_async_session` and the ImageKit dependency with fakes.
- Test the auth flows, upload, feed ordering, `is_owner`, and delete as owner and as non-owner (expect 403).
- Add a test that sends no `content_type`.

**19. What security issues would you fix first?**
1. Move the JWT secret to the environment.
2. Fix delete status codes and stop returning `str(e)` to clients.
3. Add upload size and type validation.
4. Stop returning other users' emails in the feed, and stop loading password hashes for it.
5. Rate-limit login.
6. Enforce password rules.
7. Delete media from ImageKit when a post is deleted.

**20. If this had 1 million users, what breaks first?**
1. SQLite allows one writer at a time, so move to Postgres.
2. The unpaginated feed, which loads every post and user on each request.
3. The blocking upload call and the API server carrying all upload bandwidth, so move to direct-to-storage signed uploads.
4. A single Uvicorn process, so run several workers behind a load balancer.

After that: caching the feed, background jobs for media cleanup, and observability.

---

### 60-second elevator pitch (practise out loud)
> "Simple Social is a small Instagram-style app I built to learn how a full web backend fits together. The API is FastAPI with async SQLAlchemy. Authentication uses fastapi-users, with Argon2-hashed passwords and one-hour JWTs. Uploaded photos and videos go to ImageKit, a CDN, and the database stores only metadata and URLs. Users can post, see a newest-first feed, and delete only their own posts, and that ownership is enforced on the server. The frontend is a Streamlit client that talks to the API over REST, and the whole thing is containerised with Docker and uv for reproducible builds. Along the way I hit real issues: schema drift, because `create_all` doesn't migrate tables; files orphaned when an upload succeeded but the database write failed; and a UUID storage mismatch between tables. Fixing those taught me why migrations, compensating actions and consistent types matter. Next I'd add Postgres with Alembic, pagination, async uploads and tests."
