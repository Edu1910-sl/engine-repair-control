# Backend Django do Engine Repair Control (serviços "web" e "scheduler" do docker-compose).
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.txt requirements-postgres.txt ./
RUN pip install -r requirements-postgres.txt

COPY . .
# Arquivos estáticos com hash no nome (WhiteNoise). A chave abaixo só existe neste passo do build.
RUN DJANGO_DEBUG=false DJANGO_SECRET_KEY=somente-para-o-build python manage.py collectstatic --noinput \
    && useradd --system --uid 10001 --no-create-home erc

USER erc
EXPOSE 8000
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--access-logfile", "-"]
