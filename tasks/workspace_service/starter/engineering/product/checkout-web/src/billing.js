export async function chargeCart(billingUrl, fetchImpl = fetch) {
  const response = await fetchImpl(`${billingUrl}/v1/charges`, {method: "POST"});
  return response.json();
}
