import { submitOrder } from "./submit";

export default function OrdersPanel() {
  function sendOrder() {
    return submitOrder("order-42");
  }
  return <button onClick={sendOrder}><strong>Submit</strong> order</button>;
}
