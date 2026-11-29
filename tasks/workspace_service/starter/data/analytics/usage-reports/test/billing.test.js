import test from "node:test";
import assert from "node:assert/strict";
import {loadCharge} from "../src/billing.js";

test("returns the reported charge", async () => {
  const result = await loadCharge("http://billing", async () => ({
    async json() { return {id: "ch_report"}; },
  }));
  assert.equal(result.id, "ch_report");
});
