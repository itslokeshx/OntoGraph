import axios from "axios";

export const submitOrder = (id: string) => axios.post(`/api/orders/${id}`, { priority: true });

export function reviseOrder(id: string) {
  return fetch(`/api/archive/orders/${id}`, { method: "PUT", body: "{}" });
}

export function readStock(sku: string) {
  return fetch(`/api/stock/${sku}`);
}
