FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt /tmp/resolveai-requirements.txt
RUN python -m pip install --no-cache-dir -r /tmp/resolveai-requirements.txt \
    && groupadd --gid 10001 resolveai \
    && useradd --uid 10001 --gid 10001 --no-create-home resolveai \
    && mkdir -p /var/log/resolveai \
    && chown resolveai:resolveai /var/log/resolveai

COPY __init__.py banco.py telemetria.py erp.py observador.py /app/laboratorio/
USER resolveai

CMD ["python", "-m", "uvicorn", "laboratorio.erp:criar_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
