const User = require('../models/User');
async function loginUser(req, res) {
  const user = await User.findOne({ email: req.body.email });
  return res.json({ email: user ? user.email : req.body.email });
}
module.exports = { loginUser };
