# Production image for the UI: static files served by unprivileged nginx (port 8080).
# The ingress routes /api to the backend; the browser talks to the identity provider
# directly for login, so set these build arguments per environment:
#
#   docker build -f deploy/docker/frontend.prod.Dockerfile \
#     --build-arg VITE_ISSUER_URL=https://idp.example.com/am/oauth2/realms/root/realms/workforce \
#     --build-arg VITE_TOKEN_URL=https://idp.example.com/am/oauth2/realms/root/realms/workforce/access_token \
#     --build-arg VITE_CLIENT_ID=onboarding-ui -t onboarding-frontend:<version> .

FROM node:22-bookworm-slim AS build
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
ARG VITE_ISSUER_URL
ARG VITE_TOKEN_URL
ARG VITE_CLIENT_ID=onboarding-ui
ENV VITE_ISSUER_URL=$VITE_ISSUER_URL VITE_TOKEN_URL=$VITE_TOKEN_URL VITE_CLIENT_ID=$VITE_CLIENT_ID
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.27-alpine
# Apply Alpine security updates at build time (CI's image scan fails on fixable criticals),
# then drop back to the unprivileged nginx user.
USER root
RUN apk upgrade --no-cache
USER 101
COPY deploy/docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY deploy/docker/security-headers.conf /etc/nginx/snippets/security-headers.conf
COPY --from=build /src/dist /usr/share/nginx/html
EXPOSE 8080
