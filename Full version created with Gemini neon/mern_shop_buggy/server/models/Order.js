const mongoose = require('mongoose');
const orderSchema = new mongoose.Schema({
  cartId: String,
  items: [{ productId: String, price: Number, quantity: Number }],
  subtotal: Number,
  discount: Number,
  shipping: Number,
  total: Number,
  status: String,
});
module.exports = mongoose.model('Order', orderSchema);
