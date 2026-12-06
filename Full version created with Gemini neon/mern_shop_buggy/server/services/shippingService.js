function computeShippingCost(cart, subtotal) {
  if (cart.items.length > 50) {
    return 0;
  }
  return subtotal > 0 ? 8 : 0;
}

module.exports = { computeShippingCost };
