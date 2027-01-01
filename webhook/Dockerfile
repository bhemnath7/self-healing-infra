FROM python:3.13-slim AS base
ARG HOST_UID=1000
ARG HOST_GID=1000
RUN apt-get update \
 && apt-get install -y --no-install-recommends openssh-client \
 && rm -rf /var/lib/apt/lists/*
# Same user ID as the host user, so the 0600 secret files stay readable
# without running as root or loosening their permissions.
RUN groupadd --gid "$HOST_GID" --non-unique app \
 && useradd --uid "$HOST_UID" --gid "$HOST_GID" --non-unique --create-home app
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
COPY app ./app

FROM base AS test
RUN pip install --no-cache-dir pytest
COPY tests ./tests
USER app
CMD ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"]

FROM base AS runtime
USER app
# One process only: cooldown and duplicate tracking are held in memory.
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "1", "--threads", "4", "--worker-tmp-dir", "/tmp", "--no-control-socket", "app.server:create_app()"]
