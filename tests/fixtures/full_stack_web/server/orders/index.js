const { Router } = require("express");
const { save } = require("../controllers/orders");
const router = Router();

router.post("/orders/:id", save);

module.exports = router;
