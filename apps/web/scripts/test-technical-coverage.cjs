const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const Module = require("node:module");
const ts = require("typescript");

function load(name) {
  const file = path.resolve(__dirname, "../src/lib", name + ".ts");
  const mod = new Module(file);
  mod.paths = module.paths;
  const js = ts.transpileModule(fs.readFileSync(file, "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  mod._compile(js, file);
  return mod.exports;
}

async function main() {
  const { api } = load("api");
  const { proxy } = load("proxy");
  const route = "/screener/technical-coverage";
  const search = "?session=2026-12-04";
  global.window = {};
  global.fetch = async (url, init) => {
    assert.equal(url, "/backend" + route + search);
    assert.equal(init.headers.has("X-Market-Release"), false);
    return Response.json(null);
  };
  assert.equal(await api(route + search), null);

  const request = {
    method: "GET",
    headers: new Headers(),
    nextUrl: new URL("http://localhost/backend" + route + search),
    cookies: { get: () => ({ value: "fixture-session" }) },
  };
  const parts = route.slice(1).split("/");
  let calls = 0;
  global.fetch = async (url, init) => {
    calls++;
    assert.equal(url.pathname + url.search, route + search);
    assert.equal(init.headers.get("cookie"), "stock_agents_session=fixture-session");
    return Response.json(null);
  };
  assert.equal((await proxy(request, parts)).status, 200);
  assert.equal((await proxy({ ...request, method: "POST" }, parts)).status, 404);
  assert.equal((await proxy(request, [...parts, "extra"])).status, 404);
  assert.equal(calls, 1);
  console.log("Coverage reads use the authenticated proxy without a market-release pin.");
}
main().catch(error => { console.error(error); process.exitCode = 1; });
