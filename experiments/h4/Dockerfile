FROM hapiproject/hapi:v8.12.0-2 AS hapi
FROM maven:3.9.12-eclipse-temurin-21 AS build
WORKDIR /build
COPY --from=hapi /app/main.war .
RUN jar xf main.war WEB-INF/lib && test -f WEB-INF/lib/hapi-fhir-jpaserver-base-8.12.0.jar
COPY hapi/Authorization.java hapi/Changes.java hapi/Storage.java hapi/Health.java ./
COPY experiments/h4/*.java ./
RUN javac -proc:none -cp 'WEB-INF/lib/*' -d /classes *.java && jar cf /h4.jar -C /classes .

FROM hapi AS test
COPY --from=build /h4.jar /app/extra-classes/h4.jar
