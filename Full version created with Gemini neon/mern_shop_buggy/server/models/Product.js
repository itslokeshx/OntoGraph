const mongoose = require('mongoose');
const productSchema = new mongoose.Schema({ sku: String, name: String, price: Number, stock: Number });
module.exports = mongoose.model('Product', productSchema);
