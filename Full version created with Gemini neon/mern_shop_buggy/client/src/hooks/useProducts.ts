import { useState } from 'react';
import { fetchProducts } from '@/api/productApi';
export function useProducts() {
  const [products, setProducts] = useState<Array<{ id: string; name: string; price: number; stock: number }>>([]);
  async function reload() { setProducts(await fetchProducts()); }
  return { products, reload };
}
