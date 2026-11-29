import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import settings
from app.core.scheduler import background_tasks
from app.core.security import MIN_SECRET_KEY_LENGTH

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
# httpx пишет в INFO каждый запрос вместе с URL, а в URL Telegram Bot API
# есть токен бота — такие строки не должны попадать в логи
for noisy in ("httpx", "httpcore"):
    logging.getLogger(noisy).setLevel(logging.WARNING)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if len(settings.SECRET_KEY) < MIN_SECRET_KEY_LENGTH:
        logger.warning(
            "SECRET_KEY is shorter than %s characters: tokens can be brute-forced. "
            'Generate one with: python -c "import secrets; print(secrets.token_urlsafe(48))"',
            MIN_SECRET_KEY_LENGTH,
        )

    await background_tasks.start()
    try:
        yield
    finally:
        await background_tasks.stop()


app = FastAPI(
    title="Allergy Tracker API",
    description="Backend API for personal allergy symptom monitoring and ASIT tracking.",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.BACKEND_CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix="/api/v1")


@app.get("/")
def read_root():
    return {
        "message": "Allergy Tracker API is running",
        "status": "ok",
    }