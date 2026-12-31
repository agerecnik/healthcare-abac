from http.client import IncompleteRead


def read_body(response):
    limit = 64 * 1024 * 1024
    expected = response.length
    data = response.read(limit + 1)
    if len(data) > limit or (expected is not None and len(data) != expected):
        raise IncompleteRead(b"")
    if response.headers.get_content_maintype() == "multipart":
        boundary = response.headers.get_boundary()
        if not boundary or not data.rstrip().endswith(b"--" + boundary.encode("ascii") + b"--"):
            raise IncompleteRead(b"")
    return data
