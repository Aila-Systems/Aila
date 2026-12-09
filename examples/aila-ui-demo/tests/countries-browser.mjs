import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createCountryDirectory } from "../assets/countries.mjs";

const seed = JSON.parse(await readFile(new URL("../assets/countries.json", import.meta.url), "utf8"));
const { instance } = await WebAssembly.instantiate(await readFile(process.argv[2]));
const directory = createCountryDirectory(seed, instance.exports);
const ids = (query) => directory.filter(query).map(({ id }) => id);
assert.equal(ids("").length, 16);
assert.deepEqual(ids("  яПОН  "), [3]);
assert.deepEqual(ids("jp"), [3]);
assert.deepEqual(ids("северная АМЕРИКА"), [4, 10]);
assert.deepEqual(ids("неизвестная страна"), []);
const draft = { id: 3, revision: 1, value: " Япония <демо> & тест " };
assert.equal(directory.save(draft, false).outcome, "cancelled");
assert.equal(directory.save({ ...draft, value: "　 " }, true).outcome, "invalid");
assert.equal(directory.save({ ...draft, value: "Япония\nДемо" }, true).outcome, "invalid");
assert.equal(directory.save({ ...draft, value: "\ud800" }, true).outcome, "invalid");
assert.equal(directory.save({ ...draft, value: "а".repeat(65) }, true).outcome, "invalid");
assert.equal(directory.save({ ...draft, id: 999 }, true).outcome, "missing");
assert.equal(directory.save({ ...draft, value: " Япония " }, true).outcome, "unchanged");
assert.deepEqual(directory.save(draft, true), {
    outcome: "saved", row: { id: 3, iso: "JP", name: "Япония <демо> & тест", region: "Азия", revision: 2 },
});
assert.equal(directory.save(draft, true).outcome, "conflict");
assert.deepEqual(ids("<демо>"), [3]);
assert.equal(directory.find(4).revision, 1);
assert.equal(instance.exports.countryReportZoom(125n), 125n);
assert.equal(instance.exports.countryReportZoom(110n), 0n);
console.log("PASS browser Wasm country filter, validation, cancel and revision-safe save");
