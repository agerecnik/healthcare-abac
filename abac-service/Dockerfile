FROM node:22.22.3-bookworm-slim AS base
WORKDIR /app
COPY package*.json ./
RUN npm ci --no-audit --no-fund
COPY tsconfig.json ./
COPY src/*.ts src/

FROM base AS test
COPY tsconfig.test.json ./
COPY test/*.ts test/
RUN mkdir dist && chown node dist
USER node
CMD ["npm", "test"]

FROM base
RUN npm run build
USER node
CMD ["node", "dist/main.js"]
