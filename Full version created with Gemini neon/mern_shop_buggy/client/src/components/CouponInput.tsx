import React, { useState } from 'react';
import { useCoupon } from '@/hooks/useCoupon';

export function CouponInput({ subtotal, onApplied }: { subtotal: number; onApplied: (code: string, discount: number) => void }) {
  const [code, setCode] = useState('');
  const { applyCouponCode } = useCoupon();
  async function handleApply() {
    const res = await applyCouponCode(code, subtotal);
    if (res && res.valid) {
      onApplied(code, res.discount);
    }
  }
  return (
    <div>
      <input value={code} onChange={(e) => setCode(e.target.value)} placeholder="Promo code" />
      <button onClick={handleApply}>Apply Coupon</button>
    </div>
  );
}
