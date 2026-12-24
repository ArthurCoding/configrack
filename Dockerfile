# Imagem de entrega do ConfigRack (release). Gerada pelo CI em .github/workflows/release.yml.
# Roda como usuário sem privilégio, sem shell de login, com os dados em /dados (volume).
FROM python:3.13-slim

ARG VERSAO=dev
LABEL org.opencontainers.image.title="ConfigRack" \
      org.opencontainers.image.version="${VERSAO}" \
      org.opencontainers.image.source="https://github.com/ArthurCoding/netconfig-pro"

# FORWARDED_ALLOW_IPS: de quem o uvicorn aceita X-Forwarded-For. Padrão: ninguém além do próprio container.
# Atrás de nginx no host, o compose de entrega troca pelo gateway fixo da rede (ver entrega/LEIA-ME-ENTREGA.md).
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    NCP_VERSAO=${VERSAO} FORWARDED_ALLOW_IPS=127.0.0.1

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt \
 && useradd --system --uid 10001 --home-dir /nonexistent --shell /usr/sbin/nologin netconfig \
 && mkdir /dados && chown netconfig /dados

COPY app ./app

USER netconfig
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/', timeout=4)"

# 0.0.0.0 dentro do container; quem decide quem alcança é o mapeamento de porta (compose publica só em 127.0.0.1).
# --proxy-headers só vale para os endereços de FORWARDED_ALLOW_IPS.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
