const metrics = new Set(["cpu", "ram", "disk", "clock", "model", "open_tasks", "completed_tasks", "notes"]);
const plain = s => typeof s === "string" && s.trim() && [...s].length <= 110 &&
  !/[<>\x00-\x1f]|:\/\/|javascript:|data:/i.test(s);
const keys = (v, expected) => v && typeof v === "object" && !Array.isArray(v) &&
  Object.keys(v).length === expected.length && expected.every(k => Object.hasOwn(v, k));

/** Returns the validated version-1 document or throws TypeError. No I/O. */
export function validateCard(doc) {
  if (!keys(doc, ["version", "card"]) || doc.version !== 1 ||
      !keys(doc.card, ["title", "accent", "kind", "items"]))
    throw new TypeError("Expected a version 1 Lena card");
  const {title, accent, kind, items} = doc.card;
  if (!plain(title) || [...title].length > 48) throw new TypeError("Invalid title");
  if (!["violet", "mint", "blue", "amber"].includes(accent) ||
      !["metrics", "checklist", "counters", "note"].includes(kind))
    throw new TypeError("Unsupported card kind or accent");
  if (!Array.isArray(items) || !items.length || items.length > 6 ||
      new Set(items).size !== items.length ||
      !Array.from(items).every(s => plain(s) && (kind !== "metrics" || metrics.has(s))))
    throw new TypeError("Expected 1–6 unique, supported plain text rows");
  return doc;
}
