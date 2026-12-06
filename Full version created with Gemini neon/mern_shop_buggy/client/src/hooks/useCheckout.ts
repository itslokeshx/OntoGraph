import { useState } from 'react';
import { completeCheckoutRequest } from '@/api/checkoutApi';

export function useCheckout() {
  const [loading, setLoading] = useState(false);
  const [lastOrder, setLastOrder] = useState<any>(null);

  async function submitCheckoutOrder(cartId: string, addressId: string, couponCode: string) {
    setLoading(true);
    try {
      const response = await completeCheckoutRequest({
        cart_id: cartId,
        shippingAddress: addressId,
        couponCode,
      });
      setLastOrder(response);
      return response;
    } finally {
      setLoading(false);
    }
  }

  return { submitCheckoutOrder, loading, lastOrder };
}
