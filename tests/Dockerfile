FROM busybox:1.37.0-uclibc AS shell
FROM orthancteam/orthanc:26.11.1
COPY --from=shell /bin/busybox /client/busybox
WORKDIR /client
RUN python3 -m pip install --no-cache-dir --target=/client pydicom==3.0.1
COPY . .
ENTRYPOINT ["python3", "-u"]
CMD ["demo.py"]
