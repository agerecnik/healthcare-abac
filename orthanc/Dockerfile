FROM node:22.22.3-bookworm-slim AS build
RUN apt-get update && apt-get install -y --no-install-recommends gcc=4:12.2.0-3 libc6-dev orthanc-dev=1.10.1+dfsg-2+deb12u1
COPY src/query.c /
RUN gcc -O2 -shared -fPIC -o /query.so /query.c

FROM orthancteam/orthanc:26.11.1
WORKDIR /plugin
COPY --from=build /query.so .
COPY src/*.py orthanc.json ./
ENV PYTHONPATH=/plugin
ENTRYPOINT ["/usr/local/bin/Orthanc", "--logfile=/dev/null", "/plugin/orthanc.json"]
