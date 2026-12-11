# The web application.
# Built from the repository root: docker build -f deploy/web.Dockerfile .
FROM node:24-slim AS build
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend ./
ENV NEXT_TELEMETRY_DISABLED=1
RUN npm run build && npm prune --omit=dev --no-audit --no-fund

FROM node:24-slim
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=3000
WORKDIR /app
COPY --from=build /app/node_modules ./node_modules
COPY --from=build /app/.next ./.next
COPY --from=build /app/package.json /app/next.config.ts /app/server.mjs /app/caller-address.mjs ./
# Not root: the image's own unprivileged user.
USER node
EXPOSE 3000
# server.mjs, not `next start`: only it knows the address a connection came from.
CMD ["node", "server.mjs"]
