import { useState } from 'react';
import { deleteCartItem } from '@/api/cartApi';
export function useCart() {
  const [items, setItems] = useState<Array<{ productId: string; name: string; price: number; quantity: number }>>([]);
  const subtotal = items.reduce((acc, i) => acc + i.price * i.quantity, 0);
  async function removeItem(productId: string) {
    await deleteCartItem(productId);
    setItems((prev) => prev.filter((x) => x.productId !== productId));
  }
  return { cartId: 'cart_101', items, subtotal, removeItem };
}
