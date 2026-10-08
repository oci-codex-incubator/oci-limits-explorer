FROM python:3.12-slim

ARG OCI_LIMITS_BUILD_VERSION=dev
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OCI_LIMITS_RESOURCE_PRINCIPAL=true \
    OCI_LIMITS_BUILD_VERSION=${OCI_LIMITS_BUILD_VERSION} \
    OCI_LIMITS_PORT=8000 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN pip install --no-cache-dir uv && uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev

USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --retries=3 \
    CMD python -c "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/health', timeout=2)"
CMD ["uvicorn", "oci_limits.app:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
