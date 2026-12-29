import io
import unittest
from http.client import HTTPResponse, IncompleteRead

from responses import read_body


class NativeResponse(unittest.TestCase):
    def read(self, data, length):
        body = io.BytesIO(b"HTTP/1.1 200 OK\r\nContent-Type: multipart/related; boundary=example\r\n"
                          + f"Content-Length: {length}\r\n\r\n".encode() + data)
        class Socket:
            def makefile(self, mode):
                return body

        response = HTTPResponse(Socket())
        response.begin()
        return read_body(response)

    def test_incomplete_retrieval(self):
        data = b"--example\r\n"
        with self.assertRaises(IncompleteRead):
            self.read(data, 100)
        with self.assertRaises(IncompleteRead):
            self.read(data, len(data))
        data += b"Content-Type: application/dicom\r\n\r\nDICM\r\n--example--\r\n"
        self.assertEqual(self.read(data, len(data)), data)
