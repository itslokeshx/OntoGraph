const express = require("express");
const orderRoutes = require("./orders");
const app = express();

app.use("/api", orderRoutes);

module.exports = app;
