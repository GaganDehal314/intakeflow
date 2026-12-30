// Runs the Worker in Cloudflare's own runtime, in front of a stand-in and, with INTAKEFLOW_URL set, in front of a real IntakeFlow.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import http from "node:http";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { convertV4MiniflareOptions as options, Miniflare } from "miniflare";

const HOST = "intakeflow.someone.workers.dev";
const workers = [];
let server, front;

async function worker(address, bindings = { LOCAL_TEST: "1" }) {
  const mf = new Miniflare(options({
    modules: true, scriptPath: fileURLToPath(new URL("worker.js", import.meta.url)), compatibilityDate: "2026-12-17",
    bindings, serviceBindings: { APP: { external: { address, http: {} } } },
  }));
  workers.push(mf);
  return { mf, url: await mf.ready };
}

// Plain node requests: fetch() would not let a test choose the Host header.
function ask(base, path, { method = "GET", headers = {}, body } = {}) {
  return new Promise((ok, no) => {
    const r = http.request(new URL(path, base), { method, headers: { host: HOST, ...headers } }, (res) => {
      const parts = [];
      res.on("data", (d) => parts.push(d)).on("end", () => ok({ status: res.statusCode, headers: res.headers, body: Buffer.concat(parts) }));
    });
    r.on("error", no).end(body);
  });
}

before(async () => {
  server = http.createServer((req, res) => {
    if (req.url === "/auth/login") return res.writeHead(302, { location: "https://accounts.google.com/o?state=1", "set-cookie": ["a=1; HttpOnly", "b=2; Secure"] }).end();
    if (req.url === "/missing") return res.writeHead(404).end("no such page");
    const sum = createHash("sha256");
    let size = 0;
    req.on("data", (d) => { sum.update(d); size += d.length; });
    req.on("end", () => res.end(JSON.stringify({ method: req.method, url: req.url, headers: req.headers, size, sha: sum.digest("hex") })));
  });
  await new Promise((ok) => server.listen(0, "127.0.0.1", ok));
  front = (await worker(`127.0.0.1:${server.address().port}`)).url;
});
after(async () => { await Promise.all(workers.map((w) => w.dispose())); server.close(); });

test("address, query, host, cookies and origin arrive unchanged", async () => {
  const got = JSON.parse((await ask(front, "/api/jobs?q=a%20b&x=1", { headers: { cookie: "s=1", origin: `https://${HOST}`, "x-requested-with": "intakeflow" } })).body);
  assert.equal(got.url, "/api/jobs?q=a%20b&x=1");
  assert.equal(got.headers.host, HOST);
  assert.equal(got.headers.cookie, "s=1");
  assert.equal(got.headers.origin, `https://${HOST}`);
  assert.equal(got.headers["x-requested-with"], "intakeflow");
  assert.equal(got.headers["x-forwarded-proto"], "https");
});

test("the way to Google is left to the browser, with both cookies", async () => {
  const r = await ask(front, "/auth/login");
  assert.equal(r.status, 302);
  assert.equal(r.headers.location, "https://accounts.google.com/o?state=1");
  assert.deepEqual(r.headers["set-cookie"], ["a=1; HttpOnly", "b=2; Secure"]);
});

test("a 32 MB document arrives whole", async () => {
  const body = Buffer.alloc(32 * 1024 * 1024, "intakeflow");
  const got = JSON.parse((await ask(front, "/api/upload", { method: "POST", headers: { "content-length": body.length }, body })).body);
  assert.equal(got.method, "POST");
  assert.equal(got.size, body.length);
  assert.equal(got.headers["content-length"], String(body.length));
  assert.equal(got.sha, createHash("sha256").update(body).digest("hex"));
});

test("errors of IntakeFlow stay as they are", async () => {
  const r = await ask(front, "/missing");
  assert.equal(r.status, 404);
  assert.equal(r.body.toString(), "no such page");
});

test("no answer gives a plain page and not a stack trace", async () => {
  const closed = http.createServer();
  await new Promise((ok) => closed.listen(0, "127.0.0.1", ok));
  const { port } = closed.address();
  await new Promise((ok) => closed.close(ok));
  const { url } = await worker(`127.0.0.1:${port}`);
  const r = await ask(url, "/");
  assert.equal(r.status, 503);
  assert.equal(r.headers["cache-control"], "no-store");
  assert.match(r.body.toString(), /not answering/);
});

test("http is sent to https", async () => {
  const { url } = await worker(`127.0.0.1:${server.address().port}`, {});
  const r = await ask(url, "/x?y=1", { method: "POST" });
  assert.equal(r.status, 308);
  assert.equal(r.headers.location, `https://${HOST}/x?y=1`);
});

test("a real IntakeFlow", { skip: !process.env.INTAKEFLOW_URL && "INTAKEFLOW_URL is not set" }, async () => {
  const { url } = await worker(new URL(process.env.INTAKEFLOW_URL).host);
  assert.equal((await ask(url, "/health")).status, 200);
  assert.equal((await ask(url, "/")).status, 200);
  assert.equal((await ask(url, "/api/jobs")).status, 401);
});
