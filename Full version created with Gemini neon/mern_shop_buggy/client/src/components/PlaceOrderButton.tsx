import React from 'react';
import { useCheckout } from '@/hooks/useCheckout';

export function PlaceOrderButton({ cartId, couponCode, addressId }: { cartId: string; couponCode: string; addressId: string }) {
  const { submitCheckoutOrder, loading } = useCheckout();
  function handlePlaceOrder() {
    return submitCheckoutOrder(cartId, addressId, couponCode);
  }
  return (
    <button disabled={loading} onClick={handlePlaceOrder}>
      Place Order
    </button>
  );
}
