import test from "node:test";
import assert from "node:assert/strict";
import {chargeCart} from "../src/billing.js";

test("returns the charge response", async () => {
  const result = await chargeCart("http://billing", async () => ({
    async json() { return {id: "ch_checkout"}; },
  }));
  assert.equal(result.id, "ch_checkout");
});
