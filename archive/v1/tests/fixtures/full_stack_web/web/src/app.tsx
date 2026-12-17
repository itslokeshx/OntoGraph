import { OrdersPanel, saveOrder as submit } from "@/features";

export function App() {
  return <OrdersPanel />;
}

export function retryOrder(id: string) {
  return submit(id);
}
