export async function deleteCartItem(productId: string) {
  return fetch(`/api/cart/items/${productId}`, { method: 'DELETE' });
}
