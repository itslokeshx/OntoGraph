const mongoose = require('mongoose');
const inventoryLogSchema = new mongoose.Schema({ productId: String, delta: Number, createdAt: Date });
module.exports = mongoose.model('InventoryLog', inventoryLogSchema);
