# --- Étape 1 : installation des dépendances (npm n'est présent QUE dans cette étape) ---
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=dev

# --- Étape 2 : image d'exécution minimale (phase 7) ---
# npm, npx, corepack et yarn sont fournis par l'image de base mais inutiles à l'exécution :
# ils portaient 1 CRITICAL + 41 HIGH (cross-spawn, tar...). On les supprime.
FROM node:22-alpine

ENV NODE_ENV=production
# Version injectée au build (docker build --build-arg APP_VERSION=x.y.z), lue par l'application
ARG APP_VERSION=1.0.0
ENV APP_VERSION=${APP_VERSION}

RUN apk upgrade --no-cache  && rm -rf /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/corepack            /usr/local/bin/npm /usr/local/bin/npx /usr/local/bin/corepack            /usr/local/bin/yarn /usr/local/bin/yarnpkg /opt/yarn-*

WORKDIR /app
COPY --from=build /app/node_modules ./node_modules
COPY package.json ./
COPY src ./src
COPY public ./public
# Utilisateur non-root 'node' (UID 1000), sous forme numérique pour runAsNonRoot
USER 1000

EXPOSE 3000
CMD ["node", "src/index.js"]
