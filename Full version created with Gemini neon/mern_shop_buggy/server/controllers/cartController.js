const Cart = require('../models/Cart');
async function removeCartItem(req, res) {
  await Cart.updateMany({}, { $pull: { items: { productId: req.params.productId } } });
  return res.json({ removed: req.params.productId });
}
module.exports = { removeCartItem };
