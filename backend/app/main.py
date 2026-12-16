import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import metrics
from app.audit import AuditLog
from app.config import get_settings
from app.ratelimit import FailureLimiter
from app.routes import api, terminal
from app.runtime.base import BadRequest, Conflict, NotFound

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def build_runtime(settings):
    if settings.RUNTIME == "demo":
        from app.runtime.demo import DemoRuntime

        return DemoRuntime()
    from app.runtime.docker_runtime import DockerRuntime

    return DockerRuntime(publish_host=settings.PUBLISH_HOST, stats_interval=settings.STATS_INTERVAL)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    app.state.audit = AuditLog(settings.AUDIT_LOG_PATH)
    app.state.auth_limiter = FailureLimiter(settings.AUTH_MAX_FAILURES, settings.AUTH_FAILURE_WINDOW)
    app.state.runtime = build_runtime(settings)
    app.state.runtime.start()
    metrics.prime()
    logger.info("runtime: %s", app.state.runtime.name)
    yield
    app.state.runtime.close()


# No OpenAPI schema or docs pages: they would be the only API routes without a token.
app = FastAPI(title="Remote Desktop API", version="1.0.0", lifespan=lifespan, openapi_url=None)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().ALLOWED_ORIGINS,
    allow_methods=["*"],
    allow_headers=["Authorization", "Content-Type"],
)

for exc_type, code in ((NotFound, 404), (Conflict, 409), (BadRequest, 400)):
    def handler(request: Request, exc: Exception, code: int = code):
        return JSONResponse(status_code=code, content={"detail": str(exc)})

    app.add_exception_handler(exc_type, handler)


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError):
    # FastAPI's default body repeats the rejected input, which can hold env values.
    detail = "; ".join(f"{e['loc'][-1] if e['loc'] else 'request'}: {e['msg']}" for e in exc.errors())
    return JSONResponse(status_code=422, content={"detail": detail})


app.include_router(api.router)
app.include_router(terminal.router)


@app.get("/health")
async def health():
    return {"status": "ok"}
