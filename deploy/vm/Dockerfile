# The service image for deploy/vm (M2.7): the API, the built UI and the worker's judge
# (M4.1: DeepEval, the CLI's --judge, from requirements-judge.txt) and the worker's Langfuse
# export (backlog B3: requirements-langfuse.txt, owner approval 2026-12-26), nothing else.
# Build context is the repository root (see docker-compose.yml); .dockerignore there is an
# allow-list, so env files, reports and the private PDF never enter the image.

FROM node:24.18.0-bookworm-slim AS web
WORKDIR /src/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
# vite only: CI type-checks, and the e2e specs it would include need reports/.
RUN npx vite build

FROM python:3.13.3-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements-service.txt requirements-judge.txt requirements-langfuse.txt ./
RUN pip install -r requirements-service.txt -r requirements-judge.txt -r requirements-langfuse.txt
COPY evalsuite/ evalsuite/
COPY evalservice/ evalservice/
COPY --from=web /src/web/dist/ web/dist/
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin evals
USER 10001
EXPOSE 8001
# The service answers only to its own host name (SR-2), so the check sends it.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD ["python", "-c", "import os, urllib.parse as p, urllib.request as r; host = p.urlparse(os.environ.get('EVALS_PUBLIC_URL', 'http://127.0.0.1')).hostname; r.urlopen(r.Request('http://127.0.0.1:8001/api/v1/health', headers={'Host': host}), timeout=4)"]
CMD ["python", "-m", "evalservice", "serve", "--host", "0.0.0.0", "--port", "8001", "--web", "/app/web/dist"]
