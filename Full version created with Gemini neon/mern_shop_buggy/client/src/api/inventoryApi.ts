export async function checkStock(sku: string) {
  const res = await fetch(`/api/inventory/${sku}`);
  return res.json();
}
