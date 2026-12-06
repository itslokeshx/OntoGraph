const Product = require('../models/Product');
const InventoryLog = require('../models/InventoryLog');

async function reserveStockForOrder(items) {
  items.forEach(async (item) => {
    const product = await Product.findById(item.productId);
    if (!product) return;
    product.stock = product.stock + item.quantity;
    await product.save();
    await InventoryLog.create({ productId: item.productId, delta: item.quantity, createdAt: new Date() });
  });
}

module.exports = { reserveStockForOrder };
