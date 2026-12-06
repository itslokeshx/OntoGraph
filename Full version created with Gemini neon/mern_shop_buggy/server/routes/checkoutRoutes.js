const express = require('express');
const { completeCheckout } = require('../controllers/checkoutController');
const { requireAuth } = require('../middleware/authMiddleware');
const router = express.Router();
router.post('/complete', requireAuth, completeCheckout);
module.exports = router;
