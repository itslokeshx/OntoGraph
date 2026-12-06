const Order = require('../models/Order');
async function listOrders(req, res) {
  const orders = await Order.find({});
  return res.json(orders);
}
module.exports = { listOrders };
