import http from "node:http"; import fs from "node:fs"; import path from "node:path";
const headers = JSON.parse(fs.readFileSync("headers.json")).headers;
const types = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css" };
http.createServer((req, res) => {
  if (req.method === "POST" && req.url === "/csp") { let b = ""; req.on("data", (d) => (b += d)); req.on("end", () => { fs.appendFileSync("csp-reports.log", b + "\n"); res.end(); }); return; }
  // Only files inside dist/: a path that resolves outside it (`/../x`) is not found.
  const root = path.resolve("dist");
  const p = path.resolve(root, "." + (req.url === "/" ? "/index.html" : req.url.split("?")[0]));
  if (!p.startsWith(root + path.sep) || !fs.existsSync(p)) { res.writeHead(404); return res.end(); }
  res.writeHead(200, { ...headers, "Content-Type": types[path.extname(p)] ?? "application/octet-stream" });
  fs.createReadStream(p).pipe(res);
}).listen(5199, "127.0.0.1", () => console.log("serving"));
