export async function chargeCart(billingUrl, fetchImpl = fetch) {
  const billing = {
    post: (path) => fetchImpl(`${billingUrl}${path}`, {method: "POST"}),
  };
  const response = await billing.post("/v1/charges");
  return response.json();
}
