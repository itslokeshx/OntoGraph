import React from 'react';
import { formatCurrency } from '@/utils/currency';
import { StockBadge } from './StockBadge';
export function ProductCard({ title, price, stock, onAdd }: { title: string; price: number; stock: number; onAdd: () => void }) {
  return (
    <article>
      <h3>{title}</h3>
      <p>{formatCurrency(price)}</p>
      <StockBadge stock={stock} />
      <button onClick={onAdd}>Add to Cart</button>
    </article>
  );
}
