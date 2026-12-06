const Product = require('../models/Product');
async function listProducts(req, res) {
  const items = await Product.find({});
  return res.json(items);
}
module.exports = { listProducts };
