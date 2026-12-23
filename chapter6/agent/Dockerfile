FROM node:24-bookworm-slim

ENV NODE_ENV=production

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund

COPY src ./src

RUN mkdir -p /app/data && chown -R node:node /app

USER node

ENV AGENT_HOST=0.0.0.0 \
    AGENT_PORT=8080 \
    AGENT_DATA_DIR=/app/data

EXPOSE 8080

CMD ["node", "src/server.mjs"]
