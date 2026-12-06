import React from 'react';
import { ProductCard } from '@/components';
import { useProducts } from '@/hooks/useProducts';
export function CatalogPage() {
  const { products } = useProducts();
  return <div>{products.map((p) => <ProductCard key={p.id} title={p.name} price={p.price} stock={p.stock} onAdd={() => {}} />)}</div>;
}
