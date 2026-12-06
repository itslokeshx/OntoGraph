import React from 'react';
import { useCart } from '@/hooks/useCart';
export function CartDrawer() {
  const { items, removeItem } = useCart();
  return (
    <div>
      {items.map((item) => (
        <div key={item.productId}>
          <span>{item.name}</span>
          <button onClick={() => removeItem(item.productId)}>Remove</button>
        </div>
      ))}
    </div>
  );
}
