# --- Étape 1 : installation des dépendances (pip n'est présent QUE dans cette étape) ---
FROM python:3.12-alpine AS build
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

# --- Étape 2 : image d'exécution minimale (phase 7) ---
# Alpine au lieu de Debian slim : bien moins de paquets système, donc moins de vulnérabilités
# (56 HIGH non corrigeables mesurées sur debian slim : util-linux, login, mount...).
FROM python:3.12-alpine

ENV PYTHONDONTWRITEBYTECODE=1     PYTHONUNBUFFERED=1

# Version injectée au build (docker build --build-arg APP_VERSION=x.y.z), lue par l'application
ARG APP_VERSION=1.0.0
ENV APP_VERSION=${APP_VERSION}

# Correctifs système + suppression de pip (inutile à l'exécution = surface d'attaque en moins)
RUN apk upgrade --no-cache  && python -m pip uninstall -y pip  && rm -rf /usr/local/lib/python3.12/ensurepip

WORKDIR /app
COPY --from=build /install /usr/local
COPY app ./app

# Utilisateur non-root avec UID numérique (requis par runAsNonRoot)
RUN adduser -D -H -u 10001 -s /sbin/nologin appuser
USER 10001

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
