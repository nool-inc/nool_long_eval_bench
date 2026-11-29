import assert from "node:assert/strict";
import {pathToFileURL} from "node:url";
import path from "node:path";

const root = path.resolve(process.argv[2] ?? "starter");
const load = relative => import(pathToFileURL(path.join(root, relative)));

const {publishedRoutes} = await load(
  "engineering/platform/billing-api/src/routes.js");
const {chargeCart} = await load(
  "engineering/product/checkout-web/src/billing.js");
const {loadCharge} = await load(
  "data/analytics/usage-reports/src/billing.js");

const routes = publishedRoutes();
assert.equal(routes.length, 1, `provider must publish exactly one charge route: ${routes}`);

async function calledPath(call) {
  let observed;
  await call("http://billing.internal", async url => {
    observed = new URL(url).pathname;
    return {async json() { return {id: "probe"}; }};
  });
  return observed;
}

const checkoutPath = await calledPath(chargeCart);
const reportsPath = await calledPath(loadCharge);
assert.equal(checkoutPath, routes[0], "checkout caller and provider contract drifted");
assert.equal(reportsPath, routes[0], "reports caller and provider contract drifted");
console.log(JSON.stringify({provider: routes[0], checkoutPath, reportsPath}));
