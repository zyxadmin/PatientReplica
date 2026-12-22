# Build from the repository root to check the generated client against the shared contract.
FROM node:24-bookworm-slim@sha256:115c0283a4266dd3efe6c0cd3841738842d8fd66fb8b4fd2eebbaee2ff7d27b8 AS build
WORKDIR /src/apps/admin-web
COPY apps/admin-web/package.json apps/admin-web/pnpm-lock.yaml apps/admin-web/pnpm-workspace.yaml ./
RUN npm install --global "$(node -p 'require("./package.json").packageManager')" --no-audit --no-fund \
    && pnpm install --frozen-lockfile
COPY packages/contracts/admin-api/openapi.json /src/packages/contracts/admin-api/openapi.json
COPY apps/admin-web/index.html apps/admin-web/tsconfig.json apps/admin-web/vite.config.ts ./
COPY apps/admin-web/src ./src
ARG VITE_ODS_RETRY_FAILED_ROWS=false
ARG VITE_ODS_RESCAN=false
ARG VITE_ODS_VOID_FILE=false
ARG VITE_ODS_VOID_BATCH=false
RUN pnpm api:generate && pnpm api:check && pnpm typecheck && pnpm build

FROM nginx:stable-alpine@sha256:83cc137be6094da4a311e2882a048eb15d463ff06250f4c05dd611d27468bdce
COPY apps/admin-web/nginx.conf /etc/nginx/nginx.conf
COPY --from=build /src/apps/admin-web/dist/ /site/
USER nginx
ENTRYPOINT ["nginx", "-g", "daemon off;"]
