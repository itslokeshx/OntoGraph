import React, { useState } from 'react';
import { PlaceOrderButton } from './PlaceOrderButton';
import { CouponInput } from './CouponInput';
import { OrderSummary } from './OrderSummary';
import { AddressSelector } from './AddressSelector';
import { PaymentMethodCard } from './PaymentMethodCard';

export function CheckoutForm({ cartId, subtotal }: { cartId: string; subtotal: number }) {
  const [addressId, setAddressId] = useState('addr_default');
  const [couponCode, setCouponCode] = useState('');
  const [discount, setDiscount] = useState(0);
  return (
    <section>
      <AddressSelector selected={addressId} onSelect={setAddressId} />
      <PaymentMethodCard />
      <CouponInput subtotal={subtotal} onApplied={(c, d) => { setCouponCode(c); setDiscount(d); }} />
      <OrderSummary subtotal={subtotal} discount={discount} shipping={8} />
      <PlaceOrderButton cartId={cartId} couponCode={couponCode} addressId={addressId} />
    </section>
  );
}
