FROM hapiproject/hapi:v8.12.0-2 AS hapi
FROM maven:3.9.12-eclipse-temurin-21 AS build
WORKDIR /build
COPY --from=hapi /app/main.war .
RUN jar xf main.war WEB-INF/lib
COPY *.java .
RUN javac -proc:none -cp 'WEB-INF/lib/*' -d /classes *.java

FROM hapi
COPY --from=build /classes /app/extra-classes
