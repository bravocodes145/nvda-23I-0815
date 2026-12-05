import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from src.config import Config
from src.runtime import Agent


def create_app(config=None):
    @asynccontextmanager
    async def lifespan(app):
        app.state.agent = Agent(config or Config.env())
        agent = app.state.agent
        thread = None
        if agent.c.mode == "replay":
            thread = threading.Thread(target=agent.run, daemon=True)
            thread.start()
        yield
        agent.stop.set()
        if thread:
            thread.join(timeout=10)
        agent.close()

    app = FastAPI(title="NVDA Market Intelligence", version="1.0.0", lifespan=lifespan)

    @app.get("/health")
    def health():
        return {"status": "ok", "roll_no": app.state.agent.c.roll}

    @app.get("/ready")
    def ready():
        a = app.state.agent
        ready = bool(a.model) and a.state_path.exists()
        return JSONResponse({"ready": ready, "model_version": a.model[1]["model_version"] if a.model else None}, status_code=200 if ready else 503)

    @app.get("/prediction/latest")
    def latest():
        payload = app.state.agent.s["latest"]
        return JSONResponse(payload if payload else {"detail": "No prediction attempted"}, status_code=200 if payload else 404)

    @app.get("/agent/status")
    def status():
        return app.state.agent.status()

    @app.get("/metrics")
    def metrics():
        return Response(generate_latest(app.state.agent.registry), media_type=CONTENT_TYPE_LATEST)

    return app


app = create_app()
