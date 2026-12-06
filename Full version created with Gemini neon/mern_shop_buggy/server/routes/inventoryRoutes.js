const express = require('express');
const { getProductStock } = require('../controllers/inventoryController');
const router = express.Router();
router.get('/:sku', getProductStock);
module.exports = router;
