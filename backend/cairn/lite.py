"""Single-process mode: API, simulator and UI on one port, no containers. Run with `make lite`."""
from __future__ import annotations

import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
from dotenv import load_dotenv

from .config import ENV_FILE  # noqa: E402

if ENV_FILE: load_dotenv(ENV_FILE)  # the simulator reads the same file as the API
os.environ.setdefault("CAIRN_LIVE_HOST", "1")      # real, read-only; set to 0 to switch off
os.environ.setdefault("CAIRN_GITHUB_REPO", "auto")  # this checkout's own GitHub remote, when it has one
sys.path.insert(0, str(ROOT / "data_sim"))

from fastapi import FastAPI  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from cairn_sim import app as sim  # noqa: E402

from .api import app as api  # noqa: E402


@asynccontextmanager
async def lifespan(_: FastAPI):
    task = await sim.startup()  # seed first, so the first detector pass has data
    async with api.router.lifespan_context(api): yield
    task.cancel()


class NoCacheStatic(StaticFiles):
    async def get_response(self, path, scope):
        r = await super().get_response(path, scope)
        r.headers["Cache-Control"] = "no-cache"
        return r


app = FastAPI(lifespan=lifespan, docs_url=None, openapi_url=None)
app.mount("/sim", sim.app)
app.mount("/ui", NoCacheStatic(directory=ROOT / "frontend", html=True))


@app.get("/")
def home():
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/ui/")


app.mount("/", api)
