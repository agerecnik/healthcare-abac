FROM orthancteam/orthanc:26.11.1 AS client
WORKDIR /client
RUN python3 -m pip install --no-cache-dir --target=/client pydicom==3.0.1
COPY client.py demo.py fixtures.py seed.py ./
COPY --from=initialization deployment.py .
ENTRYPOINT ["python3", "-u"]
CMD ["demo.py"]

FROM client AS setup
COPY --from=initialization initialize.py .
COPY setup.py .
CMD ["setup.py"]

FROM busybox:1.37.0-uclibc AS shell
FROM setup AS test
COPY --from=shell /bin/busybox /client/busybox
COPY --from=suite *.py *.sapl ./
COPY --from=suite policies policies/

FROM client AS demo
