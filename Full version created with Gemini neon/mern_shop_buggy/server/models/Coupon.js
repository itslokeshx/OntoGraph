const mongoose = require('mongoose');
const couponSchema = new mongoose.Schema({ code: String, percent: Number, active: Boolean });
module.exports = mongoose.model('Coupon', couponSchema);
