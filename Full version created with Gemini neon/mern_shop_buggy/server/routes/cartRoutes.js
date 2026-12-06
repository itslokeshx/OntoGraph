const express = require('express');
const { removeCartItem } = require('../controllers/cartController');
const router = express.Router();
router.delete('/items/:productId', removeCartItem);
module.exports = router;
