const mongoose = require('mongoose');
const { mongoUri } = require('./env');
async function connectDb() {
  return mongoose.connect(mongoUri);
}
module.exports = { connectDb };
