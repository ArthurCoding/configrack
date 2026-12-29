"""Pilar 2: o front-end só fala com esta API; o banco só é acessado aqui no servidor."""
import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request
from pathlib import Path

from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.exc import TimeoutError as PoolTimeout

from . import auth, monitor, telemetry, topologies, users, soc
from .audit import audit, ip_of
from .db import AuditLog, engine, init_db
from .drivers import DRIVERS
from .models import Config, sanity
from .importer import parse_mikrotik
from .compare import compare_mikrotik
from .report import build_report
from .score import score
from .ratelimit import GENERATE_PER_MIN, check


@asynccontextmanager
async def lifespan(_):
    # DB_INIT=off: o usuário do banco não tem direito de DDL (deploy/db-hardening.sql); o dono cria o esquema antes.
    if os.environ.get("DB_INIT", "on") != "off":
        init_db()
    stop = asyncio.Event()
    if monitor.enabled():
        # shortcut: o laço roda em cada processo; com mais de uma réplica, só uma deve ter MONITOR=on.
        # Trocar por uma trava no banco quando houver réplicas.
        monitor._task = asyncio.create_task(monitor.loop(stop))
        await asyncio.sleep(0)  # deixa o laço começar antes de aceitar requisições
    yield
    if monitor._task:
        stop.set()
        await monitor._task
        monitor._task = None
    engine.dispose()  # fecha as conexões do pool ao desligar, em vez de deixá-las penduradas no banco


# /docs e /openapi.json ficam desligados: expõem o desenho da API sem login e a página de docs exige scripts de CDN
# que a política de conteúdo abaixo bloqueia. Para depurar em desenvolvimento, crie o app com docs_url="/docs".
app = FastAPI(title="ConfigRack API", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(PoolTimeout)
async def pool_exhausted(_request: Request, _exc: PoolTimeout):
    # Todas as conexões do pool ocupadas por mais de DB_POOL_TIMEOUT: recusa com 503 em vez de abrir conexão a mais.
    return JSONResponse(status_code=503, headers={"Retry-After": "5"},
                        content={"detail": "servidor ocupado, tente de novo em alguns segundos"})

STATIC = Path(__file__).parent / "static"
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
       "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["Content-Security-Policy"] = CSP
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = "no-store"  # topologias e telemetria não devem ficar em cache do navegador
    return resp

MAX_BODY = 256 * 1024  # uma topologia de 48 portas e 4094 VLANs cabe com folga


class LimitBody:
    """Limita o corpo pelo Content-Length E pelos bytes realmente lidos (corpo em chunked também conta, BUG-003).

    Passou do limite durante a leitura: responde 413, entrega "desconexão" para a aplicação parar de ler e descarta
    o que ela tentar responder depois (o FastAPI transformaria uma exceção na leitura em 400).
    """

    def __init__(self, app, max_body: int):
        self.app, self.max_body = app, max_body

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        size = dict(scope["headers"]).get(b"content-length")
        if size is not None and (not size.isdigit() or int(size) > self.max_body):
            return await self._reject(send)
        total, rejected = 0, False

        async def counted_receive():
            nonlocal total, rejected
            if rejected:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                total += len(message.get("body", b""))
                if total > self.max_body:
                    rejected = True
                    await self._reject(send)
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message):
            if not rejected:
                await send(message)

        await self.app(scope, counted_receive, guarded_send)

    @staticmethod
    async def _reject(send):
        await JSONResponse(status_code=413, content={"detail": "corpo da requisição grande demais ou inválido"})(
            {"type": "http"}, None, send)


app.add_middleware(LimitBody, max_body=MAX_BODY)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.include_router(auth.router)
app.include_router(telemetry.router)
app.include_router(monitor.router)
app.include_router(soc.router)
app.include_router(topologies.router)
app.include_router(users.router)


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/vendors", dependencies=[Depends(auth.require("viewer"))])
def vendors():
    return [d.META for d in DRIVERS.values()]


@app.post("/validate", dependencies=[Depends(auth.require("viewer"))])
def validate(cfg: Config):
    issues = sanity(cfg)
    return {"ok": not any(i["level"] == "error" for i in issues), "issues": issues}


@app.post("/score", dependencies=[Depends(auth.require("viewer"))])
def hardening_score(cfg: Config, vendor: str | None = Query(None, max_length=16)):
    """Score de hardening e relatório do auditor. Com `vendor`, avalia também o que aquele driver gera."""
    if vendor is not None and vendor not in DRIVERS:
        raise HTTPException(status_code=404, detail="Vendor sem driver")
    return score(cfg, vendor)


