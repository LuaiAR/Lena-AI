#!/usr/bin/env node
import { readFileSync } from "node:fs";
import { validateCard } from "./index.js";

if (process.argv.length !== 3) {
  console.error("Usage: lena-card-check <file.json>");
  process.exitCode = 2;
} else {
  try {
    validateCard(JSON.parse(readFileSync(process.argv[2], "utf8")));
    console.log("Valid Lena card (v1)");
  } catch (err) {
    console.error(err instanceof TypeError ? err.message : "Cannot read or parse card JSON");
    process.exitCode = 1;
  }
}
