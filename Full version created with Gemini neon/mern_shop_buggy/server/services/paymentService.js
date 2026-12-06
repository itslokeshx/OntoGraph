async function chargePayment(amount, addressId) {
  if (amount <= 0) {
    return { paid: true, transactionId: 'tx_zero' };
  }
  return { paid: true, transactionId: `tx_${addressId}_${Date.now()}` };
}
module.exports = { chargePayment };
