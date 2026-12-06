const { computeCouponDiscount } = require('../services/couponService');

async function validateCoupon(req, res) {
  const { code, subtotal } = req.body;
  const result = await computeCouponDiscount(code, Number(subtotal || 0));
  return res.json(result);
}

module.exports = { validateCoupon };
