FROM node:22.22.3-bookworm-slim
WORKDIR /app
COPY package*.json ./
RUN npm ci --no-audit --no-fund
COPY tsconfig.json ./
COPY src src
RUN npm run build
USER node
CMD ["node", "dist/main.js"]
