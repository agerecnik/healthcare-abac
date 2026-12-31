FROM orthancteam/orthanc:26.11.1 AS ts
WORKDIR /build
COPY abac-service/src/ src/
COPY experiments/refusals/diagnostics.ts src/
COPY experiments/refusals/abac.py .
RUN python3 abac.py

FROM node:22.22.3-bookworm-slim AS abac
WORKDIR /app
COPY abac-service/package*.json ./
RUN npm ci --no-audit --no-fund
COPY abac-service/tsconfig.json ./
COPY --from=ts /build/src src
RUN npm run build
USER node
CMD ["node", "dist/main.js"]

FROM hapiproject/hapi:v8.12.0-2 AS hapi
FROM maven:3.9.12-eclipse-temurin-21 AS libs
WORKDIR /build
COPY --from=hapi /app/main.war .
RUN jar xf main.war WEB-INF/lib

FROM orthancteam/orthanc:26.11.1 AS java
WORKDIR /build
COPY hapi/*.java hapi/test/*.java experiments/refusals/ReadTrace.java experiments/refusals/hapi.py ./
RUN python3 hapi.py

FROM libs AS build
COPY --from=java /build/*.java ./
RUN javac -proc:none -cp 'WEB-INF/lib/*' -d /classes *.java

FROM hapi AS test
COPY --from=build /classes /app/extra-classes
