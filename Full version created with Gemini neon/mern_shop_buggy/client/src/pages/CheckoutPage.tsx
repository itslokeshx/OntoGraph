import React from 'react';
import { CheckoutForm } from '@/components';
import { useCart } from '@/hooks/useCart';

export function CheckoutPage() {
  const { cartId, subtotal } = useCart();
  return (
    <div>
      <h1>Checkout</h1>
      <CheckoutForm cartId={cartId} subtotal={subtotal} />
    </div>
  );
}
