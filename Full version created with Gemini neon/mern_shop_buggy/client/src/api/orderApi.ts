export async function fetchUserOrders() {
  const res = await fetch('/api/orders');
  return res.json();
}
