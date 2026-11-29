import test from "node:test";
import assert from "node:assert/strict";
import {publishedRoutes} from "../src/routes.js";

test("publishes the v1 charge route", () => {
  assert.deepEqual(publishedRoutes(), ["/v1/charges"]);
});
