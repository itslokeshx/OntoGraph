function persist(id) {
  return { id, status: "pending" };
}

exports.persist = persist;
