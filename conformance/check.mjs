// Checks the BTE 0.2 vectors with plain JavaScript, to show that the hash needs no battwin.
// Usage: node conformance/check.mjs
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

const { valid } = JSON.parse(readFileSync(new URL("hash-vectors.json", import.meta.url), "utf8"));

// RFC 8785: JSON.stringify already writes numbers and text as it asks, and sort() compares
// UTF-16 code units.
function canonical(value) {
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  const members = Object.keys(value).sort();
  return `{${members.map((key) => `${JSON.stringify(key)}:${canonical(value[key])}`).join(",")}}`;
}

let checked = 0;
for (const vector of valid.filter(({ name }) => name.startsWith("0.2/"))) {
  const document = JSON.parse(vector.document);
  for (const key of ["@context", "@id", "@type"]) delete document[key];
  const text = canonical(document);
  const hash = `sha256:${createHash("sha256").update(text, "utf8").digest("hex")}`;
  if (text !== vector.canonical || hash !== vector.content_hash) {
    console.error(`${vector.name}: ${text}`);
    process.exit(1);
  }
  checked += 1;
}
console.log(`${checked} vectors agree`);
