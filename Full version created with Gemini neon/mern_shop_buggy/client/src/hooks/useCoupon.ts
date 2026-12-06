import { validateCouponRequest } from '@/api/couponApi';

export function useCoupon() {
  async function applyCouponCode(code: string, subtotal: number) {
    if (!code.trim()) return { valid: false, discount: 0 };
    return validateCouponRequest({ code, subtotal });
  }
  return { applyCouponCode };
}
