// Runs the compiled UI tests with Node's own test runner (`npm test`). The package is an ES module
// package, so the CommonJS test build gets its own package.json first.
const { writeFileSync, readdirSync } = require("node:fs");
const { join } = require("node:path");
const { spawnSync } = require("node:child_process");

const build = join(__dirname, "..", "test-build");
writeFileSync(join(build, "package.json"), '{"type": "commonjs"}\n');
const dir = join(build, "test");
const files = readdirSync(dir).filter(f => f.endsWith(".test.js")).map(f => join(dir, f));
const r = spawnSync(process.execPath, ["--test", ...files], { stdio: "inherit" });
process.exit(r.status ?? 1);
