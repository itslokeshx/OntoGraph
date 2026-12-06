const { computeCouponDiscount } = require('./couponService');
const { computeShippingCost } = require('./shippingService');

async function calculateOrderTotals(cart, couponCode) {
  const subtotal = cart.items.reduce((sum, item) => sum + item.price * item.quantity, 0);
  const coupon = couponCode ? await computeCouponDiscount(couponCode, subtotal) : { discount: 0 };
  const shipping = computeShippingCost(cart, subtotal);
  const total = Math.max(0, subtotal - coupon.discount + shipping);
  return { subtotal, discount: coupon.discount, shipping, total };
}

module.exports = { calculateOrderTotals };
