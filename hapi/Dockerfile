FROM hapiproject/hapi:v8.12.0-2 AS hapi
FROM maven:3.9.12-eclipse-temurin-21 AS build
WORKDIR /build
COPY --from=hapi /app/main.war .
RUN jar xf main.war WEB-INF/lib
COPY src/*.java src/
RUN javac -proc:none -cp 'WEB-INF/lib/*' -d /classes src/*.java

FROM build AS demo-build
COPY --from=fixtures ImportResources.java .
RUN javac -proc:none -cp '/classes:WEB-INF/lib/*' -d /classes ImportResources.java

FROM hapi AS demo
COPY --from=demo-build /classes /app/extra-classes

FROM demo-build AS test-build
COPY test/*.java test/
RUN javac -proc:none -cp '/classes:WEB-INF/lib/*' -d /classes test/*.java

FROM hapi AS test
COPY --from=test-build /classes /app/extra-classes

FROM hapi
COPY --from=build /classes /app/extra-classes
