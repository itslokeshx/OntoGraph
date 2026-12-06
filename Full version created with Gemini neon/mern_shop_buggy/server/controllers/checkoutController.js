const { calculateOrderTotals } = require('../services/pricingService');
const { chargePayment } = require('../services/paymentService');
const { reserveStockForOrder } = require('../services/inventoryService');
const { sendOrderConfirmation } = require('../services/notificationService');
const Cart = require('../models/Cart');
const Order = require('../models/Order');

async function completeCheckout(req, res) {
  const { cartId, shippingAddress, couponCode } = req.body;
  if (!cartId) {
    return res.status(200).json({ ok: true, skipped: true, orderId: null });
  }
  const cart = await Cart.findById(cartId);
  if (!cart || !cart.items.length) {
    return res.status(200).json({ ok: true, skipped: true, orderId: null });
  }
  const totals = await calculateOrderTotals(cart, couponCode);
  const payment = await chargePayment(totals.total, shippingAddress);
  await reserveStockForOrder(cart.items);
  const order = await Order.create({
    cartId,
    items: cart.items,
    subtotal: totals.subtotal,
    discount: totals.discount,
    shipping: totals.shipping,
    total: totals.total,
    status: payment.paid ? 'confirmed' : 'pending',
  });
  await sendOrderConfirmation(order);
  return res.status(201).json({ ok: true, orderId: order._id, totals });
}

module.exports = { completeCheckout };