@app.post("/report", response_class=HTMLResponse)
def auditor_report(cfg: Config, request: Request, user=Depends(auth.require("viewer")), db=Depends(auth.get_db)):
    """Relatório do Auditor de Infraestrutura (HTML para baixar). Aceita topologia reprovada: auditá-la é o caso de uso."""
    check(db, request, "report", user.username, GENERATE_PER_MIN, user.username)
    html = build_report(cfg, user.username)
    audit(db, "report", user.username, ip_of(request), f"host={cfg.hostname} vlans={len(cfg.vlans)}")
    # hostname só tem letras, números e hífen (models.HOST): seguro no cabeçalho
    return HTMLResponse(html, headers={"Content-Disposition": f'attachment; filename="{cfg.hostname}-relatorio-auditor.html"'})


@app.post("/import/mikrotik")
def import_mikrotik(request: Request, text: str = Body(..., embed=True, max_length=MAX_BODY),
                    user=Depends(auth.require("viewer")), db=Depends(auth.get_db)):
    """Le o /export do RouterOS colado pelo usuario e devolve rascunho de topologia + recomendacoes. Nao guarda o texto."""
    check(db, request, "import", user.username, GENERATE_PER_MIN, user.username)
    try:
        out = parse_mikrotik(text)
    except (ValueError, IndexError):  # defesa extra: texto colado nunca vira erro 500
        raise HTTPException(422, "Não foi possível ler o export. Confira se é a saída de /export do RouterOS v7.") from None
    audit(db, "import", user.username, ip_of(request), f"mikrotik host={out['config']['hostname']} vlans={len(out['config']['vlans'])}")
    return out


@app.post("/compare/mikrotik")
def compare_with_running(cfg: Config, request: Request, text: str = Body(..., max_length=MAX_BODY),
                         user=Depends(auth.require("operator")), db=Depends(auth.get_db)):
    """Compara o /export em uso com o script que seria gerado. Nao conecta no equipamento e nao guarda o texto."""
    check(db, request, "generate", user.username, GENERATE_PER_MIN, user.username)
    errors = [i for i in sanity(cfg) if i["level"] == "error"]
    if errors:
        raise HTTPException(status_code=422, detail=errors)
    try:
        out = compare_mikrotik(cfg, text)
    except (ValueError, IndexError):  # mesma defesa do import: texto colado nunca vira erro 500
        raise HTTPException(422, "Não foi possível ler o export. Confira se é a saída de /export do RouterOS v7.") from None
    audit(db, "compare", user.username, ip_of(request), f"mikrotik host={cfg.hostname} conflitos={out['counts']['conflito']}")
    return out


@app.post("/generate/{vendor}", response_class=PlainTextResponse)
def generate_script(
    vendor: str, cfg: Config, request: Request,
    user=Depends(auth.require("operator")), db=Depends(auth.get_db),
):
    check(db, request, "generate", user.username, GENERATE_PER_MIN, user.username)
    driver = DRIVERS.get(vendor)
    if not driver:
        raise HTTPException(status_code=404, detail="Vendor sem driver")
    errors = [i for i in sanity(cfg) if i["level"] == "error"]
    if errors:  # nunca entrega script de config reprovada
        raise HTTPException(status_code=422, detail=errors)
    for field in driver.META.get("requires", []):  # campos que só este vendor exige (ex.: zone no PAN-OS)
        miss = [v.name for v in cfg.vlans if not getattr(v, field)]
        if miss:
            raise HTTPException(status_code=422, detail=[{"level": "error", "message": f"{driver.META['id']} exige '{field}' nas VLANs: {', '.join(miss)}"}])
    script = driver.generate(cfg)
    audit(db, "generate", user.username, ip_of(request), f"{driver.META['id']} host={cfg.hostname} vlans={len(cfg.vlans)}")
    return script  # ponytail: texto puro; drivers com saida XML/API (ex.: Sophos) vao precisar de media_type proprio


@app.get("/audit")
def read_audit(
    limit: int = Query(100, ge=1, le=500),
    _=Depends(auth.require("admin")), db=Depends(auth.get_db),
):
    rows = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit))
    return [
        {"id": r.id, "ts": r.ts.isoformat(), "event": r.event, "username": r.username, "ip": r.ip, "detail": r.detail}
        for r in rows
    ]

# Antes de expor fora da rede interna: proxy reverso com TLS na frente (modelo em deploy/nginx.conf).
