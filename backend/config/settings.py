"""Configuração do Django do Engine Repair Control.

Tudo o que muda entre ambientes vem de variáveis de ambiente (veja `.env.example`
na raiz do repositório). Sem nenhuma variável, o projeto sobe em modo de
desenvolvimento com SQLite em `backend/db.sqlite3`.
"""

from __future__ import annotations

import os
import warnings
from pathlib import Path
from urllib.parse import unquote, urlparse

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "on", "sim"}


def env_list(name: str, default: str) -> list[str]:
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


def database_from_url(url: str) -> dict:
    """Converte DATABASE_URL em settings.DATABASES["default"].

    Formatos aceitos:
      sqlite:///db.sqlite3            (caminho relativo a backend/)
      sqlite:////caminho/absoluto.db
      postgres://usuario:senha@host:5432/banco   (ou postgresql://)
    """
    parsed = urlparse(url)
    if parsed.scheme == "sqlite":
        raw = unquote(parsed.path)
        name = raw[1:] if raw.startswith("/") else raw
        path = Path(name)
        return {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": path if path.is_absolute() else BASE_DIR / path,
            "OPTIONS": {
                # IMMEDIATE: a transação já nasce com trava de escrita, então dois
                # comandos simultâneos nunca leem a mesma versão para depois gravar.
                "transaction_mode": "IMMEDIATE",
                "timeout": 20,
                "init_command": "PRAGMA journal_mode=WAL;PRAGMA synchronous=NORMAL",
            },
        }
    if parsed.scheme in {"postgres", "postgresql"}:
        return {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": unquote(parsed.path.lstrip("/")),
            "USER": unquote(parsed.username or ""),
            "PASSWORD": unquote(parsed.password or ""),
            "HOST": parsed.hostname or "localhost",
            "PORT": str(parsed.port or 5432),
            "CONN_MAX_AGE": 60,
            "CONN_HEALTH_CHECKS": True,
        }
    raise ImproperlyConfigured(f"DATABASE_URL com esquema não suportado: {parsed.scheme!r}")


# --- Segurança --------------------------------------------------------------
DEBUG = env_bool("DJANGO_DEBUG", True)
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("Defina DJANGO_SECRET_KEY quando DJANGO_DEBUG=false.")
    SECRET_KEY = "dev-only-insecure-key-troque-em-producao"

ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1],testserver")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS", "")
SESSION_COOKIE_SECURE = env_bool("DJANGO_SECURE_COOKIES", False)
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
# Atrás de um proxy HTTPS (nginx, Traefik, PaaS): DJANGO_BEHIND_HTTPS_PROXY=true.
if env_bool("DJANGO_BEHIND_HTTPS_PROXY", False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env_bool("DJANGO_SSL_REDIRECT", False)
SECURE_HSTS_SECONDS = int(os.environ.get("DJANGO_HSTS_SECONDS", "0"))
# Respostas de erro de CSRF em JSON para a API (e página amigável para o resto).
CSRF_FAILURE_VIEW = "repair.views.csrf_failure"

# --- Aplicações -------------------------------------------------------------
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "repair",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "repair.middleware.SecurityHeadersMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "repair.context_processors.app_context",
            ],
        },
    },
]

# --- Banco de dados ---------------------------------------------------------
DATABASES = {"default": database_from_url(os.environ.get("DATABASE_URL") or "sqlite:///db.sqlite3")}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Autenticação -----------------------------------------------------------
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
]
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "repair:panel"
LOGOUT_REDIRECT_URL = "repair:panel"

# --- Idioma e fuso ----------------------------------------------------------
LANGUAGE_CODE = "pt-br"
TIME_ZONE = os.environ.get("TIME_ZONE", "America/Sao_Paulo")
USE_I18N = True
USE_TZ = True

# --- Arquivos estáticos -----------------------------------------------------
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
# Antes do collectstatic a pasta não existe e o WhiteNoise avisa a cada processo:
# normal em desenvolvimento e nos testes (em DEBUG os arquivos vêm direto dos apps).
warnings.filterwarnings("ignore", message=r"No directory at: .*staticfiles")
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if DEBUG
            else "whitenoise.storage.CompressedManifestStaticFilesStorage"
        )
    },
}

# --- Engine Repair Control --------------------------------------------------
# Token das integrações de chão de fábrica (simulador Java, sistemas de qualidade).
# Vazio = endpoints /api/v1/integration/* desligados.
ERC_INTEGRATION_TOKEN = os.environ.get("ERC_INTEGRATION_TOKEN", "")
# Leitura do painel e do histórico sem login (comandos sempre exigem login).
ERC_PUBLIC_READ = env_bool("ERC_PUBLIC_READ", True)
# Chegada automática à mecânica: ON, DRY_RUN ou OFF.
ERC_AUTO_ARRIVAL_MODE = os.environ.get("ERC_AUTO_ARRIVAL_MODE", "ON").strip().upper()
# Só visitas abertas a partir deste instante entram na automação ("AAAA-MM-DD HH:MM:SS",
# fuso da planta, ou ISO 8601 com fuso). Vazio = todas.
ERC_AUTO_ARRIVAL_SINCE = os.environ.get("ERC_AUTO_ARRIVAL_SINCE", "").strip()
# Modo demonstração: mostra na tela de login os usuários criados por `seed_demo`.
ERC_DEMO_MODE = env_bool("ERC_DEMO_MODE", False)
# Arquivo de catálogo (origens, tipos de motor, regras de previsão).
ERC_CATALOG_PATH = Path(os.environ.get("ERC_CATALOG_PATH", BASE_DIR / "repair" / "data" / "catalog.json"))

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "simple": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "simple"},
    },
    "loggers": {
        "repair": {"handlers": ["console"], "level": os.environ.get("ERC_LOG_LEVEL", "INFO")},
    },
}
