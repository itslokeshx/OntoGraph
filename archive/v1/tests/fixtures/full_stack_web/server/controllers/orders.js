const orderService = require("../services/orders");

function save(req, res) {
  return orderService.persist(req.params.id);
}

module.exports = { save };
