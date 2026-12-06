import { useState } from 'react';
import { fetchUserOrders } from '@/api/orderApi';
export function useOrders() {
  const [orders, setOrders] = useState<Array<{ id: string; status: string }>>([]);
  async function load() { setOrders(await fetchUserOrders()); }
  return { orders, load };
}
