import functools, http.server, sys
sys.path.insert(0, "/home/user/neuron/scripts")
from web_headers import security_headers
H = security_headers(api_origin="http://127.0.0.1:8000", issuer="http://127.0.0.1:8765", development=True)
class Handler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript"}
    def end_headers(self):
        for k, v in H.items():
            self.send_header(k, v)
        super().end_headers()
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer(("127.0.0.1", 8971), functools.partial(Handler, directory=sys.argv[1])).serve_forever()
