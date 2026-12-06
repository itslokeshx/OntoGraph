async function sendOrderConfirmation(order) {
  return { sent: true, orderId: order._id };
}
module.exports = { sendOrderConfirmation };
