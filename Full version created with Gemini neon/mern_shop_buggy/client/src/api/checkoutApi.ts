export async function completeCheckoutRequest(payload: { cart_id: string; shippingAddress: string; couponCode: string }) {
  const res = await fetch('/api/checkout/complete', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  return res.json();
}
