import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { validateCard } from "./index.js";
const sample = JSON.parse(readFileSync(new URL("../../docs/cards/system.lena-card.json", import.meta.url)));
test("accept the shipped example", () => assert.equal(validateCard(sample), sample));
for (const [key, value] of Object.entries({
  title: "<script>", extra: true, kind: "exec", items: ["bad_metric"], accent: "unknown"
})) test("reject " + key, () => assert.throws(() => validateCard({...sample,card:{...sample.card,[key]:value}})));
for (const items of [[], ["x","x"], ["https://example.org"], ["a".repeat(111)]])
  test("invalid items " + JSON.stringify(items).slice(0,15), () =>
    assert.throws(() => validateCard({...sample,card:{...sample.card,kind:"note",items}})));
