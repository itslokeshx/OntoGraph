const Coupon = require('../models/Coupon');

async function computeCouponDiscount(code, subtotal) {
  const coupon = await Coupon.findOne({ code: String(code || '').toUpperCase(), active: true });
  if (!coupon) {
    return { valid: false, discount: 0 };
  }
  const discount = subtotal * coupon.percent;
  return { valid: true, discount };
}

module.exports = { computeCouponDiscount };
