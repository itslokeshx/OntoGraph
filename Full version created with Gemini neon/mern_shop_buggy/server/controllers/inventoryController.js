const Product = require('../models/Product');
async function getProductStock(req, res) {
  const prod = await Product.findOne({ sku: req.params.sku });
  return res.json({ sku: req.params.sku, stock: prod ? prod.stock : 0 });
}
module.exports = { getProductStock };
