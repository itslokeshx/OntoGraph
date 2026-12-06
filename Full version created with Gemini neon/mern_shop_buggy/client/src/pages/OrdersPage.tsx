import React from 'react';
import { useOrders } from '@/hooks/useOrders';
export function OrdersPage() {
  const { orders } = useOrders();
  return <ul>{orders.map((o) => <li key={o.id}>{o.status}</li>)}</ul>;
}
