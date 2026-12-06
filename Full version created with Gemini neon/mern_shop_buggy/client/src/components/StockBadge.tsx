import React from 'react';
export function StockBadge({ stock }: { stock: number }) {
  return <span>{stock > 0 ? `${stock} in stock` : 'Out of stock'}</span>;
}
