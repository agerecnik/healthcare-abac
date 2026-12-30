FROM hapiproject/hapi:v8.12.0-2 AS hapi
FROM maven:3.9.12-eclipse-temurin-21 AS libs
WORKDIR /build
COPY --from=hapi /app/main.war .
RUN jar xf main.war WEB-INF/lib && ls WEB-INF/lib | grep -Ei 'tomcat|jetty|hikari|spring-boot|undertow'

FROM orthancteam/orthanc:26.11.1 AS sources
WORKDIR /build
COPY hapi/*.java hapi/test/*.java experiments/phase6a/Phase6.java experiments/phase6a/instrument.py ./
ARG PHASE=6a
RUN python3 instrument.py "$PHASE"

FROM libs AS build
COPY --from=sources /build/*.java ./
RUN javac -proc:none -cp 'WEB-INF/lib/*' -d /classes *.java

FROM hapi AS test
COPY --from=build /classes /app/extra-classes
