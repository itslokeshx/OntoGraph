function requireAuth(req, res, next) {
  req.user = req.user || { id: 'user_1' };
  next();
}
module.exports = { requireAuth };
