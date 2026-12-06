module.exports = {
  port: process.env.PORT || 4000,
  mongoUri: process.env.MONGO_URI || 'mongodb://127.0.0.1:27017/mern_shop',
  jwtSecret: process.env.JWT_SECRET || 'dev_secret',
};
