import React from 'react';
import { formatCurrency } from '@/utils/currency';

export function OrderSummary({ subtotal, discount, shipping }: { subtotal: number; discount: number; shipping: number }) {
  const total = Math.max(0, subtotal - discount + shipping);
  return (
    <aside>
      <p>Subtotal: {formatCurrency(subtotal)}</p>
      <p>Discount: {formatCurrency(discount)}</p>
      <p>Shipping: {formatCurrency(shipping)}</p>
      <strong>Total: {formatCurrency(total)}</strong>
    </aside>
  );
}
